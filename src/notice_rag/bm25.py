"""BM25로 찾기. 새 패키지 없이 한글을 낱말과 두 글자 조각으로 나눈다."""

import math
import re
import unicodedata
from collections import Counter, defaultdict

import numpy as np

K1, B = 1.2, 0.75  # 널리 쓰는 값이다. 문항의 결과를 보고 고르지 않았다
AREA_UNIT = re.compile(r"(?<=\d)\s*m2(?![a-z0-9])")
TOKEN = re.compile(r"[가-힣]+|\d+(?:[.,]\d+)*[a-z]*|[a-z]+")


def terms(text):
    """한글은 낱말과 두 글자 조각, 숫자와 영문은 낱말. 조각이 있어야 `보증금은`으로 물어도 `임대보증금`을 찾는다."""
    text = unicodedata.normalize("NFKC", text).casefold()
    for token in TOKEN.findall(AREA_UNIT.sub(" ", text)):  # `22㎡`로 물어도 표의 `22`와 맞게 한다
        yield token
        if "가" <= token[0] <= "힣" and len(token) > 2:
            yield from (token[i : i + 2] for i in range(len(token) - 1))


class BM25Index:
    """MemoryIndex와 같은 꼴로 돌려받는다. 벡터 대신 질문의 글을 넣는다."""

    def __init__(self, chunks):
        self.chunks = sorted(
            chunks, key=lambda c: c["chunk_id"]
        )  # 점수가 같으면 청크 번호 순서로 둔다
        self.doc_ids = np.array([c["doc_id"] for c in self.chunks])
        counts = [Counter(terms(c["text_for_index"])) for c in self.chunks]
        self.lengths = np.array([sum(c.values()) for c in counts], dtype=np.float64)
        postings = defaultdict(list)
        for row, count in enumerate(counts):
            for term, n in count.items():
                postings[term].append((row, n))
        self.postings = {
            term: (
                np.array([r for r, _ in found]),
                np.array([n for _, n in found], dtype=np.float64),
            )
            for term, found in postings.items()
        }

    def search(self, question, k=10, doc_ids=None):
        """→ [(점수, 청크)] 점수가 높은 순서로 k개까지. 질문과 겹치는 낱말이 없는 청크는 넣지 않는다.

        낱말이 드문 정도와 평균 길이를 좁힌 공고 안에서 센다. 그래서 색인에 공고가 늘어도 좁혀 찾은 결과는 그대로다."""
        inside = (
            np.ones(len(self.chunks), dtype=bool)
            if doc_ids is None
            else np.isin(self.doc_ids, list(doc_ids))
        )
        size = int(inside.sum())
        if not size:
            return []
        norms = K1 * (1 - B + B * self.lengths / (self.lengths[inside].mean() or 1))
        scores = np.zeros(len(self.chunks))
        for term in dict.fromkeys(terms(question)):  # 질문에 여러 번 나온 낱말도 한 번만 센다
            if term not in self.postings:
                continue
            rows, counts = self.postings[term]
            here = inside[rows]
            rows, counts = rows[here], counts[here]
            rarity = math.log1p((size - len(rows) + 0.5) / (len(rows) + 0.5))
            scores[rows] += rarity * counts * (K1 + 1) / (counts + norms[rows])
        found = np.flatnonzero(scores)
        best = found[np.argsort(-scores[found], kind="stable")][:k]
        return [(float(scores[i]), self.chunks[i]) for i in best]
