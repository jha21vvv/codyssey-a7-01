"""LH의 표를 HWP로 읽는 방법과 두 블록을 맞춰 보는 도구의 시험. PDF로 읽는 방법의 시험은 test_ruled.py에 있다."""

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "experiments/table_source/code")]
import side_check  # noqa: E402
from hwp_cells import drop_thin_rows  # noqa: E402
from hwp_side import by_page, hwp_items, join_tables, make_table  # noqa: E402
from page_parts import block_lines, fixed_chunks  # noqa: E402

from preprocessing import chunking  # noqa: E402


def spread(*parts):
    """(글, 쪽) → 글자마다 [글자, 쪽, 네모]"""
    return [
        [c, page if c.isalnum() else None, (60, 100, 70, 110) if c.isalnum() else None]
        for text, page in parts
        for c in text
    ]


class HwpTableTest(unittest.TestCase):
    long = ("가나다라마바사아자차" * 12 + ".\n", 3), ("- " + "카타파하거너더러머버" * 12 + ".", 4)

    def make(self, rows, cells):
        table = make_table(0, rows, cells, 0, {o: [0] * len(c) for o, c in cells.items()})
        return [p for p, _ in table.rows], table.grid()

    def test_long_cell_is_split_where_the_page_ends(self):
        found = by_page(spread(*self.long))
        self.assertEqual(
            {p: "".join(c[0] for c in part).strip() for p, part in found.items()},
            {3: self.long[0][0].strip(), 4: self.long[1][0]},
        )
        self.assertEqual(by_page(spread(("짧은 칸", 3), ("의 글", 4))), {})

    def test_name_repeated_for_each_page_is_one_row(self):
        one, two, value = (0, 0), (0, 1), (0, 2)
        pages, grid = self.make(
            [[one, value], [two, value]],
            {one: spread(("총 자산", 3)), two: spread(("총자산", 4)), value: spread(*self.long)},
        )
        self.assertEqual((pages, [row[0] for row in grid]), ([3], ["총 자산"]))

    def block(self, long):
        """머리글, 여러 쪽에 걸친 줄, 한 쪽짜리 줄이 있는 표의 블록"""
        cells = {(0, n): spread((s, 3)) for n, s in enumerate(["구분", "내용", "발급처", "이름"])}
        cells |= {
            (0, 4): spread(*long),
            (0, 5): spread(("본|인", 3)),
            (0, 6): spread(("다음", 4)),
            (0, 7): spread(("짧은 글", 4)),
            (0, 8): spread(("은행", 4)),
        }
        rows = [[(0, 0), (0, 1), (0, 2)], [(0, 3), (0, 4), (0, 5)], [(0, 6), (0, 7), (0, 8)]]
        item = hwp_items(
            make_table(0, rows, cells, 0, {o: [0] * len(c) for o, c in cells.items()})
        )[0]
        return {
            **item,
            "block_id": "t",
            "doc_id": "99",
            "page_start": item["page"],
            "keep": True,
            "section_path": [],
        }

    def test_long_row_is_whole_and_knows_where_each_page_starts(self):
        block = self.block((("가|나 다라" * 20 + ".\n", 3), self.long[1]))
        self.assertEqual((len(block["table"]["rows"]), block["page_end"]), (3, 4))
        self.assertEqual([block["table"]["row_pages"][n] for n in (0, 2)], [3, 4])
        lines = block_lines(block)
        self.assertEqual("".join(line for line, _ in lines), block["text"])
        parts = lines[2:-1]
        self.assertEqual([p for _, p in parts], [3, 4, 3])  # 이름과 앞 글, 다음 쪽의 글, 오른쪽 칸
        self.assertTrue(
            parts[0][0].startswith("| 이름 | 가\\|나") and parts[0][0].rstrip().endswith("다라.")
        )
        self.assertTrue(parts[1][0].startswith("- 카타파"))
        self.assertEqual(parts[2][0].strip(), "본\\|인 |")

    def test_chunk_names_only_the_pages_it_covers(self):
        block = self.block(
            [
                ("가나다라마바사아자차" * 60 + ".\n", 3),
                ("카타파하거너더러머버" * 60 + ".\n", 4),
                ("고노도로모보소오조초" * 60, 5),
            ]
        )
        found = fixed_chunks([block])
        self.assertEqual(block["table"]["row_pages"][1][0], [0, 3])
        for chunk in found:
            want = {
                page
                for page, letter in ((3, "가나"), (4, "카타"), (5, "고노"))
                if letter in chunk["text_raw"]
            }
            self.assertLessEqual(want, set(chunk["pages"]))
            self.assertLessEqual(
                len(chunk["pages"]), 2 if "본\\|인" not in chunk["text_raw"] else 3
            )
        with self.assertRaises(TypeError):  # 감싸지 않은 청킹은 조용히 틀리지 않고 멈춘다
            chunking.fixed_chunks([block])

    def join(self, start, pieces=()):
        def head(n):
            return [(n, 0), (n, 1)]

        rows = {0: [head(0), [(0, 2), (0, 3)]], 1: [head(1), [(1, 2), (1, 3)], [(1, 2), (1, 4)]]}
        cells = {
            (0, 0): spread(("대상", 3)),
            (0, 1): spread(("서류", 3)),
            (0, 2): spread(("청년", 3)),
            (0, 3): spread(("등본", 3)),
            (1, 0): spread(("대상", start)),
            (1, 1): spread(("서류", start)),
            (1, 2): [],
            (1, 3): spread(("초본", start)),
            (1, 4): spread(("통장", start)),
        }
        data = {
            "tables": [{"parent": None}, {"parent": None}],
            "pieces": [["대상", 0, 0], *([p, None, None] for p in pieces), ["대상", 1, 0]],
        }
        return join_tables(rows, data, cells), rows[0]

    def test_table_made_again_on_the_next_page_is_joined(self):
        joined, rows = self.join(4)
        self.assertEqual(joined, {1: 0})
        self.assertEqual(
            rows[2:], [[(0, 2), (1, 3)], [(0, 2), (1, 4)]]
        )  # 머리글은 빠지고 빈 이름은 앞 표의 것

    def test_separate_tables_are_not_joined(self):
        self.assertEqual(self.join(3)[0], {})  # 같은 쪽
        self.assertEqual(self.join(4, ["다른 표의 제목"])[0], {})  # 사이에 글이 있음

    def test_row_without_height_is_dropped(self):
        def cell(row, col, span, height, text):
            return SimpleNamespace(row=row, col=col, row_span=span, height=height, items=text)

        table = SimpleNamespace(
            cells=[
                cell(0, 0, 2, 1183, "경량"),
                cell(0, 1, 1, 1182, "넷"),
                cell(1, 1, 2, 1182, "둘"),
                cell(2, 0, 1, 1182, "중량"),
            ]
        )
        drop_thin_rows(table, str)
        self.assertEqual(
            [(c.row, c.row_span, c.items) for c in table.cells],
            [(0, 1, "경량"), (0, 1, "넷"), (1, 1, "둘"), (1, 1, "중량")],
        )
        table = SimpleNamespace(
            cells=[cell(0, 0, 1, 1182, "값"), cell(1, 0, 1, 0, "높이가 안 적힌 줄")]
        )
        drop_thin_rows(table, str)
        self.assertEqual(len(table.cells), 2)


