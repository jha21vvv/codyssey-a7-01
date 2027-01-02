"""문항마다 의도와 조건을 뽑아 저장한다. 같은 입력의 답은 저장해 둔 것을 쓴다.

    python eval/run_conditions.py experiments/understanding/conditions.jsonl --count                     # 토큰만 센다
    python eval/run_conditions.py experiments/understanding/conditions.jsonl --env-file 설정_파일
    python eval/run_conditions.py experiments/understanding/check.jsonl --set new-check --env-file 설정_파일   # 마지막에 한 번만

뽑는 코드에는 질문만 넘기고 정답은 넘기지 않는다.
"""

import argparse
import hashlib
import json
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "eval")]
from score_conditions import SETS, load_items, read  # noqa: E402

from notice_rag.understand import MODEL, PROMPT, SETTINGS, make_client, understand  # noqa: E402

WORKERS = 4


def main():
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("out", type=Path)
    parser.add_argument("--set", nargs="+", choices=SETS, default=["dev", "new-fix"])
    parser.add_argument("--env-file", type=Path)
    parser.add_argument("--count", action="store_true", help="답을 받지 않고 입력 토큰만 센다")
    args = parser.parse_args()
    jobs = [
        {"id": i["id"], "question": i["question"]} for i in load_items() if i["set"] in args.set
    ]
    for j in jobs:
        j["key"] = hashlib.sha256(
            json.dumps(
                [MODEL, SETTINGS, PROMPT, j["question"]], ensure_ascii=False, sort_keys=True
            ).encode()
        ).hexdigest()[:16]
    client = make_client(args.env_file)

    if args.count:
        shape = {k: SETTINGS[k] for k in ("thinking", "output_config")}

        def count(j):
            return client.messages.count_tokens(
                model=MODEL,
                messages=[{"role": "user", "content": PROMPT.replace("{question}", j["question"])}],
                **shape,
            ).input_tokens

        with ThreadPoolExecutor(WORKERS) as pool:
            counts = list(pool.map(count, jobs))
        print(f"문항 {len(jobs)}개, 입력 {sum(counts):,}토큰, 가장 긴 것 {max(counts):,}")
        return 0

    saved = {r["key"]: r for r in read(args.out)} if args.out.exists() else {}
    todo = [j for j in jobs if j["key"] not in saved]
    print(f"물을 것 {len(todo)}개, 저장해 둔 것 {len(jobs) - len(todo)}개")

    def ask(job):
        try:
            return {
                "id": job["id"],
                "key": job["key"],
                "model": MODEL,
                **understand(client, job["question"]),
            }
        except (
            Exception
        ) as error:  # 하나가 실패해도 나머지는 끝까지 돈다. 실패는 아래에 모두 알린다
            return {**job, "error": f"{type(error).__name__}: {str(error)[:200]}"}

    with ThreadPoolExecutor(WORKERS) as pool:
        results = list(pool.map(ask, todo))
    failed = [r for r in results if "error" in r]
    saved |= {r["key"]: r for r in results if "error" not in r}
    done = [{**saved[j["key"]], "id": j["id"]} for j in jobs if j["key"] in saved]
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(
        "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in done),
        encoding="utf-8",
        newline="\n",
    )
    for r in failed:
        print(f"- 실패: {r['id']} {r['error']}")
    print(
        f"저장 {len(done)}/{len(jobs)}개. 이번에 쓴 토큰: 입력 {sum(r.get('input_tokens', 0) for r in results):,} 출력 {sum(r.get('output_tokens', 0) for r in results):,}"
    )
    return 1 if failed else 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
