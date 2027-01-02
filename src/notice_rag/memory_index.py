"""메모리에서 벡터로 찾기. 근사 색인 없이 모두 견준다. DB 없이 청크와 벡터 파일만으로 돈다."""

import numpy as np

from notice_rag.embedding import CHUNKS, VECTORS, load_chunks, load_vectors, vector_folder
from preprocessing.chunking import DEFAULT_STRATEGY


class MemoryIndex:
    def __init__(self, chunks, vectors):
        # 점수가 같으면 청크 번호 순서로 둔다. 미리 이 순서로 놓고 순서를 지키는 정렬을 쓴다
        order = sorted(range(len(chunks)), key=lambda i: chunks[i]["chunk_id"])
        self.chunks = [chunks[i] for i in order]
        self.vectors = np.asarray(vectors)[order].astype(np.float64)
        self.doc_ids = np.array([c["doc_id"] for c in self.chunks])

    @classmethod
    def load(cls, strategy=DEFAULT_STRATEGY, chunk_root=CHUNKS, vector_root=VECTORS):
        """벡터 파일이 있는 공고를 모두 읽는다."""
        folder = vector_folder(strategy, vector_root)
        chunks, vectors = [], []
        for path in sorted(folder.glob("*.npy")):
            chunks.append(load_chunks(strategy, path.stem, chunk_root))
            vectors.append(load_vectors(folder, path.stem, chunks[-1])[0])
        if not chunks:
            raise FileNotFoundError(
                f"{folder}에 벡터가 없음. 먼저 만드세요: python -m notice_rag.index build --strategy {strategy}"
            )
        return cls([c for part in chunks for c in part], np.concatenate(vectors))

    def search(self, query, k=10, doc_ids=None):
        """→ [(점수, 청크)] 점수가 높은 순서로 k개까지. 길이가 1인 벡터라 내적이 곧 코사인 유사도다. doc_ids를 주면 그 공고에서만 찾는다."""
        rows = (
            np.arange(len(self.chunks))
            if doc_ids is None
            else np.flatnonzero(np.isin(self.doc_ids, list(doc_ids)))
        )
        scores = self.vectors[rows] @ np.asarray(query, dtype=np.float64)
        best = np.argsort(-scores, kind="stable")[:k]
        return [(float(scores[i]), self.chunks[rows[i]]) for i in best]
