"""색인에서 뺄 블록과, 만든 색인이 기록과 같은지의 작은 시험. 모델 없이 돈다"""

import csv
import inspect
import json
import re
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from notice_rag import index, pg_store  # noqa: E402
from notice_rag.embedding import CHUNKS, vector_folder  # noqa: E402
from notice_rag.memory_index import MemoryIndex  # noqa: E402
from notice_rag.search import Searcher  # noqa: E402
from preprocessing import chunking  # noqa: E402
from preprocessing.chunking import DEFAULT_STRATEGY, load_blocks, text_hash  # noqa: E402


class SkipTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.blocks = [{"block_id": f"99-p001-0{n}", "text": f"글 {n}"} for n in (1, 2, 3)]
        (self.root / "99.jsonl").write_text(
            "".join(json.dumps(b, ensure_ascii=False) + "\n" for b in self.blocks), encoding="utf-8"
        )

    def skips(self, *rows):
        path = self.root / "skips.csv"
        path.write_text(
            "block_id,doc_id,text_sha256\n" + "".join(",".join(r) + "\n" for r in rows),
            encoding="utf-8",
        )
        return path

    def test_only_listed_block_is_left_out(self):
        path = self.skips(
            ("99-p001-02", "99", text_hash("글 2")), ("98-p001-01", "98", "다른 공고의 것")
        )
        self.assertEqual(
            [b["block_id"] for b in load_blocks("99", self.root, path)],
            ["99-p001-01", "99-p001-03"],
        )

    def test_changed_or_missing_block_is_an_error(self):
        for row in (
            ("99-p001-02", "99", text_hash("고친 글")),
            ("99-p001-09", "99", text_hash("글 9")),
        ):
            with self.assertRaisesRegex(ValueError, "색인에서 빼기로 한 블록"):
                load_blocks("99", self.root, self.skips(row))

    def test_list_in_repository(self):
        """뺀 것마다 까닭과 대신 볼 곳이 있고, 대신 볼 블록은 색인에 들어간다."""
        with open(chunking.SKIPS, encoding="utf-8-sig", newline="") as f:
            rows = list(csv.DictReader(f))
        self.assertEqual([r["block_id"] for r in rows], ["50-p004-04"])
        self.assertTrue(all(r["reason"] and r["instead"] and r["decided"] for r in rows))
        kept = {b["block_id"]: b["keep"] for b in load_blocks("50")}
        self.assertNotIn("50-p004-04", kept)
        self.assertTrue(kept["50-p015-03"])


class DefaultStrategyTest(unittest.TestCase):
    """색인과 검색이 서로 다른 청크를 기본으로 쓰면, 만들지 않은 색인을 찾거나 고르지 않은 방법으로 답한다."""

    def test_functions_share_the_default(self):
        for function in (MemoryIndex.load, Searcher.load, pg_store.load, pg_store.PgIndex):
            self.assertEqual(
                inspect.signature(function).parameters["strategy"].default,
                DEFAULT_STRATEGY,
                function,
            )
        self.assertIn(DEFAULT_STRATEGY, index.STRATEGIES)

    def test_no_other_default_is_written_in_code(self):
        files = [
            *(chunking.ROOT / "src" / "notice_rag").glob("*.py"),
            *(chunking.ROOT / "eval").glob("*.py"),
        ]
        found = {
            f.name: re.findall(
                r"""(?:default|strategy)\s*=\s*[\[(]*["']S\d\w*["']""",
                f.read_text(encoding="utf-8"),
            )
            for f in files
        }
        self.assertEqual({name: lines for name, lines in found.items() if lines}, {})


class ManifestTest(unittest.TestCase):
    def test_every_notice_is_recorded(self):
        rows, doc_ids = index.read_manifest(), {p.stem for p in chunking.BLOCKS.glob("*.jsonl")}
        self.assertEqual(set(rows), {(s, d) for s in index.STRATEGIES for d in doc_ids})
        self.assertEqual({d for (_, d), r in rows.items() if r["skipped"]}, {"50"})
        self.assertTrue(
            all(
                int(r["chunks"]) == sum(int(r[k]) for k in ("text", "table", "mixed"))
                and int(r["max_tokens"]) <= 512
                for r in rows.values()
            )
        )

    def test_lines_hash_sees_order_and_content(self):
        a, b = {"text": "가"}, {"text": "나"}
        self.assertEqual(len({index.lines_hash(x) for x in ([a, b], [b, a], [a], [a, b, b])}), 4)

    def test_saved_files_match_the_record(self):
        """파일이 있는 공고만 본다. 저장소를 막 받은 PC에는 청크와 벡터가 없다."""
        some = {
            key: r
            for key, r in index.read_manifest().items()
            if (CHUNKS / key[0] / f"{key[1]}.jsonl").exists()
            and (vector_folder(key[0]) / f"{key[1]}.npy").exists()
        }
        if not some:
            self.skipTest("색인을 아직 만들지 않음: python -m notice_rag.index build")
        self.assertEqual(index.check(some)[0], [])

    def test_missing_files_are_reported(self):
        key, row = next(iter(index.read_manifest().items()))
        with mock.patch.object(index, "load_chunks", side_effect=FileNotFoundError):
            self.assertEqual(index.check({key: row}), ([f"{key[0]} {key[1]}: 파일이 없음"], []))


if __name__ == "__main__":
    unittest.main()
