"""가와 나를 고치고 재는 코드의 시험. PDF와 HWP 없이 돈다."""

import sys
import unittest
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "experiments/table_source/code")]
from fix_sample import pick_cells, pick_tables  # noqa: E402
from fix_score import holds, same, score  # noqa: E402


def block(rows, pages=None, first=1, last=1):
    return {
        "kind": "table",
        "page_start": first,
        "page_end": last,
        "table": {"rows": rows, "row_pages": pages or [first] * len(rows)},
    }


class SampleTest(unittest.TestCase):
    def tables(self):
        out = []
        for kind, size in (("crossing", 20), ("nested", 30), ("plain", 40)):
            for g in range(size):
                for copy in range(2):
                    doc = f"{(g + copy * 7) % 19:02d}"
                    out.append(
                        {
                            "id": f"{doc}-{len(out)}",
                            "doc_id": doc,
                            "kind": kind,
                            "group": f"{kind}{g}",
                            "pages": [1],
                        }
                    )
        return out

    def test_two_sets_with_distinct_groups(self):
        tables = self.tables()
        found = pick_tables(tables, {})
        self.assertEqual(
            Counter((t["set"], t["kind"]) for t in found),
            {
                (s, k): n
                for s in ("fix", "check")
                for k, n in (("crossing", 8), ("nested", 10), ("plain", 6))
            },
        )
        group = {t["id"]: t["group"] for t in tables}
        self.assertEqual(len({group[t["id"]] for t in found}), 48)
        self.assertLessEqual(max(Counter(t["id"][:2] for t in found).values()), 5)

    def test_skipped_group_is_replaced(self):
        tables = self.tables()
        group = {t["id"]: t["group"] for t in tables}
        first = pick_tables(tables, {})[0]["id"]
        found = pick_tables(tables, {first: "form"})
        self.assertEqual(len(found), 48)
        self.assertNotIn(group[first], [group[t["id"]] for t in found])

    def test_cells_stay_inside_the_counts(self):
        self.assertEqual(pick_cells("a", [1, 0, 1]), [(1, 1), (3, 1)])
        self.assertEqual(len(pick_cells("a", [2, 5])), 3)


class ScoreTest(unittest.TestCase):
    item = {
        "table": "00-01",
        "page": 2,
        "value": "1,000원",
        "names": ["대학생", "70%"],
        "cols": ["임대조건", "보증금"],
    }
    head = [["구분", "", "임대조건", "임대조건"], ["계층", "소득", "보증금", "월임대료"]]

    def test_clean_row_on_the_right_page(self):
        rows = self.head + [["대학생", "70%", "1,000 원", "10"]]
        self.assertEqual(score([block(rows, [1, 1, 2], 1, 2)], self.item), (3, True))
        self.assertEqual(score([block(rows, [1, 1, 1], 1, 2)], self.item), (3, False))

    def test_mixed_or_missing_name(self):
        self.assertEqual(
            score(
                [
                    block(
                        self.head + [["대학생", "소득은 아래와 같음 70%", "1,000원", "10"]],
                        first=2,
                        last=2,
                    )
                ],
                self.item,
            )[0],
            2,
        )
        self.assertEqual(
            score([block(self.head + [["", "70%", "1,000원", "10"]], first=2, last=2)], self.item)[
                0
            ],
            1,
        )

    def test_wrong_column_or_mixed_value(self):
        self.assertEqual(
            score(
                [block(self.head + [["대학생", "70%", "10", "1,000원"]], first=2, last=2)],
                self.item,
            )[0],
            1,
        )
        self.assertEqual(
            score(
                [block(self.head + [["대학생", "70%", "1,000원 2,000원", "10"]], first=2, last=2)],
                self.item,
            )[0],
            0,
        )

    def test_long_text_and_symbols(self):
        self.assertTrue(same(["신청일 현재", "합니다"], "신청일 현재 무주택인 사람이어야 합니다."))
        self.assertTrue(same("★★", "★ ★"))
        self.assertFalse(same("★★", "★★★"))
        self.assertFalse(holds("1인", "11인"))
        self.assertTrue(holds(["건강보험", "발급)"], "• 건강보험자격득실확인서(전체내역으로 발급)"))
        self.assertTrue(same("O", "○") and same("① 거주지", "거주지"))


if __name__ == "__main__":
    unittest.main()
