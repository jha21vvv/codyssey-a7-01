"""표 → 공급·일정·자격 기준의 행. 표는 공고에 나온 모양을 줄인 것이고, 단지 이름과 숫자는 지어냈다."""

import tempfile
import unittest
import zipfile
from pathlib import Path
from xml.sax.saxutils import escape

from preprocessing import normalize
from preprocessing.columns import district_cell, fields, find_district, krw, number, paths, unit_of
from preprocessing.criteria import children_of, criteria_rows, dual_of
from preprocessing.housing_list import PLANNED, list_rows
from preprocessing.housing_pdf import read_pdf
from preprocessing.notice_supply import UNREAD, supply_rows
from preprocessing.schedule import moments, schedule_rows
from preprocessing.supply import BASE, DOWN, IN_ATTACHMENT, MEAN, UP, count_units


def table(rows, n_head=1, number=1, page=1, path=("공급대상",), keep=True, text=""):
    return {
        "block_id": f"99-p{page:03d}-{number:02d}",
        "doc_id": "99",
        "kind": "table",
        "page_start": page,
        "page_end": page,
        "heading": path[-1] if path else "",
        "section_path": list(path),
        "keep": keep,
        "text": text or "\n".join(" | ".join(r) for r in rows),
        "table": {"n_head": n_head, "rows": rows, "row_pages": [page] * len(rows)},
    }


def words(text, number=1, page=1, path=("공급대상",)):
    return {
        "block_id": f"99-p{page:03d}-{number:02d}",
        "doc_id": "99",
        "kind": "text",
        "page_start": page,
        "page_end": page,
        "heading": path[-1],
        "section_path": list(path),
        "keep": True,
        "text": text,
    }


def supplied(*blocks, title="시험 공고"):
    return supply_rows(list(blocks), "99", title)


class UnitTest(unittest.TestCase):
    def test_money_is_multiplied_by_the_unit_in_the_heading(self):
        self.assertEqual(
            [krw("12,345", u) for u in ("원", "천원", "만원")], [12_345, 12_345_000, 123_450_000]
        )

    def test_money_without_a_known_unit_is_not_guessed(self):
        self.assertIsNone(krw("12,345", None))

    def test_dash_is_not_zero_won(self):
        self.assertIsNone(krw("-", "원"))
        self.assertEqual(number("-"), 0)

    def test_ranges_are_not_numbers(self):
        self.assertIsNone(number("5004 ~ 5166"))

    def test_unit_comes_from_the_lowest_heading_then_the_caption(self):
        self.assertEqual(unit_of("임대조건(원)>임대보증금(천원)"), "천원")
        self.assertEqual(unit_of("임대보증금", "(단위 : 원)"), "원")
        self.assertIsNone(unit_of("임대보증금", "2026년 공고"))

    def test_two_units_in_one_table(self):
        rows, *_ = supplied(
            table(
                [
                    ["자치구", "대상단지", "주택형", "모집호수", "임대보증금(만원)", "임대료(원)"],
                    ["강북구", "가나빌", "37A", "2", "5,004", "515,600"],
                ]
            )
        )
        self.assertEqual(
            (
                rows[0]["deposit_krw"],
                rows[0]["monthly_rent_krw"],
                rows[0]["deposit_raw"],
                rows[0]["rent_raw"],
            ),
            (50_040_000, 515_600, "5,004(만원)", "515,600(원)"),
        )


class ColumnTest(unittest.TestCase):
    def test_different_names_of_the_deposit(self):
        self.assertEqual(
            fields(
                [
                    "임대조건>임대보증금(천원)>계",
                    "전세금액(천원)",
                    "평균보증금및임대료>임대보증금(천원)",
                ]
            ),
            ["deposit"] * 3,
        )

    def test_down_payment_and_balance_are_not_the_deposit(self):
        self.assertEqual(
            fields(["임대보증금>계약금(20%)", "임대보증금>잔금(80%)", "월임대료(원)"]),
            ["down_payment", "balance", "rent"],
        )

    def test_unknown_column_is_reported(self):
        _, _, _, unknown, _ = supplied(
            table(
                [
                    [
                        "대상단지",
                        "주택형",
                        "공급호수",
                        "임대보증금(원)",
                        "월임대료(원)",
                        "처음보는열",
                    ],
                    ["가나빌", "37A", "2", "1,000", "10", "x"],
                ]
            )
        )
        self.assertEqual([name for _, name in unknown], ["처음보는열"])

    def test_money_table_without_known_names_is_left_as_unread(self):
        _, uses, *_ = supplied(
            table([["뜻모를이름", "임대보증금(원)", "월임대료(원)"], ["37A", "1,000", "10"]])
        )
        self.assertEqual([use for _, use, _ in uses], [UNREAD])

    def test_heading_over_two_columns_is_carried_to_the_right(self):
        self.assertEqual(
            paths([["단지", "임대보증금", ""], ["단지", "계약금", "잔금"]]),
            ["단지", "임대보증금>계약금", "임대보증금>잔금"],
        )

    def test_districts(self):
        self.assertEqual(find_district("서울특별시 강북구 오현로 1(번동)"), "강북구")
        self.assertEqual(find_district("강북구, 노원구"), "")
        self.assertEqual(
            [district_cell(x) for x in ("동대\n문구", "강북", "중구")],
            ["동대문구", "강북구", "중구"],
        )


