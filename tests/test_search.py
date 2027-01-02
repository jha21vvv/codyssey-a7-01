"""BM25와 RRF의 작은 시험. 모델 없이 돈다: python -m unittest discover -s tests"""

import contextlib
import io
import math
import sys
import unittest
from collections import Counter
from pathlib import Path
from unittest.mock import patch

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from notice_rag import search as module  # noqa: E402
from notice_rag.bm25 import BM25Index, terms  # noqa: E402
from notice_rag.embedding import vector_folder  # noqa: E402
from notice_rag.held import listed  # noqa: E402
from notice_rag.memory_index import MemoryIndex  # noqa: E402
from notice_rag.search import METHODS, Searcher, fuse  # noqa: E402
from preprocessing.chunking import DEFAULT_STRATEGY  # noqa: E402

SOME = ("08", "13", "25", "27", "45")


def make_chunks(doc_id, *texts):
    return [
        {
            "chunk_id": f"{doc_id}-S0-{n:04d}",
            "doc_id": doc_id,
            "pages": [n],
            "text_raw": t,
            "text_for_index": t,
        }
        for n, t in enumerate(texts, 1)
    ]


def ids(found):
    return [c["chunk_id"] for _, c in found]


class CommandLineTest(unittest.TestCase):
    def run_main(self, *words):
        held = sorted(listed())[0]
        searcher = Searcher(
            None,
            BM25Index(make_chunks("08", "청년 보증금") + make_chunks(held, "청년 보증금 비밀")),
        )
        out = io.TextIOWrapper(io.BytesIO(), encoding="utf-8")
        with (
            patch.object(Searcher, "load", lambda strategy: searcher),
            patch.object(module, "held_out", listed),
            patch.object(sys, "argv", ["search", "청년 보증금", "--method", "bm25", *words]),
            contextlib.redirect_stdout(out),
        ):
            stopped = False
            try:
                module.main()
            except SystemExit:
                stopped = True
        out.flush()
        return held, out.buffer.getvalue().decode("utf-8"), stopped

    def test_held_notice_is_not_shown(self):
        """명령줄로 찾을 때도 떼어 둔 공고의 글은 나오지 않는다. 번호를 대지 않아도, 대도 같다"""
        held, text, stopped = self.run_main()
        self.assertEqual(
            ("08-S0-0001" in text, held in text, "비밀" in text, stopped),
            (True, False, False, False),
        )
        for words, shown in ((("--doc", held), False), (("--doc", "08", held), True)):
            _, text, stopped = self.run_main(*words)
            self.assertIn(f"평가용으로 떼어 둔 공고라 찾지 않음: {held}", text)
            self.assertEqual(
                ("08-S0-0001" in text, "비밀" in text, stopped), (shown, False, not shown)
            )


class TermsTest(unittest.TestCase):
    def test_words_and_pieces(self):
        self.assertEqual(
            list(terms("임대보증금은")), ["임대보증금은", "임대", "대보", "보증", "증금", "금은"]
        )
        self.assertEqual(
            list(terms("청년 집")), ["청년", "집"]
        )  # 두 글자까지는 조각을 따로 내지 않는다

    def test_notice_text(self):
        self.assertEqual(
            list(terms("| 22㎡ | 84,960 | 339,000원 |")), ["22", "84,960", "339,000", "원"]
        )
        self.assertEqual(list(terms("전용 85m² 이하, 29B형")), ["전용", "85", "이하", "29b", "형"])
        self.assertEqual(
            list(terms("주택Ⅰ ① 2026.05.07. SH")), ["주택", "i", "1", "2026.05.07", "sh"]
        )
        self.assertEqual(list(terms("-  \u200c|---|※ ")), [])


