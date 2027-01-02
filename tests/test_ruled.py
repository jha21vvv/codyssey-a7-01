"""LH 공고의 표를 선으로 고쳐 읽는 방법의 시험 (HWP 비교에서 만들고 50개 추출에서 옮김). 시험용 PDF는 그 자리에서 그린다."""

import sys
import unittest
from pathlib import Path
from unittest.mock import patch

import pymupdf

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from preprocessing import extract  # noqa: E402
from preprocessing.extract import build_blocks, split_stacked  # noqa: E402
from preprocessing.joining import Table, try_join  # noqa: E402
from preprocessing.ruled import add_pieces, choose_tables, nest, ruled_tables  # noqa: E402


def draw(lines, words):
    page = pymupdf.open().new_page()
    for x0, y0, x1, y1 in lines:
        page.draw_line((x0, y0), (x1, y1), width=0.4)
    for x, y, text in words:
        page.insert_text((x, y), text, fontsize=9)
    return page


def frame(xs, ys):
    return [(x, ys[0], x, ys[-1]) for x in xs] + [(xs[0], y, xs[-1], y) for y in ys]


def rows_of(table):
    return [[table["text"].get("%d,%d" % tuple(o), "") for o in row] for row in table["own"]]


def raw(rows, xs=(50, 150, 400, 500), top=100, merged=()):
    """읽은 표 모양의 dict. merged는 {(행, 열): 합친 칸의 첫 자리}"""
    own = [
        [list(dict(merged).get((i, j), (i, j))) for j in range(len(r))] for i, r in enumerate(rows)
    ]
    return {
        "bbox": [xs[0], top, xs[-1], top + 20 * len(rows)],
        "cols": list(xs),
        "rows": [[top + 20 * i, top + 20 * i + 20] for i in range(len(rows))],
        "own": own,
        "text": {f"{i},{j}": s for i, r in enumerate(rows) for j, s in enumerate(r) if s},
    }


class RuledTest(unittest.TestCase):
    words = [
        (60, 115, "name"),
        (160, 115, "value"),
        (60, 145, "first"),
        (160, 135, "one"),
        (160, 155, "two"),
    ]

    def test_line_splits_only_the_cells_it_covers(self):
        page = draw(frame([50, 150, 400], [100, 120, 160]) + [(150, 140, 400, 140)], self.words)
        self.assertEqual(
            rows_of(ruled_tables(page)[0]), [["name", "value"], ["first", "one"], ["first", "two"]]
        )

    def test_dotted_line_splits_and_underline_does_not(self):
        dots = [(x, 140, x + 0.4, 140) for x in range(150, 400)]
        self.assertEqual(
            len(
                rows_of(
                    ruled_tables(draw(frame([50, 150, 400], [100, 120, 160]) + dots, self.words))[0]
                )
            ),
            3,
        )
        page = draw(frame([50, 150, 400], [100, 120, 160]) + [(170, 140, 400, 140)], self.words)
        self.assertEqual(rows_of(ruled_tables(page)[0]), [["name", "value"], ["first", "one\ntwo"]])

    def test_inner_table_is_separate_and_named(self):
        page = draw(
            frame([50, 150, 400], [100, 120, 200]) + frame([170, 250, 390], [150, 170, 190]),
            [
                (60, 115, "name"),
                (160, 115, "value"),
                (60, 160, "rent"),
                (160, 135, "outer text"),
                (180, 165, "a"),
                (260, 165, "b"),
                (180, 185, "c"),
                (260, 185, "d"),
            ],
        )
        lines = [
            {"bbox": list(l["bbox"]), "text": l["spans"][0]["text"], "size": 9}
            for b in page.get_text("dict")["blocks"]
            for l in b["lines"]
        ]
        outer, inner = nest(choose_tables([], ruled_tables(page), lines)[0], lines)
        self.assertEqual(rows_of(outer)[1], ["rent", "outer text"])
        self.assertEqual(rows_of(inner), [["a", "b"], ["c", "d"]])
        self.assertEqual(outer["text"]["%d,%d" % tuple(inner["label"])], "rent")


class JoinTest(unittest.TestCase):
    def join(self, upper, lower, **merged):
        a = Table(1, 0, raw(upper))
        self.assertTrue(
            try_join(a, Table(2, 0, raw(lower, merged=merged.get("merged", ()))), by_item=True)
        )
        return a.grid()

    def test_new_item_keeps_its_own_name(self):
        grid = self.join(
            [["서류", "내용", "발급처"], ["동의서", "• 체크 필요", "본인"]],
            [["서류", "내용", "발급처"], ["확인서", "• 서명 필요", ""], ["증명서", "• 원본", ""]],
            merged={(2, 2): (1, 2)},
        )
        self.assertEqual(
            grid[1:],
            [
                ["동의서", "• 체크 필요", "본인"],
                ["확인서", "• 서명 필요", "본인"],
                ["증명서", "• 원본", "본인"],
            ],
        )

    def test_blank_cell_of_a_new_row_stays_blank(self):
        grid = self.join(
            [["서류", "내용", "발급처"], ["학생", "• 졸업증명서", "학교"]],
            [["해당자", "• 단절된 경우", ""], ["해당자", "• 초본", "센터"]],
        )
        self.assertEqual(grid[2], ["해당자", "• 단절된 경우", ""])

    def test_split_name_is_joined(self):
        grid = self.join(
            [
                ["구분", "항목", "출처"],
                ["근로 소득", "상시", "가"],
                ["사업 소득", "농업", "나"],
                ["재산", "임대", "다"],
            ],
            [["소득", "이자", "라"], ["기타 소득", "연금", "마"]],
        )
        self.assertEqual([r[0] for r in grid[3:]], ["재산\n소득", "재산\n소득", "기타 소득"])


