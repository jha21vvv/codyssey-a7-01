"""세 방법이 좁힌 공고와 전체에서 도는지, 다시 돌려도 순위가 같은지 본다. 정답은 보지 않는다. 점수가 아니다.

    python experiments/search/check_search.py [--model]

임베딩에서 쓴 질문 10개로 찾은 순위의 해시를 적는다. 다시 돌린 결과와 해시가 같으면 순위가 모두 같다.
질문의 벡터는 저장해 둔 reference.npy를 쓴다. --model을 주면 모델로 새로 만든다.
"""
import argparse
import hashlib
import json
import sys
import time
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
from notice_rag.search import METHODS, Searcher  # noqa: E402


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--model", action="store_true")
    args = parser.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    sentences = [json.loads(line) for line in (ROOT / "experiments/embedding/sentences.jsonl").read_text(encoding="utf-8").splitlines()]
    questions = {s["text"]: v for s, v in zip(sentences, np.load(ROOT / "experiments/embedding/reference.npy")) if s["kind"] == "query"}
    start = time.perf_counter()
    searcher = Searcher.load("S0")
    if not args.model:
        searcher.encode = questions.__getitem__
    docs = sorted(set(searcher.bm25.doc_ids.tolist()))
    print(f"청크 {len(searcher.bm25.chunks)}개, 공고 {docs}, 질문 {len(questions)}개, 색인을 읽고 만드는 데 {time.perf_counter() - start:.2f}초")
    for q in questions:
        searcher.encode(q)          # 모델이 도는 시간은 아래에서 빼고 잰다
    for name, scopes in (("전체", [None]), ("공고 하나로 좁힘", [[d] for d in docs]), ("공고 둘로 좁힘", [[a, b] for a, b in zip(docs, docs[1:])])):
        for method in METHODS:
            start, ranking, counts = time.perf_counter(), [], []
            for scope in scopes:
                for q in questions:
                    found = [c for _, c in searcher.search(q, 10, scope, method)]
                    assert scope is None or all(c["doc_id"] in scope for c in found), "좁힌 공고 밖의 청크"
                    ranking.append([c["chunk_id"] for c in found])
                    counts.append(len(found))
            spent = (time.perf_counter() - start) / len(ranking) * 1000
            digest = hashlib.sha256(json.dumps(ranking).encode()).hexdigest()[:12]
            print(f"{name} {method}: 찾은 횟수 {len(ranking)}, 청크 {min(counts)}~{max(counts)}개, 순위 {digest}, 한 번에 {spent:.2f}ms")


if __name__ == "__main__":
    main()