class SupplyTest(unittest.TestCase):
    HEAD = [
        [
            "단지명",
            "공급형별",
            "공급대상",
            "공급호수",
            "임대보증금(천원)",
            "임대보증금(천원)",
            "임대보증금(천원)",
            "월임대료(원)",
        ],
        ["단지명", "공급형별", "공급대상", "공급호수", "계", "계약금", "잔금", "월임대료(원)"],
    ]

    def test_deposit_is_the_whole_not_the_balance(self):
        rows, *_ = supplied(
            table(
                self.HEAD
                + [["가나빌", "22", "청년", "3", "84,960", "16,992", "67,968", "339,000"]],
                2,
            )
        )
        self.assertEqual(
            [
                rows[0][k]
                for k in (
                    "deposit_krw",
                    "down_payment_krw",
                    "balance_krw",
                    "monthly_rent_krw",
                    "units",
                )
            ],
            [84_960_000, 16_992_000, 67_968_000, 339_000, 3],
        )

    def test_income_groups_side_by_side_become_rows(self):
        head = [
            [
                "대상단지",
                "주택형",
                "모집호수",
                "월평균소득 50%이내",
                "월평균소득 50%이내",
                "월평균소득 70%이내",
                "",
            ],
            [
                "대상단지",
                "주택형",
                "모집호수",
                "임대보증금(천원)",
                "임대료(원)",
                "임대보증금(천원)",
                "임대료(원)",
            ],
        ]
        rows, *_ = supplied(
            table(head + [["가나빌", "42C", "1", "39,740", "409,600", "66,240", "682,600"]], 2)
        )
        self.assertEqual(
            [(r["income_group"], r["deposit_krw"], r["monthly_rent_krw"]) for r in rows],
            [
                ("월평균소득 50%이내", 39_740_000, 409_600),
                ("월평균소득 70%이내", 66_240_000, 682_600),
            ],
        )
        self.assertEqual(len({r["units_group"] for r in rows}), 1)  # 호수는 한 번만 센다

    def test_home_without_an_amount_says_where_it_is(self):
        rows, *_ = supplied(
            table([["자치구", "대상단지", "주택형", "공급호수"], ["강북구", "가나빌", "37A", "2"]])
        )
        self.assertIn(IN_ATTACHMENT, rows[0]["note"])
        self.assertNotIn("deposit_krw", {k for k, v in rows[0].items() if v})

    def test_total_line_is_not_a_home(self):
        rows, _, _, _, parsed = supplied(
            table(
                self.HEAD
                + [
                    ["합계", "", "", "5", "", "", "", ""],
                    ["가나빌", "22", "청년", "5", "1,000", "200", "800", "10"],
                ],
                2,
            )
        )
        self.assertEqual((len(rows), len(parsed[0]["totals"])), (1, 1))

    def test_waitlist_is_added_to_the_total_not_to_the_homes(self):
        by = {
            k: []
            for k in (
                "units",
                "units_priority",
                "units_general",
                "units_waitlist",
                "units_total",
                "units_built",
                "waiting_now",
            )
        }
        self.assertEqual(count_units(by | {"units": ["1"], "units_waitlist": ["6"]}), (1, 7, None))
        self.assertEqual(
            count_units(by | {"units": ["40"], "waiting_now": ["3"], "units_waitlist": ["20"]}),
            (None, 20, 40),
        )  # 예비자만 뽑는 공고의 `공급호수`는 지은 집이다

    def test_same_home_listed_for_two_incomes_is_one_home(self):
        head = [
            "연번",
            "자치구",
            "주택형",
            "주택명",
            "주소",
            "동",
            "호",
            "전용면적(㎡)",
            "임대보증금(만원)",
            "월임대료(원)",
        ]
        lists = [
            table(
                [
                    head,
                    [
                        "1",
                        "강북구",
                        "1A",
                        "가나빌",
                        "삼양로 1",
                        "1",
                        room,
                        "56.05",
                        money,
                        "532,300",
                    ],
                ],
                number=i,
                path=(f"시세의 {p}%",),
            )
            for i, (room, money, p) in enumerate((("0201", "5,166", 60), ("201", "6,027", 70)), 1)
        ]
        rows, *_ = supplied(*lists)
        self.assertEqual([r["deposit_krw"] for r in rows], [51_660_000, 60_270_000])
        self.assertEqual(len({r["units_group"] for r in rows}), 1)


