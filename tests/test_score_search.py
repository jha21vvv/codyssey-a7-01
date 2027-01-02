"""검색 채점 코드의 시험. 손으로 만든 문항과 순위로 센 값을 견준다: python -m unittest discover -s tests"""

import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "eval"))
import score_search  # noqa: E402
from score_search import SCOPES, holds, measure, report, select  # noqa: E402


def chunk(n, text, doc_id="01", pages=(1,)):
    return {
        "chunk_id": f"{doc_id}-S0-{n:04d}",
        "doc_id": doc_id,
        "pages": list(pages),
        "text_raw": text,
    }


def item(number, *evidence, group="A", checked_by="사람"):
    return {
        "id": f"q{number}",
        "group": group,
        "question": f"질문 {number}",
        "checked_by": checked_by,
        "evidence": [{"doc_id": d, "page": p, "quote": q} for d, p, q in evidence],
    }


FILLER = [chunk(n, f"다른 글 {n}") for n in range(100, 112)]
A, B, C = chunk(1, "가가"), chunk(2, "나나"), chunk(3, "다다", doc_id="02")
CHUNKS = [A, B, C, *FILLER]


def at(places):
    """{순위: 청크}로 상위 10개를 만든다."""
    return [places.get(n, FILLER[n]) for n in range(1, 11)]


# q1은 근거 하나, q2는 근거 둘(공고 둘), q3은 근거 하나. 방법마다 근거가 나올 순위를 정해 둔다
ITEMS = [
    item(1, ("01", 1, "가가")),
    item(2, ("01", 1, "나나"), ("02", 1, "다다"), group="B"),
    item(3, ("01", 1, "가가")),
]
RANKING = {
    "vector": {"질문 1": at({2: A}), "질문 2": at({1: B, 8: C}), "질문 3": at({})},
    "bm25": {"질문 1": at({6: A}), "질문 2": at({4: B}), "질문 3": at({10: A})},
    "hybrid": {"질문 1": at({1: A}), "질문 2": at({2: B, 5: C}), "질문 3": at({})},
}


class FakeSearcher:
    def __init__(self, ranking=RANKING):
        self.ranking, self.calls, self.bm25 = ranking, [], SimpleNamespace(chunks=CHUNKS)

    def search(self, question, k, doc_ids, method):
        self.calls.append((question, k, doc_ids, method))
        return [(0.0, c) for c in self.ranking[method][question][:k]]


class EvidenceTest(unittest.TestCase):
    def test_document_page_and_quote_must_all_match(self):
        row = {"doc_id": "01", "page": 3, "quote": "84,960 16,992 339,000"}
        table = "| 단지 | 보증금 |\n|---|---|\n| 84,960 | 16,992 |\n 339,000 |"
        self.assertTrue(holds(chunk(1, table, pages=(2, 3)), row))
        self.assertFalse(holds(chunk(1, table, pages=(2, 4)), row))
        self.assertFalse(holds(chunk(1, table, doc_id="02", pages=(3,)), row))
        self.assertFalse(
            holds(chunk(1, "| 84,960 | 16,992 |", pages=(3,)), row)
        )  # 앞부분만 든 청크


class SelectTest(unittest.TestCase):
    def test_reasons(self):
        items = [
            item(1, ("01", 1, "가")),
            item(2, ("01", 1, "가"), checked_by=""),
            item(3, ("01", 1, "가"), checked_by=" "),
            item(4),
            item(5, ("01", 1, "가"), ("09", 1, "가")),
            item(6, ("01", 1, "가"), checked_by=None),
        ]
        usable, left_out = select(items, ["01", "02"])
        self.assertEqual([i["id"] for i in usable], ["q1"])
        self.assertEqual(
            left_out,
            {
                "사람이 확인하지 않음": ["q2", "q3", "q6"],
                "근거가 적혀 있지 않음": ["q4"],
                "근거의 공고가 색인에 없음": ["q5"],
            },
        )