class BM25Test(unittest.TestCase):
    """길이 3, 2, 1인 청크 셋(평균 2). 식은 ln(1 + (N - n + 0.5) / (n + 0.5)) × f × 2.2 / (f + 1.2 × (0.25 + 0.75 × 길이 / 평균))"""

    def setUp(self):
        self.small = make_chunks("01", "금액 금액 청년", "금액 서류", "서류")

    def check(self, found, expected):
        self.assertEqual(ids(found), [f"01-S0-{n:04d}" for n, _ in expected])
        np.testing.assert_allclose([s for s, _ in found], [s for _, s in expected], atol=1e-6)

    def test_by_hand(self):
        index = BM25Index(self.small)
        # 금액: 셋 중 둘 → ln 1.6 = 0.470004. 1번은 × 4.4 / 3.65, 2번은 × 2.2 / 2.2
        self.check(index.search("금액"), [(1, 0.566580), (2, 0.470004)])
        # 서류: ln 1.6, 청년: 셋 중 하나 → ln(8/3) = 0.980829. 1번은 청년 × 2.2 / 2.65, 3번은 서류 × 2.2 / 1.75
        self.check(index.search("서류 청년 서류"), [(1, 0.814273), (3, 0.590862), (2, 0.470004)])
        self.check(index.search("서류 청년", k=1), [(1, 0.814273)])

    def test_no_shared_word_finds_nothing(self):
        index = BM25Index(self.small)
        for question, doc_ids in (
            ("자동차", None),
            ("", None),
            ("금액", ["없는 공고"]),
            ("금액", []),
        ):
            self.assertEqual(index.search(question, 10, doc_ids), [])
        self.assertEqual(BM25Index(make_chunks("01", "|---|", "※")).search("금액"), [])

    def test_narrowed_search_ignores_other_notices(self):
        """다른 공고를 더해도 좁혀 찾은 점수가 그대로다."""
        index = BM25Index(make_chunks("02", "금액 " * 9, "청년 금액") + self.small)
        self.check(
            index.search("서류 청년", doc_ids=["01"]), [(1, 0.814273), (3, 0.590862), (2, 0.470004)]
        )
        self.assertEqual({c["doc_id"] for _, c in index.search("금액")}, {"01", "02"})

    def test_equal_scores_follow_chunk_id(self):
        index = BM25Index(make_chunks("01", *["금액 청년"] * 5)[::-1])
        self.assertEqual(ids(index.search("청년", 3)), ["01-S0-0001", "01-S0-0002", "01-S0-0003"])


class FuseTest(unittest.TestCase):
    def test_by_hand(self):
        a, b, c, d = make_chunks("01", *"가나다라")
        found = fuse([[(0.9, a), (0.8, b), (0.7, c)], [(5.0, b), (4.0, d)]], 10)
        self.assertEqual(ids(found), ids([(0, b), (0, a), (0, d), (0, c)]))
        np.testing.assert_allclose(
            [s for s, _ in found], [1 / 62 + 1 / 61, 1 / 61, 1 / 62, 1 / 63], rtol=1e-12
        )
        self.assertEqual(ids(fuse([[(0.9, a)], [(5.0, b)]], 1)), ["01-S0-0001"])
        self.assertEqual(fuse([[], []], 5), [])

    def test_equal_sums_follow_chunk_id(self):
        """1/63 + 1/84 = 1/72 + 1/72 = 1/36. 두 목록에서 3위와 24위인 청크와, 둘 다 12위인 청크는 점수가 같다."""
        chunks = make_chunks("01", *map(str, range(60)))
        for low, high in ((0, 1), (1, 0)):
            both, split = chunks[low], chunks[high]
            first, second = chunks[2:26], chunks[26:50]
            first[2], first[11], second[23], second[11] = split, both, split, both
            found = fuse([[(0, c) for c in first], [(0, c) for c in second]], 2)
            self.assertEqual(ids(found), ["01-S0-0001", "01-S0-0002"])
            self.assertEqual(found[0][0], found[1][0])


