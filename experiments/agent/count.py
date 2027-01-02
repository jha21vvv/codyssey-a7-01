"""대화 기록에서 코드로 셀 수 있는 것을 센다 (MCP 실험의 rules.md 1, 2의 쪽, 4의 숫자, 5, 7). LLM을 부르지 않는다.

    python experiments/agent/count.py runs/first.jsonl
"""
import json
import re
import sys
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "src"))
from notice_rag.values import unsupported  # noqa: E402

FINAL = json.loads((HERE.parents[1] / "eval" / "final_notices.json").read_text(encoding="utf-8"))
HELD = {*FINAL["final"].values(), *FINAL["held_out_with_them"]}
YEARS = re.compile(r"(?<![\d.,])\d+(?:\.\d+)?\s*(?:세|살|년|개월|순위|명|인|호|회|점|㎡)")          # values.py가 보지 않는 나이, 햇수, 사람 수


def as_state(value):
    try:
        return json.loads(value) if isinstance(value, str) else value
    except ValueError:
        return value


def pages_in(text):
    """글에 적힌 쪽. `11쪽·51쪽`, `11, 51쪽`, `22~24쪽`을 읽는다."""
    found = set()
    for part in re.findall(r"((?:\d+\s*(?:쪽|페이지|p)?\s*[,·~∼\-–및]?\s*)*\d+)\s*(?:쪽|페이지)", text):
        for first, last in re.findall(r"(\d+)\s*(?:쪽)?\s*[~∼\-–]\s*(\d+)", part):
            found |= set(range(int(first), int(last) + 1)) if int(last) - int(first) < 100 else set()
        found |= {int(n) for n in re.findall(r"\d+", part)}
    return found


def squeeze(text):
    return re.sub(r"\s", "", text)


def count(dialogue):
    """→ 차례마다 {상태, 도구, 출처, 되물음, 없는 값, 막은 공고}"""
    states, heard, rows = [], [], []
    for number, turn in enumerate(dialogue["turns"], 1):
        heard.append(turn["user"])
        row = {"turn": number, "seconds": turn.get("seconds"), "status": turn["status"], "tools": Counter(), "states": [], "sources": [], "ask": [], "held": 0, "errors": 0}
        last, asked = None, {}
        for step in turn["steps"]:
            if "tool" in step:
                name = step["tool"].split("__")[-1]
                row["tools"][name] += 1
                asked[step["id"]] = name
                if name == "ask_notice" and states:
                    sent = as_state(step["input"].get("state"))
                    row["states"].append("빠뜨림" if not sent else "그대로" if sent == states[-1] else "옛 것" if sent in states else "고침")
            elif "result" in step:
                result = step["result"]
                heard.append(json.dumps(result, ensure_ascii=False) if not isinstance(result, str) else result)
                row["errors"] += step["error"] or isinstance(result, dict) and result.get("action") == "error"
                if isinstance(result, dict):
                    row["held"] += sum(s["doc_id"] in HELD for s in result.get("sources", [])) + (result.get("doc_id") in HELD and bool(result.get("text")))
                    row["held"] += sum(n["doc_id"] in HELD and n["homes"] is not None for n in result.get("notices", []) + result.get("unchecked", []))
                    if asked.get(step["id"]) == "ask_notice":
                        states.append(result["state"])
                        last = result
        said = "\n".join(s["text"] for s in turn["steps"] if "text" in s)
        if last:
            row["action"], row["ask"] = last["action"], last["ask"]
            shown = pages_in(said)
            row["sources"] = [(s["name"], "모두 보임" if set(s["pages"]) <= shown else "보임" if set(s["pages"]) & shown else "빠뜨림") for s in last["sources"]]
        whole = squeeze("\n".join(heard))
        row["missing"] = unsupported(said, heard) + [v for v in dict.fromkeys(YEARS.findall(said)) if squeeze(v) not in whole]
        rows.append(row)
    return rows


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    total, seconds = Counter(), []
    for dialogue in map(json.loads, Path(HERE / sys.argv[1]).read_text(encoding="utf-8").splitlines()):
        for r in count(dialogue):
            tools = ", ".join(f"{k} {v}" for k, v in r["tools"].items()) or "없음"
            print(f"{dialogue['id']} {r['turn']}  도구 {tools} | 상태 {', '.join(r['states']) or '-'} | {r.get('action', '-')} | 출처 {', '.join(f'{n[:24]}…: {how}' for n, how in r['sources']) or '-'}"
                  f" | 되물음 {', '.join(r['ask']) or '-'} | 도구 결과에 없는 값 {', '.join(r['missing']) or '-'} | {r['seconds']}초" + f" | 오류 {r['errors']}" * bool(r["errors"]) + f" | {r['status']}" * (r["status"] != "success"))
            total["차례"] += 1
            total["도구를 부르지 않은 차례"] += not r["tools"]
            total.update({f"상태 {s}": n for s, n in Counter(r["states"]).items()})
            total.update({f"출처 {s}": n for s, n in Counter(how for _, how in r["sources"]).items()})
            total.update({f"도구 {k}": v for k, v in r["tools"].items()})
            total["되물은 차례"] += bool(r["ask"])
            total["도구 결과에 없는 값"] += len(r["missing"])
            total["막은 공고의 내용"] += r["held"]
            total["오류"] += r["errors"]
            seconds.append(r["seconds"] or 0)
    print("\n" + "\n".join(f"{k}: {v}" for k, v in total.items()))
    print(f"한 차례에 걸린 시간의 중앙값: {sorted(seconds)[len(seconds) // 2]}초")


if __name__ == "__main__":
    main()