class BorrowedValueTest(unittest.TestCase):
    """최대전환 표에는 호수와 넓이가 없어 앞의 공급 표에서 옮긴다. 그 값이 적힌 쪽을 따로 적는다(값 100개의 첫 대조, 07번)."""

    def test_page_of_the_number_and_the_area(self):
        first = table(
            [
                [
                    "단지명",
                    "공급형별",
                    "공급대상",
                    "주거전용",
                    "공급호수",
                    "임대보증금(천원)",
                    "월임대료(원)",
                ],
                ["가나빌", "59", "신혼부부", "59.97", "3", "200,000", "700,000"],
            ],
            page=14,
        )
        second = table(
            [
                [
                    "단지명",
                    "공급형별",
                    "공급대상",
                    "기준임대조건",
                    "기준임대조건",
                    "최대전환(보증금↑)",
                    "최대전환(보증금↑)",
                ],
                [
                    "단지명",
                    "공급형별",
                    "공급대상",
                    "임대보증금(천원)",
                    "월임대료(원)",
                    "임대보증금(천원)",
                    "월임대료(원)",
                ],
                ["가나빌", "59", "신혼부부", "200,000", "700,000", "288,600", "387,000"],
            ],
            2,
            page=55,
        )
        rows, *_ = supplied(first, second)
        self.assertEqual(
            [
                (
                    r["page"],
                    r["units_page"],
                    r["area_page"],
                    r["area_m2"],
                    r["units"],
                    r["deposit_krw"],
                )
                for r in rows
            ],
            [(14, 14, 14, 59.97, 3, 200_000_000), (55, 14, 14, 59.97, 3, 288_600_000)],
        )


class ConversionTest(unittest.TestCase):
    HEAD = [
        [
            "공급형별",
            "공급대상",
            "공급호수",
            "기본 임대조건",
            "기본 임대조건",
            "전환가능 보증금 한도액(천원)",
            "최대전환시 임대조건",
            "최대전환시 임대조건",
        ],
        [
            "공급형별",
            "공급대상",
            "공급호수",
            "임대보증금(천원)",
            "월임대료(원)",
            "전환가능 보증금 한도액(천원)",
            "임대보증금(천원)",
            "월임대료(원)",
        ],
    ]

    def test_signs_tell_the_direction_and_the_sum_is_checked(self):
        rows, *_ = supplied(
            table(
                self.HEAD
                + [
                    [
                        "16A",
                        "청년",
                        "5",
                        "39,960",
                        "165,830",
                        "(+)19,000\n(-)33,000",
                        "58,960\n6,960",
                        "65,830\n246,240",
                    ]
                ],
                2,
            )
        )
        self.assertEqual(
            [(r["rent_option"], r["deposit_krw"]) for r in rows],
            [(BASE, 39_960_000), (UP, 58_960_000), (DOWN, 6_960_000)],
        )
        self.assertFalse(any(r.get("reasons") for r in rows))

    def test_wrong_sum_is_flagged(self):
        rows, *_ = supplied(
            table(
                self.HEAD
                + [
                    [
                        "16A",
                        "청년",
                        "5",
                        "39,960",
                        "165,830",
                        "(+)19,000\n(-)33,000",
                        "58,961\n6,960",
                        "65,830\n246,240",
                    ]
                ],
                2,
            )
        )
        self.assertEqual(
            [[c for c, _ in r.get("reasons", [])] for r in rows], [[], ["전환 금액"], []]
        )

    def test_two_groups_sharing_one_price_both_get_both_directions(self):
        rows, *_ = supplied(
            table(
                self.HEAD
                + [
                    ["16A", "대학생", "5", "39,960", "165,830", "(+)19,000", "58,960", "65,830"],
                    ["16A", "청년", "5", "39,960", "165,830", "(-)33,000", "6,960", "246,240"],
                ],
                2,
            )
        )
        self.assertEqual(
            {(r["target_group"], r["rent_option"]) for r in rows},
            {(who, option) for who in ("대학생", "청년") for option in (BASE, UP, DOWN)},
        )


def workbook(folder, rows, merged=()):
    """글만 든 가장 작은 xlsx"""
    path = Path(folder) / "99_LH_공급주택목록.xlsx"
    texts = list(dict.fromkeys(v for r in rows for v in r if v))
    cells = "".join(
        f'<row r="{i}">'
        + "".join(
            f'<c r="{chr(64 + j)}{i}" t="s"><v>{texts.index(v)}</v></c>'
            for j, v in enumerate(r, 1)
            if v
        )
        + "</row>"
        for i, r in enumerate(rows, 1)
    )
    ns = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
    with zipfile.ZipFile(path, "w") as book:
        book.writestr(
            "xl/sharedStrings.xml",
            f"<sst {ns}>" + "".join(f"<si><t>{escape(t)}</t></si>" for t in texts) + "</sst>",
        )
        book.writestr(
            "xl/worksheets/sheet1.xml",
            f"<worksheet {ns}><sheetData>{cells}</sheetData><mergeCells>"
            + "".join(f'<mergeCell ref="{m}"/>' for m in merged)
            + "</mergeCells></worksheet>",
        )
    return path