class MeasureTest(unittest.TestCase):
    def test_ranks_and_scopes(self):
        searcher = FakeSearcher()
        ranks = measure(ITEMS, searcher.search)
        for scope in SCOPES:
            self.assertEqual(ranks[scope, "vector"], {"q1": [2], "q2": [1, 8], "q3": [None]})
            self.assertEqual(ranks[scope, "bm25"], {"q1": [6], "q2": [4, None], "q3": [10]})
            self.assertEqual(ranks[scope, "hybrid"], {"q1": [1], "q2": [2, 5], "q3": [None]})
        self.assertEqual(
            {(q, None if d is None else tuple(d)) for q, _, d, _ in searcher.calls},
            {
                ("질문 1", ("01",)),
                ("질문 1", None),
                ("질문 2", ("01", "02")),
                ("질문 2", None),
                ("질문 3", ("01",)),
                ("질문 3", None),
            },
        )
        self.assertEqual({k for _, k, _, _ in searcher.calls}, {10})

    def test_report_by_hand(self):
        text = report(ITEMS, measure(ITEMS, FakeSearcher().search))
        # 벡터만: (1/2 + 1/1 + 0) / 3, BM25만: (1/6 + 1/4 + 1/10) / 3, 합친 것: (1 + 1/2 + 0) / 3
        for line in (
            "| 벡터만 | 1/3 (33%) | 2/3 (67%) | 2/3 (67%) | 2/3 (67%) | 0.500 |",
            "| BM25만 | 0/3 (0%) | 2/3 (67%) | 1/3 (33%) | 3/3 (100%) | 0.172 |",
            "| 합친 것 | 2/3 (67%) | 2/3 (67%) | 2/3 (67%) | 2/3 (67%) | 0.500 |",
            "| A | 1/2 (50%) | 0/2 (0%) | 1/2 (50%) |",
            "| B | 0/1 (0%) | 0/1 (0%) | 1/1 (100%) |",
            "- `모두 상위 5`에서 합친 것이 벡터만보다 좋아진 문항 1, 나빠진 문항 0",
            "- `모두 상위 5`에서 합친 것이 BM25만보다 좋아진 문항 2, 나빠진 문항 0",
        ):
            self.assertEqual(text.count(line), len(SCOPES), line)


class MainTest(unittest.TestCase):
    def run_main(self, items, *options):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "questions.jsonl"
            path.write_text(
                "".join(json.dumps(i, ensure_ascii=False) + "\n" for i in items), encoding="utf-8"
            )
            searcher, out = FakeSearcher(), io.StringIO()
            with (
                mock.patch.object(score_search.Searcher, "load", return_value=searcher),
                contextlib.redirect_stdout(out),
            ):
                code = score_search.main([str(path), *options])
        return code, out.getvalue(), searcher.calls

    def test_no_checked_question_gives_no_score(self):
        code, text, calls = self.run_main([{**i, "checked_by": ""} for i in ITEMS])
        self.assertEqual((code, calls), (1, []))
        self.assertIn("점수를 내지 않았다. 잴 수 있는 문항이 0개다.", text)
        self.assertIn("- 뺀 문항 3개, 사람이 확인하지 않음: q1, q2, q3", text)
        self.assertNotIn("%", text)

    def test_unchecked_question_does_not_change_the_score(self):
        unchecked = {**ITEMS[2], "checked_by": ""}
        code, text, calls = self.run_main([ITEMS[0], ITEMS[1], unchecked], "--detail")
        self.assertEqual(code, 0)
        self.assertIn("문항 3개 가운데 2개를 잰다", text)
        self.assertIn("| 벡터만 | 1/2 (50%) | 2/2 (100%) | 2/2 (100%) | 2/2 (100%) | 0.750 |", text)
        self.assertIn("| q2 | 전체 | 1, 8 | 4, - | 2, 5 |", text)
        self.assertNotIn("질문 3", {q for q, *_ in calls})

    def test_evidence_in_no_chunk_is_reported(self):
        lost = {**ITEMS[0], "evidence": [{"doc_id": "01", "page": 1, "quote": "잘린 글"}]}
        code, text, _ = self.run_main([lost])
        self.assertEqual(code, 0)
        self.assertIn("- 어느 청크에도 온전히 없는 근거: q1 01번 1쪽 잘린 글", text)
        self.assertIn("| 벡터만 | 0/1 (0%) | 0/1 (0%) | 0/1 (0%) | 0/1 (0%) | 0.000 |", text)


if __name__ == "__main__":
    unittest.main()
