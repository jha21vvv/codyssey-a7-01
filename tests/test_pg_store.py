"""pgvector 저장소의 시험. DB가 없으면 건너뛴다: docker compose up -d --wait 뒤에 PGPASSWORD를 두고 돌린다"""

import json
import os
import sys
import tempfile
import unittest
from importlib.util import find_spec
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from notice_rag import pg_store  # noqa: E402
from notice_rag.embedding import DIM, save_vectors, vector_folder  # noqa: E402
from notice_rag.memory_index import MemoryIndex  # noqa: E402

STRATEGY = "TEST"


def write(root, doc_id, vectors, text="글", context=None):
    """청크와 벡터 파일을 만든다. 따옴표와 역슬래시, 빈 목록도 그대로 들어가야 한다."""
    chunks = [
        {
            "chunk_id": f"{doc_id}-{STRATEGY}-{n:04d}",
            "doc_id": doc_id,
            "pages": [n, n + 1],
            "section_path": ["1. '자격'", "가"] if n else [],
            "kind": "text",
            "text_raw": f'{text} {n}\n| "a" | {{b}} \\ |',
            "text_for_index": f"{text} {n}",
            "block_ids": [f"{doc_id}-{n}"],
            **({"context": f"{context} {n}"} if context else {}),
        }
        for n in range(len(vectors))
    ]
    path = root / "chunks" / STRATEGY / f"{doc_id}.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        "".join(json.dumps(c, ensure_ascii=False) + "\n" for c in chunks), encoding="utf-8"
    )
    save_vectors(vector_folder(STRATEGY, root / "vectors"), doc_id, chunks, vectors)


class TextTest(unittest.TestCase):
    def test_vector_text_keeps_every_bit(self):
        v = np.random.default_rng(0).normal(size=DIM).astype("<f4") * np.float32(1e-3)
        self.assertEqual(
            np.array(pg_store.to_text(v)[1:-1].split(","), dtype="<f4").tobytes(), v.tobytes()
        )


@unittest.skipUnless(
    os.environ.get("PGPASSWORD") and find_spec("psycopg"), "PGPASSWORD나 psycopg가 없음"
)
class DatabaseTest(unittest.TestCase):
    """거래 하나 안에서 돌리고 되돌리므로 넣어 둔 청크는 바뀌지 않는다."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.conn = pg_store.connect()
        self.addCleanup(self.conn.close)
        self.addCleanup(self.conn.rollback)
        self.conn.execute("SELECT 1")  # 여기서 거래가 시작돼, load의 거래는 그 안에 든다
        vectors = np.random.default_rng(1).normal(size=(12, DIM))
        self.vectors = (vectors / np.linalg.norm(vectors, axis=1, keepdims=True)).astype("<f4")
        self.vectors[3] = self.vectors[2]  # 점수가 같은 두 청크
        write(self.root, "98", self.vectors[:6])
        write(self.root, "99", self.vectors[6:])

    def load(self):
        return pg_store.load(self.conn, STRATEGY, self.root / "chunks", self.root / "vectors")

    def test_same_as_memory(self):
        self.assertEqual(self.load(), 12)
        memory, database = (
            MemoryIndex.load(STRATEGY, self.root / "chunks", self.root / "vectors"),
            pg_store.PgIndex(self.conn, STRATEGY),
        )
        for doc_ids in (None, ["99"], ["98", "99"], ["없는 공고"], []):
            a, b = (
                memory.search(self.vectors[2], 5, doc_ids),
                database.search(self.vectors[2], 5, doc_ids),
            )
            self.assertEqual([c for _, c in a], [c for _, c in b])
            np.testing.assert_allclose([s for s, _ in a], [s for s, _ in b], atol=1e-6)

    def test_context_comes_back_only_where_it_was(self):
        """S3부터의 청크에는 context가 있고 S0에는 없다. 옛 표에 열이 없어도 넣을 때 생긴다."""
        self.conn.execute("DROP TABLE IF EXISTS chunks")
        self.conn.execute(
            pg_store.SCHEMA.replace(" context text,", "").replace(
                "ALTER TABLE chunks ADD COLUMN IF NOT EXISTS context text;", ""
            )
        )
        write(self.root, "98", self.vectors[:6], context="공고명 > 절")
        self.load()
        found = {
            c["chunk_id"]: c
            for _, c in pg_store.PgIndex(self.conn, STRATEGY).search(self.vectors[0], 12)
        }
        self.assertEqual(
            found,
            {
                c["chunk_id"]: c
                for c in MemoryIndex.load(
                    STRATEGY, self.root / "chunks", self.root / "vectors"
                ).chunks
            },
        )
        self.assertEqual(
            (found["98-TEST-0001"]["context"], "context" in found["99-TEST-0001"]),
            ("공고명 > 절 1", False),
        )

    def test_loading_again_replaces(self):
        self.load()
        write(self.root, "98", self.vectors[:2], text="새 글")
        self.assertEqual(self.load(), 8)
        rows = self.conn.execute(
            "SELECT text_for_index FROM chunks WHERE strategy = %s AND doc_id = '98' ORDER BY chunk_id",
            (STRATEGY,),
        ).fetchall()
        self.assertEqual(rows, [("새 글 0",), ("새 글 1",)])


if __name__ == "__main__":
    unittest.main()