class HousingListTest(unittest.TestCase):
    ROWS = [
        ["공급대상주택 목록"],
        ["순번", "주택정보", "", "", "", "수급자", "", "", "", "그 외(소득70%이하)", ""],
        [
            "",
            "",
            "",
            "",
            "",
            "기본 임대조건",
            "",
            "임대료→보증금 최대전환시",
            "",
            "기본 임대조건",
            "",
        ],
        [
            "",
            "주소",
            "호",
            "주택군 이름",
            "전용 면적",
            "임대보증금",
            "월임대료",
            "임대보증금",
            "월임대료",
            "임대보증금",
            "월임대료",
        ],
        [
            "1",
            "서울특별시 강북구 오현로 1(번동)",
            "102",
            "강북번동",
            "46.77",
            "7264000",
            "367950",
            "51364000",
            "147450",
            "7264000",
            "494910",
        ],
        [
            "2",
            "서울특별시 강북구 오현로 1(번동)",
            "202",
            "강북번동",
            "46.77",
            "7264000",
            "382530",
            "53164000",
            "153030",
            "7264000",
            "514340",
        ],
    ]
    MERGED = ("A2:A4", "B2:E3", "F2:I2", "J2:K2", "F3:G3", "H3:I3", "J3:K3")

    def read(self, rows):
        with tempfile.TemporaryDirectory() as folder:
            return list_rows(workbook(folder, rows, self.MERGED), "99", "신혼·신생아Ⅰ")

    def test_each_condition_is_a_row_and_the_source_is_the_file_and_number(self):
        rows, strange = self.read(self.ROWS)
        self.assertEqual(
            [
                (r["income_group"], r["rent_option"], r["deposit_krw"], r["monthly_rent_krw"])
                for r in rows
                if r["source_row"] == 1
            ],
            [
                ("수급자", BASE, 7_264_000, 367_950),
                ("수급자", UP, 51_364_000, 147_450),
                ("그 외(소득70%이하)", BASE, 7_264_000, 494_910),
            ],
        )
        self.assertEqual(
            {(r["source_file"], r["district"], r["unit_no"], r["units"]) for r in rows},
            {("99_LH_공급주택목록.xlsx", "강북구", n, 1) for n in ("102호", "202호")},
        )
        self.assertEqual(strange, [])

    def test_rent_under_a_heading_with_the_word_deposit_is_still_rent(self):
        """`임대료→보증금 최대전환시` 아래의 임대료 열을 보증금으로 읽던 흠"""
        rows, _ = self.read(self.ROWS)
        self.assertEqual(
            {r["monthly_rent_krw"] for r in rows if r["rent_option"] == UP}, {147_450, 153_030}
        )

    def test_unknown_column_is_named_by_its_letter(self):
        rows = [list(r) for r in self.ROWS]
        for r, text in zip(rows[1:], ("처음 보는 것", "", "", "x", "x"), strict=False):
            r.append(text)
        _, strange = self.read(rows)
        self.assertEqual(strange, ["L 처음 보는 것"])


def housing_pdf(folder, heads, rows, name="99_SH_housing_list.pdf"):
    """줄과 칸을 모두 선으로 나눈 pdf. heads는 [(글, 왼쪽 열, 오른쪽 열, 위 줄, 아래 줄)]이고 rows는 집의 칸이다."""
    import pymupdf

    wide, high, top = 170, 20, 2
    path = Path(folder) / name
    with pymupdf.open() as book:
        page = book.new_page(width=wide * len(rows[0]) + 40, height=400)

        def cell(text, left, right, above, below):
            box = pymupdf.Rect(
                20 + wide * left, 20 + high * above, 20 + wide * right, 20 + high * below
            )
            for start, stop in (
                (box.tl, box.tr),
                (box.bl, box.br),
                (box.tl, box.bl),
                (box.tr, box.br),
            ):
                page.draw_line(start, stop)
            page.insert_text((box.x0 + 2, box.y0 + 13), text, fontname="korea", fontsize=7)

        for head in heads:
            cell(*head)
        for r, row in enumerate(rows):
            for c, text in enumerate(row):
                cell(text, c, c + 1, top + r, top + r + 1)
        book.save(path)
    return path


