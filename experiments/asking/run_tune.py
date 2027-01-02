"""tune 문항의 조건을 뽑아 conditions_tune.jsonl에 저장한다. 같은 입력의 답은 저장해 둔 것을 쓴다.

    python experiments/asking/run_tune.py --count                       # 토큰만 센다
    python experiments/asking/run_tune.py --env-file 저장소_밖의_설정_파일

뽑는 코드에는 질문만 넘기고 정답은 넘기지 않는다. check 문항은 넘기지 않는다.
"""
import argparse
import hashlib
import json
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from measure import HERE, read, tune_items  # noqa: E402
from notice_rag.understand import MODEL, PROMPT, SETTINGS, make_client, understand  # noqa: E402

OUT, WORKERS = HERE / "conditions_tune.jsonl", 3


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--env-file", type=Path)
    parser.add_argument("--count", action="store_true", help="답을 받지 않고 입력 토큰만 센다")
    args = parser.parse_args()
    jobs = [{"id": q["id"], "question": q["question"], "key": hashlib.sha256(json.dumps([MODEL, SETTINGS, PROMPT, q["question"]], ensure_ascii=False, sort_keys=True).encode()).hexdigest()[:16]}
            for q in tune_items()]
    client = make_client(args.env_file)
    if args.count:
        shape = {k: SETTINGS[k] for k in ("thinking", "output_config")}
        count = lambda j: client.messages.count_tokens(model=MODEL, messages=[{"role": "user", "content": PROMPT.replace("{question}", j["question"])}], **shape).input_tokens
        with ThreadPoolExecutor(WORKERS) as pool:
            counts = list(pool.map(count, jobs))
        print(f"문항 {len(jobs)}개, 입력 {sum(counts):,}토큰, 가장 긴 것 {max(counts):,}")
        return 0
    saved = {r["key"]: r for r in read(OUT)} if OUT.exists() else {}
    todo = [j for j in jobs if j["key"] not in saved]

    def ask(job):
        try:
            return {**job, "model": MODEL, **understand(client, job["question"])}
        except Exception as error:                                  # 하나가 실패해도 나머지는 끝까지 돈다. 실패는 아래에 모두 알린다
            return {**job, "error": f"{type(error).__name__}: {str(error)[:200]}"}

    with ThreadPoolExecutor(WORKERS) as pool:
        results = list(pool.map(ask, todo))
    saved |= {r["key"]: r for r in results if "error" not in r}
    done = [{**saved[j["key"]], "id": j["id"]} for j in jobs if j["key"] in saved]
    OUT.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in done), encoding="utf-8", newline="\n")
    failed = [r for r in results if "error" in r]
    for r in failed:
        print(f"- 실패: {r['id']} {r['error']}")
    print(f"저장 {len(done)}/{len(jobs)}개. 이번에 쓴 토큰: 입력 {sum(r.get('input_tokens', 0) for r in results):,} 출력 {sum(r.get('output_tokens', 0) for r in results):,}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