class PieceTest(unittest.TestCase):
    def pages(self, last_line):
        def line(text, y):
            return {"bbox": [60, y, 300, y + 10], "text": text, "size": 9}

        return {
            1: {"height": 800, "lines": last_line and [line(last_line, 700)] or []},
            2: {"height": 800, "lines": [line("다음 글", 500)]},
        }

    def test_single_row_joins_only_a_table_that_reaches_the_page_end(self):
        upper, piece = (
            raw([["항목", "유의사항", ""], ["기타", "앞", ""]], top=600),
            raw([["", "뒤", ""]], top=60),
        )
        tables = {1: [upper], 2: []}
        add_pieces(tables, {2: [piece]}, self.pages(""))
        self.assertEqual(tables[2], [piece])
        tables = {1: [upper], 2: []}
        add_pieces(tables, {2: [piece]}, self.pages("표 아래에 놓인 글"))
        self.assertEqual(tables[2], [])


class StackedTest(unittest.TestCase):
    def test_names_and_signed_values_are_not_split(self):
        row = [
            "36A\n36B",
            "주거급여\n수급자",
            "29.66\n29.98",
            "26.84\n27.13",
            "9.90\n10.01",
            "(+)29,000\n(-)49,000",
            "88,400\n11,000",
        ]
        grid, pages = split_stacked([["머리"] * 7, row], [1, 3], 1, keep_names=True)
        self.assertEqual(
            grid[1:],
            [
                ["36A", "주거급여\n수급자", "29.66", "26.84", "9.90", *row[5:]],
                ["36B", "주거급여\n수급자", "29.98", "27.13", "10.01", *row[5:]],
            ],
        )
        self.assertEqual(pages, [1, 3, 3])


class AgencyTest(unittest.TestCase):
    """LH 공고로만 맞춘 규칙이 다른 기관의 공고에 새어 들지 않는지"""

    def pages(self):
        """앞쪽 끝의 `15호`와 다음 쪽 첫 줄의 `9호`는 다른 주택의 값이다(25번 7~8쪽의 모양)"""
        upper = raw(
            [
                ["주택", "호수", "비고"],
                ["가", "19호", "없음"],
                ["나", "29호", "없음"],
                ["다", "15호", "없음"],
            ],
            top=700,
        )
        lower = raw([["라", "9호", "없음"], ["마", "39호", "없음"]], top=60)
        return {
            n: {"width": 595, "height": 842, "lines": [], "tables": [t]}
            for n, t in ((1, upper), (2, lower))
        }

    def values(self, ruled):
        with patch.object(
            extract, "whole_page_drops", lambda *a: ({}, [])
        ):  # 글줄이 없는 시험용 쪽을 빈 쪽으로 보지 않게
            blocks = build_blocks("99", self.pages(), ruled)
        return [row[1] for b in blocks for row in b["table"]["rows"][1:]]

    def test_other_agencies_keep_the_old_way(self):
        self.assertEqual(self.values(None), ["19호", "29호", "15호", "9호", "39호"])

    def test_known_limit_of_the_lh_way(self):
        """고치지 않고 둔 한계다. 이것이 바뀌면 D-017을 다시 본다."""
        self.assertIn("15호\n9호", self.values({1: [], 2: []}))

    def test_table_found_only_by_lines_is_used(self):
        pages = self.pages()
        table, pages[1]["tables"] = pages[1]["tables"][0], []
        with patch.object(extract, "whole_page_drops", lambda *a: ({}, [])):
            blocks = build_blocks("99", {1: pages[1]}, {1: [table]})
        self.assertEqual([len(b["table"]["rows"]) for b in blocks], [4])

    def test_only_lh_reads_ruled_lines(self):
        seen = []
        with (
            patch.object(extract, "read_pages", lambda *a: {}),
            patch.object(extract, "read_ruled", lambda path: {"선": []}),
            patch.object(extract, "build_blocks", lambda doc_id, pages, ruled: seen.append(ruled)),
        ):
            for agency in ("LH", "SH", "GH"):
                extract.extract_notice("99", "없는.pdf", agency)
        self.assertEqual(seen, [{"선": []}, None, None])


if __name__ == "__main__":
    unittest.main()
