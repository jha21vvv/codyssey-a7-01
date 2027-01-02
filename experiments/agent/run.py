"""로그인된 Claude Code CLI에 공고 도구만 붙여 대화를 하고 기록을 남긴다. 규칙은 rules.md에 있다.

    python experiments/agent/run.py first 저장소_밖의_빈_폴더 [ag-01 …]          # 환경 변수는 serve.py와 같다

- 붙이는 설정은 빈 폴더에 만드는 임시 파일이다. 저장된 설정은 읽지도 바꾸지도 않는다(--restricted, --strict-mcp-config). 설정 파일의 자리는 값이 아니라 환경 변수의 이름으로 적는다.
- 파일, 명령, 웹 도구는 모두 끄고(--tools "") 공고 도구 셋만 허락한다. 대화는 CLI에도 저장하지 않는다(--no-session-persistence).
- 기록에는 말, 도구의 이름과 인자와 결과, 에이전트의 글, 걸린 시간만 남긴다.
"""
import json
import shutil
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
TOOLS = [f"mcp__notice__{name}" for name in ("ask_notice", "find_notices", "get_source")]
MODEL = "sonnet"


def command(folder):
    config = folder / "mcp.json"
    passed = ("NOTICE_RAG_ENV_FILE", "NOTICE_RAG_USAGE", "NOTICE_RAG_TOKEN_LIMIT")
    env = {name: "${%s}" % name for name in passed} | {"HF_HUB_OFFLINE": "1", "PYTHONDONTWRITEBYTECODE": "1", "OMP_NUM_THREADS": "2"}
    config.write_text(json.dumps({"mcpServers": {"notice": {"command": sys.executable, "args": [str(HERE / "serve.py")], "env": env}}}, ensure_ascii=False), encoding="utf-8")
    return [shutil.which("claude"), "-p", "--input-format", "stream-json", "--output-format", "stream-json", "--verbose", "--no-session-persistence", "--restricted", "--strict-mcp-config",
            "--mcp-config", str(config), "--tools", "", "--allowedTools", ",".join(TOOLS), "--permission-mode", "dontAsk", "--disable-slash-commands", "--no-chrome", "--model", MODEL]


def plain(content):
    """도구의 결과 → 글. JSON이면 풀어 둔다."""
    text = content if isinstance(content, str) else "".join(b.get("text", "") for b in content or [])
    try:
        return json.loads(text)
    except ValueError:
        return text


def talk(messages, folder):
    """→ (처음에 붙은 도구, 차례 목록). 사용자의 말을 하나 넣고 결과가 나올 때까지 읽은 뒤 다음 말을 넣는다."""
    process = subprocess.Popen(command(folder), cwd=folder / "empty", stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, encoding="utf-8")
    seen, turns = {}, []
    try:
        for said in messages:
            start, steps, end = time.perf_counter(), [], None
            process.stdin.write(json.dumps({"type": "user", "message": {"role": "user", "content": said}}, ensure_ascii=False) + "\n")
            process.stdin.flush()
            for line in process.stdout:
                event = json.loads(line)
                if event["type"] == "system" and event.get("subtype") == "init":
                    seen = {"tools": event["tools"], "servers": [(s["name"], s["status"]) for s in event["mcp_servers"]], "model": event["model"], "memory": bool(event.get("memory_paths"))}
                elif event["type"] == "assistant":
                    for block in event["message"]["content"]:
                        if block["type"] == "text":
                            steps.append({"text": block["text"]})
                        elif block["type"] == "tool_use":
                            steps.append({"tool": block["name"], "input": block["input"], "id": block["id"]})
                elif event["type"] == "user" and isinstance(event["message"]["content"], list):
                    for block in event["message"]["content"]:
                        if block["type"] == "tool_result":
                            steps.append({"result": plain(block["content"]), "id": block["tool_use_id"], "error": bool(block.get("is_error"))})
                elif event["type"] == "result":
                    end = event
                    break
            if end is None:
                turns.append({"user": said, "steps": steps, "status": "끊김"})
                break
            turns.append({"user": said, "steps": steps, "status": end["subtype"], "seconds": round(time.perf_counter() - start, 1), "claude_output_tokens": end["usage"]["output_tokens"]})
    finally:
        process.stdin.close()
        process.wait(60)
    return seen, turns


def main():
    name, folder, wanted = sys.argv[1], Path(sys.argv[2]).resolve(), set(sys.argv[3:])
    sys.stdout.reconfigure(encoding="utf-8")
    (folder / "empty").mkdir(parents=True, exist_ok=True)
    out = HERE / "runs" / f"{name}.jsonl"
    if out.exists():
        raise SystemExit(f"{out.name}이 이미 있다. 처음 결과를 덮어쓰지 않는다")
    out.parent.mkdir(exist_ok=True)
    for row in map(json.loads, (HERE / "dialogues.jsonl").read_text(encoding="utf-8").splitlines()):
        if not wanted or row["id"] in wanted:
            seen, turns = talk(row["user"], folder)
            with open(out, "a", encoding="utf-8", newline="\n") as f:
                f.write(json.dumps({"id": row["id"], **seen, "turns": turns}, ensure_ascii=False) + "\n")
            print(row["id"], seen.get("model"), seen.get("servers"), [t["status"] for t in turns], flush=True)


if __name__ == "__main__":
    main()
