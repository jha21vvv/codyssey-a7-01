"""문항마다 답을 받아 저장한다. 같은 입력의 답은 저장해 둔 것을 쓴다.

    python eval/run_answers.py eval/dev_questions.jsonl experiments/answering/answers_S0.jsonl --strategy S0 --count             # 토큰만 센다
    python eval/run_answers.py eval/dev_questions.jsonl experiments/answering/answers_S0.jsonl --strategy S0 --env-file 설정_파일

세 범위로 묻는다. 답 쓰는 코드에는 질문, 공고, 찾은 청크만 넘기고 정답은 넘기지 않는다.
- 전체: 색인의 모든 공고에서 찾는다. 지금 할 수 있는 만큼의 실제 모습이라 이것을 기준선으로 삼는다.
- 좁힘: 문항이 말한 공고에서만 찾고, 그 공고를 조건으로 알려 준다. 공고를 맞게 골랐다고 치는 것이다.
- 정답근거: 찾지 않고 정답의 근거가 든 청크를 넘긴다. 틀린 까닭이 검색인지 그 뒤인지 가리는 데만 쓴다.
"""

import argparse
import hashlib
import json
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "eval")]
from score_search import holds, select  # noqa: E402

from notice_rag.answering import (  # noqa: E402
    MODEL,
    SETTINGS,
    TOP_K,
    build_prompt,
    load_titles,
    make_client,
    write_answer,
)
from notice_rag.search import Searcher  # noqa: E402
from preprocessing.chunking import DEFAULT_STRATEGY  # noqa: E402

SCOPES = ("전체", "좁힘", "정답근거")
WORKERS = 4


def named_docs(item):
    """질문이 말한 공고. 공고를 말하지 않은 문항은 좁힐 수 없다."""
    return sorted({e["doc_id"] for e in item["evidence"]}) if "공고" in item["given"] else None


def gather(item, scope, searcher):
    """→ ([(점수, 청크)], 조건으로 알릴 공고)"""
    if scope == "전체":
        return searcher.search(item["question"], TOP_K), None
    docs = named_docs(item)
    if scope == "좁힘":
        return searcher.search(item["question"], TOP_K, docs), docs
    # 겹침 때문에 한 근거가 두 청크에 들 수 있다. 근거마다 처음 나온 하나만 쓴다
    first = [next((c for c in searcher.bm25.chunks if holds(c, e)), None) for e in item["evidence"]]
    return [(1.0, c) for c in {c["chunk_id"]: c for c in first if c}.values()], docs


def main():
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("questions", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("--strategy", default=DEFAULT_STRATEGY)
    parser.add_argument("--env-file", type=Path)
    parser.add_argument("--count", action="store_true", help="답을 받지 않고 입력 토큰만 센다")
    args = parser.parse_args()
    items = [
        json.loads(line)
        for line in args.questions.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    searcher, titles, client = (
        Searcher.load(args.strategy),
        load_titles(),
        make_client(args.env_file),
    )
    usable, left_out = select(items, {c["doc_id"] for c in searcher.bm25.chunks})
    for why, ids in left_out.items():
        print(f"- 뺀 문항 {len(ids)}개, {why}: {', '.join(ids)}")
    searcher.search("준비", 1)  # 모델을 읽는 시간은 응답 시간에 넣지 않는다

    jobs = []
    for scope in SCOPES:
        for item in usable:
            start = time.perf_counter()
            found, docs = gather(item, scope, searcher)
            seconds = time.perf_counter() - start
            prompt = build_prompt(
                item["question"],
                found,
                titles,
                docs and "공고: " + ", ".join(titles[d] for d in docs),
            )
            key = hashlib.sha256(
                json.dumps([MODEL, SETTINGS, prompt], ensure_ascii=False, sort_keys=True).encode()
            ).hexdigest()[:16]
            jobs.append(
                {
                    "id": item["id"],
                    "scope": scope,
                    "key": key,
                    "model": MODEL,
                    "search_seconds": round(seconds, 2),
                    "chunks": [[c["chunk_id"], round(s, 4)] for s, c in found],
                    "prompt": prompt,
                }
            )

    if args.count:
        shape = {k: SETTINGS[k] for k in ("thinking", "output_config")}
        with ThreadPoolExecutor(WORKERS) as pool:
            counts = list(
                pool.map(
                    lambda j: (
                        client.messages.count_tokens(
                            model=MODEL,
                            messages=[{"role": "user", "content": j["prompt"]}],
                            **shape,
                        ).input_tokens
                    ),
                    jobs,
                )
            )
        for scope in SCOPES:
            some = [n for n, j in zip(counts, jobs, strict=False) if j["scope"] == scope]
            print(f"{scope}: 문항 {len(some)}개, 입력 {sum(some):,}토큰, 가장 긴 것 {max(some):,}")
        print(f"합계: 입력 {sum(counts):,}토큰")
        return 0

    saved = {}
    if args.out.exists():
        saved = {
            r["key"]: r for r in map(json.loads, args.out.read_text(encoding="utf-8").splitlines())
        }
    todo = [j for j in jobs if j["key"] not in saved]
    print(f"물을 것 {len(todo)}개, 저장해 둔 것 {len(jobs) - len(todo)}개")

    def ask(job):
        try:
            return {**job, **write_answer(client, job["prompt"])}
        except (
            Exception
        ) as error:  # 하나가 실패해도 나머지는 끝까지 돈다. 실패는 아래에 모두 알린다
            return {**job, "error": f"{type(error).__name__}: {str(error)[:200]}"}

    with ThreadPoolExecutor(WORKERS) as pool:
        results = list(pool.map(ask, todo))
    failed = [r for r in results if "error" in r]
    saved |= {r["key"]: r for r in results if "error" not in r}
    rows = [
        {**saved[j["key"]], "id": j["id"], "scope": j["scope"]} for j in jobs if j["key"] in saved
    ]
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(
        "".join(
            json.dumps({k: v for k, v in r.items() if k != "prompt"}, ensure_ascii=False) + "\n"
            for r in rows
        ),
        encoding="utf-8",
        newline="\n",
    )
    for r in failed:
        print(f"- 실패: {r['scope']} {r['id']} {r['error']}")
    print(
        f"저장 {len(rows)}/{len(jobs)}개. 이번에 쓴 토큰: 입력 {sum(r.get('input_tokens', 0) for r in results):,} 출력 {sum(r.get('output_tokens', 0) for r in results):,}"
    )
    return 1 if failed else 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
