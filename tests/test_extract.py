"""추출 규칙의 작은 시험. PDF 없이 돈다: python -m unittest discover -s tests"""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from preprocessing.extract import build_blocks, head_rows, split_stacked  # noqa: E402
from preprocessing.joining import Table, join_pages  # noqa: E402
from preprocessing.sections import LineJoiner, mark_headings, to_paragraphs  # noqa: E402
from preprocessing.tables import _covers, diagram_tables, lift_inner, split_boxes  # noqa: E402


def line(text, x, y, width=None, size=10, bold=False):
    return {
        "text": text,
        "bbox": [x, y, x + (width or len(text) * size * 0.8), y + size],
        "size": size,
        "bold": bold,
    }


def table(cols, rows, cells, own=None):
    """cells는 행마다 글의 목록. own이 없으면 병합된 칸이 없는 표."""
    own = own or [[[i, j] for j in range(len(cols) - 1)] for i in range(len(rows))]
    return {
        "bbox": [cols[0], rows[0][0], cols[-1], rows[-1][1]],
        "cols": cols,
        "rows": rows,
        "own": own,
        "text": {f"{i},{j}": s for i, row in enumerate(cells) for j, s in enumerate(row) if s},
    }


def page(tables, lines=()):
    return {"width": 595, "height": 842, "tables": tables, "lines": list(lines)}


class JoinTest(unittest.TestCase):
    def setUp(self):
        self.top = table(
            [50, 150, 300, 550],
            [[600, 650], [650, 780]],
            [["구분", "단지", "금액"], ["강남구", "가단지", "100"]],
        )
        self.bottom = table(
            [50, 150, 300, 550],
            [[60, 100], [100, 140]],
            [["", "나단지", "200"], ["서초구", "다단지", "300"]],
        )

    def test_continued_table_fills_empty_name(self):
        tables, joined = join_pages({1: page([self.top]), 2: page([self.bottom])})
        self.assertEqual(joined, [1])
        self.assertEqual(
            [row[0] for row in tables[0].grid()], ["구분", "강남구", "강남구", "서초구"]
        )

    def test_text_between_stops_join(self):
        between = line("다음 표는 재공급 주택입니다.", 50, 40)
        self.assertEqual(
            join_pages({1: page([self.top]), 2: page([self.bottom], [between])})[1], []
        )

    def test_different_columns_stop_join(self):
        other = table(
            [50, 220, 400, 550], [[60, 100], [100, 140]], [["가", "나", "다"], ["라", "마", "바"]]
        )
        self.assertEqual(join_pages({1: page([self.top]), 2: page([other])})[1], [])