class SHHousingListTest(unittest.TestCase):
    """SH의 주택목록 pdf"""

    HEADS = (
        ("연번", 0, 1, 0, 2),
        ("구분", 1, 2, 0, 2),
        ("자치구", 2, 3, 0, 2),
        ("호", 3, 4, 0, 2),
        ("주택명", 4, 5, 0, 2),
        ("소재지 주소", 5, 6, 0, 2),
        ("전용면적(㎡)", 6, 7, 0, 2),
        ("3순위 청년 (시세 50%, 기본 보증금)", 7, 10, 0, 1),
        ("1순위 대학생 (시세 30%)", 10, 12, 0, 1),
        ("보증금", 7, 8, 1, 2),
        ("임대료(VAT 미포함)", 8, 9, 1, 2),
        ("임대료(VAT 포함)", 9, 10, 1, 2),
        ("보증금", 10, 11, 1, 2),
        ("임대료(원)", 11, 12, 1, 2),
    )
    ROWS = (
        "1|신규공급|강북구|0301|가나빌|삼양로 4 (수유동, 가나빌) 102동|16.37|26,100,000|268,900|295,790|1,000,000|191,800",
        "2|재공급|마포구|0201|다라빌|성미산로 1 (성산동 3-20)|29.5|31,410,000|323,600|355,960|-|-",
    )

    def read(self, rows=ROWS, **more):
        with tempfile.TemporaryDirectory() as folder:
            path = housing_pdf(folder, self.HEADS, [r.split("|") for r in rows])
            return list_rows(path, "99", "청년", **more)

    def test_merged_heads_give_the_rank_and_the_group(self):
        rows, strange = self.read()
        self.assertEqual(
            [
                (
                    r["source_row"],
                    r["target_group"],
                    r["income_group"],
                    r["deposit_krw"],
                    r["monthly_rent_krw"],
                )
                for r in rows
            ],
            [
                (1, "청년", "3순위 (시세 50%)", 26_100_000, 268_900),
                (1, "대학생", "1순위 (시세 30%)", 1_000_000, 191_800),
                (2, "청년", "3순위 (시세 50%)", 31_410_000, 323_600),
            ],
        )  # `-`만 적힌 2번 집의 대학생은 줄을 만들지 않는다
        self.assertEqual(strange, [])
        first = rows[0]
        self.assertEqual(
            (
                first["source_page"],
                first["supply_type"],
                first["unit_no"],
                first["rent_option"],
                first["units"],
            ),
            (1, "신규", "102동 0301호", BASE, 1),
        )
        self.assertIn("부가세 포함 월 임대료 295,790원", first["note"])

    def test_planned_list_does_not_count_homes(self):
        rows, _ = self.read(planned=True)
        self.assertEqual({(r["units"], PLANNED in r["note"]) for r in rows}, {(None, True)})

    def test_missing_number_stops(self):
        with tempfile.TemporaryDirectory() as folder:
            rows = [r.split("|") for r in self.ROWS]
            rows[1][0] = "3"
            with self.assertRaises(ValueError):
                read_pdf(housing_pdf(folder, self.HEADS, rows))

    def test_words_of_one_line_keep_their_order(self):
        """영문과 한글의 글자 높이가 달라 `Hwells PARK 천호1`이 `천호1 Hwells PARK`로 뒤집히던 흠"""
        from preprocessing.housing_pdf import text_in

        words = [
            (50, 10.0, 70, 18.0, "천호1"),
            (10, 11.0, 30, 19.5, "Hwells"),
            (32, 11.0, 48, 19.5, "PARK"),
            (10, 24, 30, 32, "가동"),
        ]
        self.assertEqual(text_in(words, 0, 0, 100, 40), "Hwells PARK 천호1 가동")

    def test_income_takes_the_name_of_the_notice_with_the_same_average(self):
        """41번의 목록은 머리글에 소득 50%라고 적었지만 금액은 공고문의 80% 구간이다"""

        def row(income, deposit, source="", option=BASE, units=1):
            return {
                "complex_name": "가나빌",
                "housing_type": "42C",
                "income_group": income,
                "deposit_krw": deposit,
                "rent_option": option,
                "source_file": source,
                "units": units,
            }

        listed = [row("소득50%", 74_000_000, "x.pdf"), row("소득50%", 76_000_000, "x.pdf")]
        told = [
            row("80%이내", 75_000_000, option=MEAN, units=2),
            row("130%이내", 88_000_000, option=MEAN, units=2),
        ]
        self.assertEqual(normalize.notice_incomes(told + listed), {"소득50%": "80%이내"})
        self.assertEqual(normalize.notice_incomes(told[1:] + listed), {})

    def test_home_for_one_kind_of_applicant(self):
        cell = "다라빌\n(마포구 성미산로 1, 성산동 3-20)\n*‘이공계 인재’ 신청유형만 신청가능"
        self.assertEqual(
            normalize.only_for([{"table": {"rows": [["마포구", cell]]}}, {"text": "표가 아님"}]),
            [("성산동3-20", "이공계 인재")],
        )


