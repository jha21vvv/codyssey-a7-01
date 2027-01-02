"""표와 칸을 뽑는 규칙의 시험"""

import sys
import unittest
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "experiments/table_source/code"))
from pick import choose_cell, draw, fill  # noqa: E402


def table(doc, number, kind, group):
    return {"id": f"{doc}-{number:02d}", "doc_id": doc, "kind": kind, "group": group, "pages": [1]}


def pool(crossing=30, nested=40, plain=60, docs=19):
    """묶음마다 공고 두 곳에 같은 표가 있다"""
    out = []
    for kind, size in (("crossing", crossing), ("nested", nested), ("plain", plain)):
        for g in range(size):
            for copy in range(2):
                out.append(table(f"{(g + copy * 7) % docs:02d}", len(out), kind, f"{kind}{g}"))
    return out


class DrawTest(unittest.TestCase):
    def test_quota_groups_and_limit(self):
        picked = draw(pool())
        self.assertEqual(
            Counter(t["kind"] for t in picked), {"crossing": 20, "nested": 20, "plain": 10}
        )
        self.assertEqual(len({t["group"] for t in picked}), 50)
        self.assertLessEqual(max(Counter(t["doc_id"] for t in picked).values()), 5)

    def test_nested_fills_what_crossing_lacks(self):
        self.assertEqual(
            Counter(t["kind"] for t in draw(pool(crossing=12))),
            {"crossing": 12, "nested": 28, "plain": 10},
        )

    def test_group_is_used_once_across_kinds(self):
        tables = [
            table("01", 1, "crossing", "g"),
            table("02", 2, "nested", "g"),
            table("03", 3, "plain", "g"),
        ]
        self.assertEqual([t["id"] for t in draw(tables)], ["01-01"])

    def test_fill_takes_only_spare_tables_up_to_forty(self):
        tables = pool(crossing=12, nested=30)
        skips = {
            t["id"]: {"scope": "table", "spare": True}
            for t in tables
            if t["group"] in ("nested1", "nested2", "nested3", "nested4")
        }
        skips.update({t["id"]: {"scope": "table"} for t in tables if t["group"] == "nested5"})
        picked = draw(tables, skips)
        self.assertEqual(sum(t["kind"] != "plain" for t in picked), 37)
        added = fill(tables, skips, picked)
        self.assertEqual(len({t["group"] for t in added}), 3)
        self.assertTrue({t["group"] for t in added} <= {"nested1", "nested2", "nested3", "nested4"})
        self.assertLessEqual(max(Counter(t["doc_id"] for t in picked + added).values()), 5)
        self.assertEqual(fill(tables, {}, draw(pool())), [])

    def test_same_every_time_and_not_by_file_order(self):
        ids = [t["id"] for t in draw(pool())]
        self.assertEqual(ids, [t["id"] for t in draw(pool()[::-1])])

    def test_skips(self):
        tables = pool()
        first = draw(tables)[0]
        again = draw(tables, {first["id"]: {"scope": "table"}})
        self.assertIn(first["group"], {t["group"] for t in again})  # 같은 묶음의 다른 표를 쓴다
        self.assertNotIn(first["id"], {t["id"] for t in again})
        again = draw(tables, {first["id"]: {"scope": "group"}})
        self.assertNotIn(first["group"], {t["group"] for t in again})
        self.assertEqual(len(again), 50)


class CellTest(unittest.TestCase):
    def test_cell_is_inside_the_table(self):
        for n in range(200):
            counts = [1, 3, 2, 5]
            row, cell = choose_cell(f"t{n}", counts)
            self.assertTrue(1 <= row <= 4 and 1 <= cell <= counts[row - 1])

    def test_rows_without_answers_are_not_counted(self):
        for counts in ([], [2, 0, 1]):
            with self.assertRaises(ValueError):
                choose_cell("t", counts)


if __name__ == "__main__":
    unittest.main()
