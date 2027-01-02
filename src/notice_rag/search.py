"""벡터와 BM25를 RRF로 합쳐 찾기.

    python -m notice_rag.search "휴학생도 신청할 수 있나요?" --doc 08
    python -m notice_rag.search "휴학생도 신청할 수 있나요?" --method bm25          # 모델 없이 돈다

명령줄은 평가용으로 떼어 둔 공고의 글을 보이지 않는다(held.py). 채점은 Searcher.search를 바로 부른다.
"""

import argparse
import sys
from collections import defaultdict
from functools import lru_cache

from notice_rag.bm25 import BM25Index
from notice_rag.embedding import Embedder
from notice_rag.held import held_out, open_up
from notice_rag.memory_index import MemoryIndex
from preprocessing.chunking import DEFAULT_STRATEGY

METHODS = ("vector", "bm25", "hybrid")
DEPTH = 30  # 합치기 전에 방법마다 고를 개수
RRF_K = 60  # RRF를 처음 낸 논문의 값이다. 문항의 결과를 보고 고르지 않았다


def fuse(rankings, k):
    """순위 목록들 → 합친 [(점수, 청크)]. 점수는 1 / (RRF_K + 순위)의 합이고, 같으면 청크 번호 순서로 둔다."""
    scores, chunks = defaultdict(float), {}
    for ranking in rankings:
        for rank, (_, chunk) in enumerate(ranking, 1):
            scores[chunk["chunk_id"]] += 1 / (RRF_K + rank)
            chunks.setdefault(chunk["chunk_id"], chunk)
    best = sorted(scores, key=lambda i: (-scores[i], i))[:k]
    return [(scores[i], chunks[i]) for i in best]


def question_encoder():
    """질문 → 벡터. 모델은 처음 쓸 때 읽고, 같은 질문은 다시 셈하지 않는다."""
    embedder = lru_cache(1)(Embedder)
    return lru_cache(1024)(lambda question: embedder().encode([question], "query")[0])


class Searcher:
    """세 방법을 같은 모양으로 부른다. vectors에는 MemoryIndex 대신 PgIndex를 넣어도 된다."""

    def __init__(self, vectors, bm25, encode=None):
        self.vectors, self.bm25, self.encode, self._after = (
            vectors,
            bm25,
            encode or question_encoder(),
            None,
        )

    @classmethod
    def load(cls, strategy=DEFAULT_STRATEGY):
        index = MemoryIndex.load(strategy)
        return cls(index, BM25Index(index.chunks))

    def after(self, chunk):
        """같은 공고에서 바로 뒤에 이어지는 청크. 마지막이면 None. 글자 수로 잘라 답이 다음 청크로 넘어간 때가 있다."""
        if self._after is None:
            kept = self.bm25.chunks  # 청크 번호 순서다
            self._after = {
                a["chunk_id"]: b
                for a, b in zip(kept, kept[1:], strict=False)
                if a["doc_id"] == b["doc_id"]
            }
        return self._after.get(chunk["chunk_id"])

    def rare(self, phrases, doc_id):
        """바꾼 말들을 그 공고에 드물게 나오는 것부터 늘어놓는다. 드문 정도는 든 낱말 가운데 가장 드문 것의 청크 수로 본다. 하나도 나오지 않는 말은 뺀다."""
        texts = [c["text_raw"] for c in self.bm25.chunks if c["doc_id"] == doc_id]
        counts = [
            (min((n for w in p.split() if (n := sum(w in t for t in texts))), default=0), p)
            for p in phrases
        ]
        return [p for n, p in sorted(counts, key=lambda x: x[0]) if n]

    def search(self, question, k=10, doc_ids=None, method="hybrid"):
        """→ [(점수, 청크)] 순위가 높은 순서로 k개까지. doc_ids를 주면 그 공고에서만 찾는다. 점수는 방법끼리 견줄 수 없다."""
        if method not in METHODS:
            raise ValueError(f"모르는 방법: {method}. {METHODS} 가운데 하나")
        if method == "bm25":
            return self.bm25.search(question, k, doc_ids)
        if method == "vector":
            return self.vectors.search(self.encode(question), k, doc_ids)
        return fuse(
            [
                self.vectors.search(self.encode(question), DEPTH, doc_ids),
                self.bm25.search(question, DEPTH, doc_ids),
            ],
            k,
        )


def main():
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("question")
    parser.add_argument("--doc", nargs="+", metavar="공고번호", help="이 공고에서만 찾는다")
    parser.add_argument("--method", choices=METHODS, default="hybrid")
    parser.add_argument("-k", type=int, default=5)
    parser.add_argument("--strategy", default=DEFAULT_STRATEGY)
    args = parser.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    searcher, held = Searcher.load(args.strategy), held_out()
    allowed = [
        d for d in args.doc or sorted({c["doc_id"] for c in searcher.bm25.chunks}) if d not in held
    ]
    if held & set(args.doc or []):
        print(f"평가용으로 떼어 둔 공고라 찾지 않음: {', '.join(d for d in args.doc if d in held)}")
    if not allowed:
        raise SystemExit("찾을 공고가 없다")
    found = searcher.search(args.question, args.k, allowed, args.method)
    for rank, (score, chunk) in enumerate(found, 1):
        print(
            f"{rank}. {score:.4f} {chunk['chunk_id']} {chunk['pages']}쪽  {' '.join(chunk['text_raw'].split())[:90]}"
        )
    if not found:
        print("찾은 것이 없음")


if __name__ == "__main__":
    open_up()
    main()