class DateTest(unittest.TestCase):
    def read(self, text, announced="2026-06-25"):
        return [
            (m["start"], m["end"], m["start_time"], m["end_time"]) for m in moments(text, announced)
        ]

    def test_year_is_the_first_one_after_the_notice(self):
        self.assertEqual(
            self.read("7.6(월) 10:00 ~ 7.8(수) 16:00"),
            [("2026-07-06", "2026-07-08", "10:00", "16:00")],
        )
        self.assertEqual(
            self.read("1.27.(수)", "2026-09-30"), [("2027-01-27", "2027-01-27", "", "")]
        )

    def test_period_over_the_new_year(self):
        self.assertEqual(
            self.read("2026. 12. 14.(월) ~ 2. 12.(금)")[0][:2], ("2026-12-14", "2027-02-12")
        )

    def test_short_years(self):
        self.assertEqual(self.read("’26. 9. 30. (수)")[0][0], "2026-09-30")
        self.assertEqual(
            self.read("27.1.18.(월)\n~\n1.20.(수)")[0][:2], ("2027-01-18", "2027-01-20")
        )  # 따옴표가 없는 연도

    def test_months_only(self):
        self.assertEqual(self.read("2026. 10. ~ 2026. 11.")[0][:2], ("2026-10", "2026-11"))

    def test_numbers_without_year_or_weekday_are_not_dates(self):
        self.assertEqual(self.read("제2조 3. 4. 항"), [])

    def test_wrong_weekday_and_reversed_period_are_flagged(self):
        self.assertIn("요일", moments("2026. 7. 6.(화)", "")[0]["problem"])
        self.assertIn("빠름", moments("2026. 7. 8.(수) ~ 2026. 7. 6.(월)", "")[0]["problem"])

    def test_postmark_deadline_is_not_another_date(self):
        self.assertEqual(
            len(self.read("2026. 9. 14.(월) ~ 9. 16.(수) ※ 2026. 9. 16.(수) 소인분까지")), 1
        )


class ScheduleTest(unittest.TestCase):
    DETAIL = [
        ["공급단계", "일정", "내용"],
        ["신청접수\n(온라인)", "2026. 9. 3.(목)\n10:00\n~\n2026. 9. 4.(금)\n17:00", ""],
        ["서류심사 대상자 발표", "2026. 9. 8.(화)", ""],
        ["당첨자 발표", "2026. 11. 23.(월)", ""],
    ]

    def test_steps_in_rows(self):
        rows, *_ = schedule_rows([table(self.DETAIL)], "99", "2026-08-14")
        self.assertEqual(
            [(r["event"], r["start"], r["end"]) for r in rows],
            [
                ("신청접수", "2026-09-03", "2026-09-04"),
                ("서류제출 대상자 발표", "2026-09-08", "2026-09-08"),
                ("당첨자 발표", "2026-11-23", "2026-11-23"),
            ],
        )

    def test_summary_only_fills_missing_steps(self):
        summary = table(
            [
                ["모집공고", "신청접수", "서류심사 대상자 발표", "당첨자 발표", "계약체결"],
                [
                    "2026. 8. 14.(금)",
                    "2026. 9. 3.(목)",
                    "2026. 9. 8.(화)",
                    "2026. 11. 23.(월)",
                    "2026. 11. 30.(월)",
                ],
            ],
            number=2,
        )
        rows, uses, checks = schedule_rows([summary, table(self.DETAIL)], "99", "2026-08-14")
        self.assertEqual(
            [r["event"] for r in rows if r["table_id"] == summary["block_id"]],
            ["입주자 모집공고", "계약체결"],
        )
        self.assertEqual(
            [r["event"] for r in checks], ["신청접수", "서류제출 대상자 발표", "당첨자 발표"]
        )

    def test_two_steps_stacked_in_one_cell_keep_their_own_names(self):
        head = [
            "모집공고",
            "신청접수",
            "서류심사\n대상자 발표",
            "입주자격\n검증 및 소명",
            "계약체결",
        ]
        cells = [
            "2026.\n8. 14.(금)",
            "2026.\n8. 31.(월)",
            "2026.\n9. 7.(월)\n심사서류\n제출\n2026.\n9. 8.(화)\n~ 9. 14.(월)",
            "2026.\n9월 ~ 12월\n당첨자(예비자)\n발표\n2027.\n1. 7.(목)",
            "(전자계약)\n2027. 1. 18.(월)\n(방문계약)\n2027. 1. 20.(수)\n입주\n2027. 2. 1.(월)\n~ 4. 2.(금)",
        ]
        rows, *_ = schedule_rows([table([head, cells])], "99", "2026-08-14")
        self.assertEqual(
            [(r["event"], r["start"]) for r in rows][2:],
            [
                ("서류제출 대상자 발표", "2026-09-07"),
                ("서류제출", "2026-09-08"),
                ("자격검증·소명", "2026-09"),
                ("당첨자 발표", "2027-01-07"),
                ("계약체결", "2027-01-18"),
                ("계약체결", "2027-01-20"),
                ("입주", "2027-02-01"),
            ],
        )