class SideCheckTest(unittest.TestCase):
    def test_changed_text_and_missing_page_are_found(self):
        def text(s):
            return {"block_id": s, "kind": "text", "text": s, "page_start": 1, "page_end": 1}

        def table(page):
            return {
                "block_id": "t",
                "kind": "table",
                "keep": True,
                "page_start": 1,
                "page_end": 1,
                "table": {"n_head": 1, "rows": [["이름"], ["가나다라"]], "row_pages": [1, page]},
            }

        self.assertEqual(
            side_check.compare([text("글"), table(1)], [text("글"), table(1)]), (True, [], 0)
        )
        self.assertEqual(
            side_check.compare([text("글"), table(1)], [text("다른 글"), table(None)]),
            (False, ["t"], 0),
        )
        self.assertEqual(side_check.compare([text("글"), table(1)], [table(1), text("글")])[2], 1)
        self.assertEqual(side_check.off_page([table(1)], ["이름", "가나다라"]), (2, 2))

    def test_long_row_is_wrong_when_its_text_is_on_the_other_page(self):
        block = {
            "kind": "table",
            "keep": True,
            "text": "| 이름 |\n|---|\n| 가나다라 마바사아 |",
            "table": {
                "n_head": 1,
                "rows": [["이름"], ["가나다라 마바사아"]],
                "row_pages": [1, [[0, 1], [7, 2]]],
            },
        }
        self.assertEqual(side_check.off_page([block], ["이름가나다라", "마바사아"]), (0, 4))
        self.assertEqual(side_check.off_page([block], ["이름마바사아", "가나다라"]), (4, 4))


if __name__ == "__main__":
    unittest.main()
