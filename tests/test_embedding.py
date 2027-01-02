"""임베딩 파일과 메모리 검색의 작은 시험. 모델 없이 돈다: python -m unittest discover -s tests"""

import copy
import json
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from notice_rag import embedding  # noqa: E402
from notice_rag.embedding import (  # noqa: E402
    DIM,
    Embedder,
    input_hash,
    load_chunks,
    load_vectors,
    model_input,
    save_vectors,
)
from notice_rag.memory_index import MemoryIndex  # noqa: E402
from preprocessing.chunking import DEFAULT_STRATEGY  # noqa: E402


def make_chunks(*numbers, doc_id="99"):
    return [
        {
            "chunk_id": f"{doc_id}-S0-{n:04d}",
            "doc_id": doc_id,
            "pages": [n],
            "text_raw": f"글 {n}",
            "text_for_index": f"글 {n}",
        }
        for n in numbers
    ]


def unit(rng, n):
    vectors = rng.normal(size=(n, DIM))
    return (vectors / np.linalg.norm(vectors, axis=1, keepdims=True)).astype("<f4")


class FakeModel:
    """낱말 하나를 토큰 하나로 세고, 받은 글을 남긴다."""

    def tokenizer(self, texts, truncation):
        return {"input_ids": [t.split() for t in texts]}

    def encode(self, texts, **options):
        self.seen, self.options = texts, options
        return np.ones((len(texts), DIM))


class EmbedderTest(unittest.TestCase):
    def setUp(self):
        self.embedder = Embedder.__new__(Embedder)
        self.embedder.model = FakeModel()

    def test_prefix_and_spaces(self):
        self.assertEqual(
            model_input(" 보증금\n| 단지 |  금액 \u3000", "passage"),
            "passage: 보증금 | 단지 | 금액",
        )
        vectors = self.embedder.encode(["보증금은? "], "query")
        self.assertEqual(self.embedder.model.seen, ["query: 보증금은?"])
        self.assertTrue(self.embedder.model.options["normalize_embeddings"])
        self.assertEqual(vectors.dtype, np.float32)

    def test_too_long_text_is_an_error(self):
        self.embedder.encode(["가 " * 511], "passage")  # passage:까지 512
        with self.assertRaisesRegex(ValueError, r"\(1, 513\)"):
            self.embedder.encode(["가", "가 " * 512], "passage")


class VectorFileTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.chunks, self.vectors = make_chunks(1, 2, 3), unit(np.random.default_rng(0), 3)
        save_vectors(self.folder, "99", self.chunks, self.vectors)

    def test_round_trip(self):
        vectors, info = load_vectors(self.folder, "99", self.chunks)
        self.assertEqual(vectors.tobytes(), self.vectors.tobytes())
        self.assertEqual(
            (info["chunks"], info["dim"], info["revision"]), (3, DIM, embedding.REVISION)
        )

    def test_changed_chunks_are_rejected(self):
        for change in (
            lambda c: c[1].update(text_for_index="다른 글"),
            lambda c: c.pop(),
            lambda c: c.reverse(),
            lambda c: c[0].update(chunk_id="99-S0-0009"),
        ):
            chunks = copy.deepcopy(self.chunks)
            change(chunks)
            with self.assertRaisesRegex(ValueError, "input_sha256"):
                load_vectors(self.folder, "99", chunks)

    def test_changed_vectors_or_model_are_rejected(self):
        np.save(self.folder / "99.npy", self.vectors[::-1])
        with self.assertRaisesRegex(ValueError, "vectors_sha256"):
            load_vectors(self.folder, "99", self.chunks)
        np.save(self.folder / "99.npy", self.vectors)
        info = json.loads((self.folder / "99.json").read_text(encoding="utf-8"))
        (self.folder / "99.json").write_text(
            json.dumps({**info, "revision": "다른 판"}), encoding="utf-8"
        )
        with self.assertRaisesRegex(ValueError, "revision"):
            load_vectors(self.folder, "99", self.chunks)

    def test_hash_ignores_line_endings(self):
        lines = [json.dumps(c, ensure_ascii=False) for c in self.chunks]
        (self.folder / "S0").mkdir()
        for end in ("\n", "\r\n"):
            (self.folder / "S0" / "99.jsonl").write_bytes((end.join(lines) + end).encode("utf-8"))
            self.assertEqual(
                input_hash(load_chunks("S0", "99", self.folder)), input_hash(self.chunks)
            )


class MemoryIndexTest(unittest.TestCase):
    def test_same_as_comparing_one_by_one(self):
        rng = np.random.default_rng(1)
        chunks = make_chunks(*range(40), doc_id="08") + make_chunks(*range(30), doc_id="13")
        vectors, query = unit(rng, 70), unit(rng, 1)[0]
        index = MemoryIndex(chunks, vectors)
        for doc_ids in (None, ["13"], ["08", "13"]):
            expected = sorted(
                (
                    (
                        sum(float(a) * float(b) for a, b in zip(v, query, strict=False)),
                        c["chunk_id"],
                    )
                    for c, v in zip(chunks, vectors, strict=False)
                    if doc_ids is None or c["doc_id"] in doc_ids
                ),
                reverse=True,
            )[:10]
            found = index.search(query, 10, doc_ids)
            self.assertEqual([c["chunk_id"] for _, c in found], [i for _, i in expected])
            np.testing.assert_allclose([s for s, _ in found], [s for s, _ in expected], atol=1e-12)

    def test_equal_scores_follow_chunk_id(self):
        same = np.repeat(unit(np.random.default_rng(2), 1), 4, axis=0)
        found = MemoryIndex(make_chunks(3, 1, 4, 2), same).search(same[0], 3)
        self.assertEqual([c["pages"] for _, c in found], [[1], [2], [3]])

    def test_filter_without_match_finds_nothing(self):
        index = MemoryIndex(make_chunks(1, 2), unit(np.random.default_rng(3), 2))
        self.assertEqual(index.search(index.vectors[0], 5, ["없는 공고"]), [])
        self.assertEqual(index.search(index.vectors[0], 5, []), [])
        self.assertEqual(len(index.search(index.vectors[0], 5)), 2)


@unittest.skipUnless(
    list(embedding.vector_folder(DEFAULT_STRATEGY).glob("*.npy")),
    "색인을 아직 만들지 않음: python -m notice_rag.index build",
)
class SavedVectorsTest(unittest.TestCase):
    """만들어 둔 벡터가 지금의 청크로 만든 것인지. 맞지 않으면 load가 오류를 낸다. 기록과 같은지는 test_index.py에서 본다."""

    def test_saved_notices(self):
        index = MemoryIndex.load()
        self.assertEqual(index.vectors.shape, (len(index.chunks), DIM))
        np.testing.assert_allclose(np.linalg.norm(index.vectors, axis=1), 1, atol=1e-6)
        for path in embedding.vector_folder(DEFAULT_STRATEGY).glob("*.json"):
            self.assertLessEqual(
                json.loads(path.read_text(encoding="utf-8"))["max_tokens"], embedding.MAX_TOKENS
            )

    def test_each_chunk_finds_itself(self):
        index = MemoryIndex.load()
        # 색인할 글이 똑같은 청크가 여러 공고에 있으면 번호가 앞선 것이 1위다
        wrong = [
            c["chunk_id"]
            for c, v in list(zip(index.chunks, index.vectors, strict=False))[::10]
            if index.search(v, 1)[0][1]["text_for_index"] != c["text_for_index"]
        ]
        self.assertEqual(wrong, [])


if __name__ == "__main__":
    unittest.main()