class CriteriaTest(unittest.TestCase):
    PATH = ("신청자격", "소득·자산 기준")

    def read(self, *tables):
        rows, _, _, missed = criteria_rows(list(tables), "99", "청년")
        self.assertEqual(missed, [])
        return rows

    def test_household_size_in_columns(self):
        rows = self.read(
            table(
                [
                    ["구분", "2인 가구", "3인 가구"],
                    ["월평균 소득의 150%", "8,799,405원 이하", "12,252,644원 이하"],
                    [
                        "(맞벌이인 경우) 월평균 소득의 200%",
                        "11,732,540원 이하",
                        "16,336,858원 이하",
                    ],
                ],
                path=self.PATH,
            )
        )
        self.assertEqual(
            [(r["household_size"], r["ratio_pct"], r["dual_income"], r["value"]) for r in rows],
            [
                ("2인", 150, "", 8_799_405),
                ("3인", 150, "", 12_252_644),
                ("2인", 200, "맞벌이", 11_732_540),
                ("3인", 200, "맞벌이", 16_336_858),
            ],
        )

    def test_extra_points_by_children(self):
        head = [["구분", "맞벌이 여부", "가구원 수", "출생자녀 수", "적용 소득기준", "총자산가액"]]
        rows = self.read(
            table(
                head
                + [
                    ["신혼부부", "X", "3인", "1인", "110%", "379,000,000원"],
                    ["신혼부부", "○", "4인 이상", "2인 이상", "140%", "413,000,000원"],
                ],
                path=self.PATH,
            )
        )
        self.assertEqual(
            [
                (r["kind"], r["household_size"], r["children"], r["dual_income"], r["value"])
                for r in rows
            ],
            [
                ("소득 비율", "3인", "1명", "맞벌이 아님", 110),
                ("총자산", "3인", "1명", "맞벌이 아님", 379_000_000),
                ("소득 비율", "4인 이상", "2명 이상", "맞벌이", 140),
                ("총자산", "4인 이상", "2명 이상", "맞벌이", 413_000_000),
            ],
        )

    def test_hundred_millions_and_ten_thousands(self):
        rows = self.read(
            table(
                [
                    ["구분", "기준"],
                    ["총자산", "총자산가액 3억 6,200만원 이하"],
                    ["자동차", "자동차가액 4,542만원 이하"],
                ],
                path=self.PATH,
            )
        )
        self.assertEqual(
            [(r["kind"], r["value"]) for r in rows],
            [("총자산", 362_000_000), ("자동차", 45_420_000)],
        )

    def test_amounts_by_children_in_one_cell(self):
        cell = "총자산 합산 기준 ① 2023. 3. 28. 이후 출생한 자녀(태아 포함)만 1명 있는 경우: 72,800만원 ② 2023. 3. 28. 이후 출생한 자녀가 2명 이상인 경우: 79,400만원 ④ ①,②,③에 해당하지 않는 경우: 66,200만원"
        rows = self.read(
            table([["구분", "소득 및 자산 보유 기준"], ["총자산", cell]], path=self.PATH)
        )
        self.assertEqual(
            [(r["children"], r["value"]) for r in rows],
            [("1명", 728_000_000), ("2명 이상", 794_000_000), ("", 662_000_000)],
        )

    def purposes(self, *tables):
        return [(r["ratio_pct"], r["purpose"]) for r in self.read(*tables)]

    def test_quota_income_is_not_the_eligibility(self):
        """우선배정의 소득 기준을 신청자격처럼 적던 흠(값 100개의 첫 대조, 45번)"""
        rows = [["구분", "2인 가구"], ["월평균 소득의 120%", "7,039,524원 이하"]]
        self.assertEqual(
            self.purposes(table(rows, path=("입주자 선정", "다. 우선배정"))), [(120, "우선배정")]
        )
        self.assertEqual(self.purposes(table(rows, path=self.PATH)), [(120, "신청자격")])

    def test_lower_ratio_of_one_person_is_for_points_or_rent(self):
        income = table(
            [
                ["구분", "2인 가구"],
                ["월평균소득 50% 이하", "3,519,762원"],
                ["월평균소득 100% 이하", "6,452,897원"],
            ],
            path=self.PATH,
        )
        points = table(
            [["순위", "항목", "배점"], ["2·3순위", "소득기준 50% 이하", "3점"]],
            number=2,
            path=("가점",),
        )
        rent = words("시중 시세 60% : 수급계층, 월평균소득 50% 이내인 자", number=3)
        self.assertEqual(self.purposes(income, points), [(50, "가점"), (100, "신청자격")])
        self.assertEqual(
            [
                (r["ratio_pct"], r["purpose"])
                for r in criteria_rows([income, rent], "99", "청년")[0]
            ],
            [(50, "임대조건"), (100, "신청자격")],
        )

    def test_unexplained_lower_ratio_is_flagged(self):
        rows = self.read(
            table(
                [
                    ["구분", "2인 가구"],
                    ["월평균소득 50% 이하", "3,519,762원"],
                    ["월평균소득 100% 이하", "6,452,897원"],
                ],
                path=self.PATH,
            )
        )
        self.assertEqual([bool(r.get("reasons")) for r in rows], [True, False])

    def test_words(self):
        self.assertEqual(
            [children_of(x) for x in ("없음 (기준)", "1인 (+10%p)", "2인 이상 (+20%p)")],
            ["0명", "1명", "2명 이상"],
        )
        self.assertEqual(
            [dual_of(x) for x in ("X", "○", "맞벌이 신혼부부", "일반 신혼부부", "")],
            ["맞벌이 아님", "맞벌이", "맞벌이", "맞벌이 아님", ""],
        )