class BoxTest(unittest.TestCase):
    def test_box_text_is_not_a_table_row(self):
        note = "신청자는 아래 표의 소득기준을 모두 충족하여야 하며 기준을 넘으면 신청할 수 없으므로 반드시 확인하시기 바랍니다."
        raw = table(
            [40, 200, 550],
            [[100, 130], [130, 150], [150, 170]],
            [[note, ""], ["1인", "100"], ["2인", "200"]],
            [[[0, 0], [0, 0]], [[1, 0], [1, 1]], [[2, 0], [2, 1]]],
        )
        result = split_boxes([raw], [])
        self.assertEqual(
            [Table(1, 0, t).grid() for t in result], [[["1인", "100"], ["2인", "200"]]]
        )

    def test_inner_table_is_lifted_out(self):
        wrap = [1, 1]
        raw = table(
            [40, 100, 200, 300, 400, 550],
            [[100, 120], [120, 140], [140, 160], [160, 200]],
            [
                ["항목", "내용"],
                ["거주기간", "기간은 아래와 같습니다"],
                ["", "", "청년", "10년"],
                [],
            ],
            [
                [[0, 0]] + [[0, 1]] * 4,
                [[1, 0]] + [wrap] * 4,
                [[1, 0], wrap, [2, 2], [2, 3], wrap],
                [[1, 0], wrap, [3, 2], [3, 3], wrap],
            ],
        )
        raw["text"].update({"3,2": "고령자", "3,3": "20년"})
        lines = [
            line("기간은 아래와 같습니다", 110, 125),
            line("청년", 210, 145),
            line("10년", 310, 145),
            line("고령자", 210, 175),
            line("20년", 310, 175),
        ]
        inner, outer = lift_inner([raw], lines)
        self.assertEqual(Table(1, 0, inner).grid(), [["청년", "10년"], ["고령자", "20년"]])
        self.assertEqual(
            [row[:2] for row in Table(1, 0, outer).grid()],
            [["항목", "내용"], ["거주기간", "기간은 아래와 같습니다"]],
        )

    def test_schedule_diagram_becomes_table(self):
        steps = [("모집공고", "12.21."), ("접수", "1.4."), ("발표", "2.15."), ("계약", "6.30.")]
        lines = [
            line(text, 60 + 120 * j, y)
            for j, step in enumerate(steps)
            for text, y in zip(step, (180, 215), strict=False)
        ]
        self.assertEqual(
            Table(1, 0, diagram_tables(lines)[0]).grid(),
            [["모집공고", "접수", "발표", "계약"], ["12.21.", "1.4.", "2.15.", "6.30."]],
        )

    def test_line_inside_text_box_is_not_covered(self):
        whole = [[[0, 0]] * 3] * 2
        box = table([40, 60, 500, 550], [[100, 200], [200, 300]], [["글상자의 글"]], whole)
        self.assertFalse(_covers(box, 130, 110, 290))
        split = table([40, 130, 550], [[100, 200], [200, 300]], [["이름", "내용"], ["가", "나"]])
        self.assertTrue(_covers(split, 130, 110, 290))

    def test_long_spanning_note_is_not_a_header(self):
        note = "배우자가 국내에 거주하지 않는 재외국민이거나 외국인 등록을 하지 않은 외국인인 경우 그와 혼인관계에 있는 사람은 임대주택을 신청할 수 없습니다."
        own = [[[0, 0], [0, 1]], [[1, 0], [0, 1]], [[2, 0], [0, 1]]]
        rows = [[100, 120], [120, 140], [140, 160]]
        self.assertEqual(
            head_rows(
                Table(
                    1,
                    0,
                    table([40, 130, 550], rows, [["배우자", note], ["직계존비속"], ["태아"]], own),
                )
            ),
            1,
        )
        self.assertEqual(
            head_rows(
                Table(
                    1, 0, table([40, 130, 550], rows, [["구분", "금액"], ["단지"], ["가단지"]], own)
                )
            ),
            2,
        )

    def test_stacked_values_become_rows(self):
        grid = [
            ["형", "전용", "공용", "계", "구조"],
            ["16A\n16B", "16.19\n16.42", "14.6\n14.8", "46.6\n47.3", "철근\n콘크리트"],
        ]
        rows, pages = split_stacked(grid, [2, 2], 1)
        self.assertEqual(
            rows[1:],
            [
                ["16A", "16.19", "14.6", "46.6", "철근\n콘크리트"],
                ["16B", "16.42", "14.8", "47.3", "철근\n콘크리트"],
            ],
        )
        self.assertEqual(pages, [2, 2, 2])


class TextTest(unittest.TestCase):
    def test_wrapped_line_keeps_word(self):
        lines = [
            line("• 신청자는 반드시 기간 안에 서류를 제출하여야 합니", 50, 100, 500),
            line("다. 늦으면 탈락합니다.", 60, 114),
        ]
        self.assertEqual(
            [p["text"] for p in to_paragraphs(lines, 1, LineJoiner(lines, 500))],
            ["• 신청자는 반드시 기간 안에 서류를 제출하여야 합니다. 늦으면 탈락합니다."],
        )

    def test_heading_path(self):
        items = []
        for number in range(1, 5):  # 큰 제목의 크기는 네 쪽 이상에서 쓰인 것으로 정한다
            lines = [
                line("본문입니다 " * 8, 50, 60),
                line(f"{number}. 신청자격", 50, 110, size=16, bold=True),
                line("■ 소득기준", 50, 135, size=12, bold=True),
                line("소득은 100% 이하여야 합니다.", 50, 160),
            ]
            items += [
                {**p, "kind": "text"} for p in to_paragraphs(lines, number, LineJoiner(lines, 500))
            ]
        mark_headings(items, [])
        self.assertEqual(items[-1]["section_path"], ["4. 신청자격", "■ 소득기준"])
        self.assertEqual(items[4]["section_path"], ["1. 신청자격", "■ 소득기준"])


class BlockTest(unittest.TestCase):
    def test_dropped_text_stays_with_reason(self):
        pages = {
            n: page(
                [],
                [
                    line("2026년 행복주택 입주자모집", 50, 30),
                    line(f"본문 {n}쪽의 내용입니다. " * 3, 50, 200),
                ],
            )
            for n in range(1, 5)
        }
        blocks = build_blocks("99", pages)
        self.assertEqual(
            {b["drop_reason"] for b in blocks if "입주자모집" in b["text"]}, {"머리글·쪽 번호"}
        )
        self.assertEqual(sum(b["keep"] for b in blocks), 4)
        self.assertEqual(len({b["block_id"] for b in blocks}), len(blocks))


if __name__ == "__main__":
    unittest.main()