@unittest.skipUnless(
    all((vector_folder(DEFAULT_STRATEGY) / f"{d}.npy").exists() for d in SOME),
    "색인을 아직 만들지 않음: python -m notice_rag.index build",
)
class SearcherTest(unittest.TestCase):
    def test_rarest_first(self):
        """그 공고에 드물게 나오는 말이 앞이다. 나오지 않는 말은 빼고, 다른 공고의 글은 세지 않는다"""
        searcher = Searcher(
            None,
            BM25Index(
                make_chunks("08", "제출서류 안내", "제출서류 발급처", "금융권 대출 안내")
                + make_chunks("13", "금융권 대출", "금융권 대출", "금융권 대출")
            ),
            encode=len,
        )
        self.assertEqual(
            searcher.rare(["제출서류 구비서류", "금융권 대출 기금대출", "주택개방"], "08"),
            ["금융권 대출 기금대출", "제출서류 구비서류"],
        )
        self.assertEqual(searcher.rare([], "08"), [])

    """공고 다섯의 청크로 돌린다. 50개를 모두 쓰면 하나씩 세는 견줌이 오래 걸린다. 질문의 벡터 자리에는 저장된 청크의 벡터를 넣는다."""

    @classmethod
    def setUpClass(cls):
        whole = MemoryIndex.load()
        kept = [i for i, d in enumerate(whole.doc_ids) if d in SOME]
        index = MemoryIndex([whole.chunks[i] for i in kept], whole.vectors[kept])
        cls.index, cls.bm25 = index, BM25Index(index.chunks)
        cls.questions = {
            "휴학생도 대학생 계층으로 넣을 수 있나요?": index.vectors[10],
            "26㎡에 사는 청년인데 월 임대료가 339,000원 맞나요?": index.vectors[400],
            "당첨자 발표일": index.vectors[700],
            "xyzzy": index.vectors[5],
        }
        cls.searcher = Searcher(index, cls.bm25, cls.questions.__getitem__)

    def test_bm25_same_as_counting_one_by_one(self):
        for question in self.questions:
            for doc_ids in (None, ["13"], ["08", "45"]):
                chunks = [c for c in self.index.chunks if doc_ids is None or c["doc_id"] in doc_ids]
                counts = [Counter(terms(c["text_for_index"])) for c in chunks]
                mean, scores = sum(sum(count.values()) for count in counts) / len(chunks), {}
                for c, count in zip(chunks, counts, strict=False):
                    total = 0
                    for term in set(terms(question)):
                        n = sum(term in other for other in counts)
                        total += (
                            math.log(1 + (len(chunks) - n + 0.5) / (n + 0.5))
                            * count[term]
                            * 2.2
                            / (count[term] + 1.2 * (0.25 + 0.75 * sum(count.values()) / mean))
                        )
                    if total:
                        scores[c["chunk_id"]] = total
                found = self.bm25.search(question, len(chunks), doc_ids)
                self.assertEqual(set(ids(found)), set(scores))
                np.testing.assert_allclose(
                    [s for s, _ in found], [scores[i] for i in ids(found)], rtol=1e-9
                )
                self.assertEqual([s for s, _ in found], sorted((s for s, _ in found), reverse=True))

    def test_three_methods_in_both_scopes(self):
        for question, vector in self.questions.items():
            for doc_ids in (None, ["27"], ["08", "45"]):
                found = {m: self.searcher.search(question, 10, doc_ids, m) for m in METHODS}
                self.assertEqual(ids(found["vector"]), ids(self.index.search(vector, 10, doc_ids)))
                self.assertEqual(ids(found["bm25"]), ids(self.bm25.search(question, 10, doc_ids)))
                # 합친 것은 방법마다 상위 30개까지만 본다
                ranks = [
                    {i: n for n, i in enumerate(ids(r), 1)}
                    for r in (
                        self.index.search(vector, 30, doc_ids),
                        self.bm25.search(question, 30, doc_ids),
                    )
                ]
                points = {
                    i: sum(1 / (60 + r[i]) for r in ranks if i in r) for i in set().union(*ranks)
                }
                self.assertEqual(
                    ids(found["hybrid"]),
                    sorted(points, key=lambda i: (-round(points[i], 12), i))[:10],
                )
                self.assertEqual(
                    ids(found["hybrid"])[:5], ids(self.searcher.search(question, 5, doc_ids))
                )
                for m in METHODS:
                    self.assertTrue(
                        all(doc_ids is None or c["doc_id"] in doc_ids for _, c in found[m])
                    )
                    self.assertEqual(
                        ids(found[m]), ids(self.searcher.search(question, 10, doc_ids, m))
                    )

    def test_after_is_the_next_chunk_of_the_same_notice(self):
        chunks = self.bm25.chunks
        for a, b in zip(chunks, [*chunks[1:], None], strict=False):
            self.assertIs(self.searcher.after(a), b if b and b["doc_id"] == a["doc_id"] else None)
        self.assertTrue(
            all(
                a["text_raw"][-100:] == self.searcher.after(a)["text_raw"][:100] for a in chunks[:5]
            )
        )  # 겹친 100자로 이어진다

    def test_hybrid_without_shared_words_is_vector_order(self):
        self.assertEqual(self.searcher.search("xyzzy", method="bm25"), [])
        self.assertEqual(
            ids(self.searcher.search("xyzzy")), ids(self.searcher.search("xyzzy", method="vector"))
        )

    def test_unknown_method_is_an_error(self):
        with self.assertRaisesRegex(ValueError, "모르는 방법"):
            self.searcher.search("당첨자 발표일", method="BM25")


if __name__ == "__main__":
    unittest.main()