class CheckTest(unittest.TestCase):
    def notice(self, supply=(), schedule=(), **more):
        blank = dict.fromkeys(normalize.SUPPLY, "") | {
            k: None
            for k in ("units", "units_incl_waitlist", "units_built", *normalize.KRW.values())
        }
        rows = [
            blank
            | {
                "level": "주택형별",
                "complex_name": f"단지{i}",
                "housing_type": "37A",
                "units": 1,
                "units_group": f"t#{i}",
                "table_id": "t",
                "rent_option": BASE,
                "note": "",
            }
            | r
            for i, r in enumerate(supply)
        ]
        return {
            "meta": {},
            "supply": rows,
            "schedule": list(schedule),
            "criteria": [],
            "checks": [],
            "uses": [],
            "totals": {},
        } | more

    def flagged(self, check, notice):
        check(notice)
        return [[name for name, _ in r.get("reasons", [])] for r in notice["supply"]]

    def test_down_payment_and_balance(self):
        rows = [
            {"deposit_krw": 100, "down_payment_krw": 20, "balance_krw": 80, "monthly_rent_krw": 1},
            {"deposit_krw": 100, "down_payment_krw": 20, "balance_krw": 79, "monthly_rent_krw": 1},
        ]
        self.assertEqual(
            self.flagged(normalize.check_money, self.notice(rows)), [[], ["금액의 합"]]
        )

    def test_amount_ten_times_off(self):
        rows = [{"deposit_krw": x, "monthly_rent_krw": 1} for x in (100, 110, 120, 1_300)]
        self.assertEqual(
            self.flagged(normalize.check_money, self.notice(rows)), [[], [], [], ["동떨어진 금액"]]
        )

    def test_empty_required_value(self):
        rows = [
            {"deposit_krw": 100, "monthly_rent_krw": 1},
            {"deposit_krw": 100},
            {"note": IN_ATTACHMENT},
            {},
        ]
        self.assertEqual(
            self.flagged(normalize.check_required, self.notice(rows)),
            [[], ["필수 속성"], [], ["필수 속성"]],
        )

    def test_number_of_homes(self):
        rows = [
            {"units": 3, "units_group": "t#1"},
            {"units": 3, "units_group": "t#1"},
            {"units": 2, "units_group": "t#2"},
        ]
        self.assertEqual(
            self.flagged(normalize.check_units, self.notice(rows, meta={"units": 5})), [[], [], []]
        )
        self.assertEqual(
            self.flagged(normalize.check_units, self.notice(rows, meta={"units": 8})),
            [["호수의 합"]] * 3,
        )
        self.assertEqual(
            self.flagged(
                normalize.check_units,
                self.notice(rows, totals={"t": [(3, None, None), (2, None, None)]}),
            ),
            [[], [], []],
        )
        self.assertEqual(
            self.flagged(normalize.check_units, self.notice(rows, totals={"t": [(6, None, None)]})),
            [["호수의 합"]] * 3,
        )

    def test_value_that_is_not_on_the_page(self):
        notice = self.notice(
            [{"page": 1, "deposit_raw": "1,000(천원)"}, {"page": 1, "deposit_raw": "2,000(천원)"}]
        )
        self.assertEqual(
            self.flagged(lambda n: normalize.check_text(n, lambda page: "보증금1,000"), notice),
            [[], ["원문에 있는 값"]],
        )

    def test_only_a_table_checked_against_the_original_becomes_ok(self):
        def settled(confirmed):
            notice = self.notice([{"doc_id": "99", "page": 2, "table_id": "a"}])
            normalize.settle([notice], {("99", 2): ["표"]}, confirmed)
            return notice["supply"][0]["status"]

        self.assertEqual(settled([]), "확인 필요")
        self.assertEqual(
            settled(
                [{"table_id": "a", "check": normalize.IN_FAILURES, "only": "", "note": "같음"}]
            ),
            "ok",
        )
        self.assertEqual(
            settled(
                [{"table_id": "b", "check": normalize.IN_FAILURES, "only": "", "note": "같음"}]
            ),
            "확인 필요",
        )

    def test_pages_named_in_the_failures(self):
        rows = [
            {"doc_id": "31", "page": "", "missing_field": "표", "reason": "5~7쪽의 표"},
            {"doc_id": "50", "page": "4", "missing_field": "표", "reason": "45번 15쪽과 같음"},
        ]
        self.assertEqual(
            set(normalize.failure_pages(rows)), {("31", 5), ("31", 6), ("31", 7), ("50", 4)}
        )


if __name__ == "__main__":
    unittest.main()
