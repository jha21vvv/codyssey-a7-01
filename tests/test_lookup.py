"""공고 고르기와 표 조회의 작은 시험. 지어낸 공고로 본다. 떼어 둔 공고의 내용은 보지 않는다"""

import csv
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from notice_rag import lookup, notices  # noqa: E402
from notice_rag.lookup import filters, look_up, place_section, render, units_of, won  # noqa: E402
from notice_rag.notices import Catalog, at_complex, in_region, kinds_of, read_notices  # noqa: E402

SUPPLY = next(csv.reader(open(notices.TABLES / "supply.csv", encoding="utf-8-sig", newline="")))
SCHEDULE = next(csv.reader(open(notices.TABLES / "schedule.csv", encoding="utf-8-sig", newline="")))


def notice(doc_id, title, day, agency="SH", category="행복주택"):
    folder = tempfile.TemporaryDirectory()
    path = Path(folder.name) / "metadata.jsonl"
    path.write_text(
        f'{{"doc_id": "{doc_id}", "agency": "{agency}", "title": "{title}", "category": "{category}", "announce_date": "{day}"}}\n',
        encoding="utf-8",
    )
    try:
        return read_notices(path)[doc_id]
    finally:
        folder.cleanup()


def home(
    doc_id,
    name="가단지",
    district="강남구",
    group="청년",
    deposit=10_000_000,
    rent=100_000,
    option="기본",
    number=1,
    **more,
):
    return {
        **dict.fromkeys(SUPPLY, ""),
        "doc_id": doc_id,
        "page": "12",
        "level": "주택형별",
        "complex_name": name,
        "district": district,
        "housing_type": "22",
        "area_m2": "22.64",
        "area_raw": "22.64",
        "target_group": group,
        "rent_option": option,
        "units": "3",
        "units_page": "12",
        "units_group": f"{doc_id}#{number}",
        "deposit_krw": str(deposit),
        "monthly_rent_krw": str(rent),
        "status": "ok",
        **more,
    }


def step(doc_id, start, end, event="신청접수", method="인터넷", **more):
    return {
        **dict.fromkeys(SCHEDULE, ""),
        "doc_id": doc_id,
        "page": "9",
        "event": event,
        "event_raw": event,
        "method": method,
        "start": start,
        "end": end,
        "raw": f"{start}~{end}",
        "status": "ok",
        **more,
    }


NOTICES = {
    n.doc_id: n
    for n in (
        notice("91", "2025년 3차 행복주택 입주자 모집(정정)", "2025-12-31"),
        notice("92", "2026년 1차 행복주택 입주자 모집", "2026-05-28"),
        notice("93", "2026년 2차 행복주택 입주자 모집", "2026-08-28"),
        notice("94", "2026년 3차 행복주택 입주자 모집", "2026-12-23"),
        notice("95", "서울가좌 행복주택 예비입주자 모집공고(2026.05.07)", "2026-05-07", "LH"),
        notice("96", "서울공릉 신혼희망타운 행복주택", "2026-07-29", "LH"),
    )
}


def said(*search, asked=("보증금과 임대료",), group=None):
    return {
        "asked": list(asked),
        "search": [{"notice": n, "field": f, "value": v} for n, f, v in search],
        "applicant": [{"whose": "본인", "field": "group", "value": group}] if group else [],
    }


def catalog(supply=(), schedule=(), as_of=date(2026, 12, 31)):
    return Catalog(NOTICES, list(supply), list(schedule), as_of)


class ChooseTest(unittest.TestCase):
    def pick(self, *conditions, **tables):
        return catalog(**tables).choose(list(conditions))

    def test_names(self):
        self.assertEqual(
            (NOTICES["91"].year, NOTICES["91"].round, NOTICES["95"].round), (2025, "3차", "")
        )
        self.assertEqual(
            notice(
                "1",
                "26년 2차 신혼·신생아매입임대주택Ⅱ(전세형) 예비입주자 모집공고",
                "2026-06-25",
                "LH",
                "매입임대",
            ).kinds,
            {"매입임대", "신혼·신생아 매입임대", "신혼·신생아 매입임대Ⅱ"},
        )
        self.assertEqual(
            kinds_of("제9차 장기전세주택2(미리내집) 입주자 모집", "미리내집_장기전세"), {"미리내집"}
        )
        self.assertEqual(
            kinds_of("제51차 장기전세주택 입주자 모집", "미리내집_장기전세"), {"장기전세주택"}
        )
        self.assertEqual(
            notice("1", "2026년 하반기 신혼·신생아 매입임대Ⅰ 입주자 모집", "2026-09-30").round,
            "하반기",
        )

    def test_same_round_in_two_years(self):
        choice = self.pick(("agency", "SH"), ("category", "행복주택"), ("round", "3차"))
        self.assertEqual(choice.doc_ids, ["94", "91"])  # 새 것이 앞이다
        self.assertIn("2025년과 2026년에 모두", choice.notes[0])
        self.assertEqual(self.pick(("round", "3차"), ("announced", "2026")).doc_ids, ["94"])
        self.assertEqual(self.pick(("round", "3차"), ("announced", "작년")).doc_ids, ["91"])

    def test_earlier_rounds(self):
        choice = self.pick(("category", "행복주택"), ("round", "이전"))
        self.assertEqual(choice.doc_ids, ["93", "92", "91"])
        self.assertEqual({d for d, _ in choice.left_out}, {"94", "95", "96"})
        self.assertIn("회차가 없는", dict(choice.left_out)["95"])
        self.assertIn("이전 회차로 본 것: 2026년 2차, 2026년 1차, 2025년 3차", choice.notes[0])
        # 기준일이 앞이면 그때의 가장 새 것이 달라지고, 뒤에 나온 공고는 까닭을 적고 뺀다
        before = catalog(as_of=date(2026, 9, 1)).choose([("agency", "SH"), ("round", "이전")])
        self.assertEqual(before.doc_ids, ["92", "91"])
        self.assertIn("뒤에 나온", dict(before.left_out)["94"])
        self.assertEqual(self.pick(("agency", "SH"), ("round", "최근")).doc_ids, ["94"])

    def test_rounds_are_counted_per_kind(self):
        """장기전세 51차는 행복주택 3차보다 먼저 나왔어도 그 유형에서는 가장 새 회차다."""
        others = {
            n.doc_id: n
            for n in (
                notice(
                    "81",
                    "제51차 장기전세주택 입주자 모집",
                    "2026-10-01",
                    category="미리내집_장기전세",
                ),
                notice(
                    "82",
                    "제50차 장기전세주택 입주자 모집",
                    "2026-03-01",
                    category="미리내집_장기전세",
                ),
            )
        }
        found = Catalog({**NOTICES, **others}, [], [], date(2026, 12, 31))
        self.assertEqual(found.choose([("agency", "SH"), ("round", "최근")]).doc_ids, ["94", "81"])
        self.assertEqual(
            found.choose([("agency", "SH"), ("round", "이전")]).doc_ids, ["93", "92", "82", "91"]
        )

    def test_complex_and_region_only_narrow_when_found(self):
        supply = [home("92", "나단지", "마포구"), home("93", "가 단지")]
        self.assertEqual(
            self.pick(("agency", "SH"), ("complex", "가단지"), supply=supply).doc_ids, ["93"]
        )
        self.assertEqual(self.pick(("complex", "서울가좌")).doc_ids, ["95"])
        missing = self.pick(("round", "1차"), ("complex", "없는단지"), supply=supply)
        self.assertEqual((missing.doc_ids, len(missing.notes)), (["92"], 1))
        region = self.pick(("agency", "SH"), ("region", "마포"), supply=supply)
        self.assertEqual(region.doc_ids, ["92"])
        why = dict(region.left_out)
        self.assertIn("집이 없다", why["93"])
        self.assertIn("알 수 없다", why["91"])  # 표에 줄이 없는 공고는 `없다`고 하지 않는다

    def test_complex_written_without_danji(self):
        """표는 `이펜하우스7단지`를 `이펜하우스 7`로 적기도 한다. 이름이 그 번호로 끝날 때만 같은 단지다"""
        names = [
            "천왕 이펜하우스 7",
            "천왕이펜하우스 17",
            "신내3-4",
            "강일2지구",
            "서울 번동3",
            "강동리엔파크13단지",
        ]
        supply = [home("93", name, number=n) for n, name in enumerate(names)]

        def found(said):
            return [r["complex_name"] for r in supply if at_complex(r, said)]

        for said, want in (
            ("천왕이펜하우스7단지", names[:1]),
            ("이펜하우스 17단지", names[1:2]),
            ("번동3단지", names[4:5]),
            ("신내3단지", []),
            ("강일2단지", []),
            ("이펜하우스1단지", []),
            ("리엔파크13단지", names[5:]),
            ("3단지", names[5:]),
            ("번동", names[4:5]),
        ):
            self.assertEqual(found(said), want, said)
        self.assertEqual(
            self.pick(("agency", "SH"), ("complex", "이펜하우스7단지"), supply=supply).doc_ids,
            ["93"],
        )

    def test_no_match_and_no_condition(self):
        self.assertEqual(self.pick(("category", "행복주택"), ("round", "7차")).doc_ids, [])
        everything = self.pick(("housing_type", "22㎡"))
        self.assertEqual((len(everything.doc_ids), everything.narrowed), (6, False))

    def test_status(self):
        schedule = [
            step("94", "2026-12-30", "2027-01-02"),
            step("93", "2026-09-09", "2026-09-11"),
            step("92", "2027-01-05", "2027-01-06"),
            step("91", "2026-12-30", "2027-01-02", status="확인 필요"),
        ]
        self.assertEqual(
            self.pick(("agency", "SH"), ("status", "접수 중"), schedule=schedule).doc_ids, ["94"]
        )
        waiting = self.pick(("agency", "SH"), ("status", "접수 예정"), schedule=schedule)
        self.assertEqual((waiting.doc_ids, [d for d, _ in waiting.left_out]), (["92"], ["91"]))

    def test_region_names(self):
        row = {"district": "중랑구", "address": "서울특별시 중랑구 신내동"}
        self.assertFalse(in_region(row, "중구"))
        self.assertTrue(
            in_region(row, "중랑") and in_region(row, "신내동") and in_region(row, "서울")
        )


class LookUpTest(unittest.TestCase):
    def test_unsure_rows_are_not_used_and_missing_notice_is_named(self):
        supply = [
            home("94"),
            home("94", "나단지", status="확인 필요", deposit=99_000_000, number=2),
            home("91", status="확인 필요", deposit=77_000_000),
        ]
        answer = look_up("보증금", said((1, "agency", "SH")), catalog(supply))
        text = render(answer)
        self.assertNotIn("9,900만", text)
        self.assertNotIn("7,700만", text)
        self.assertEqual(
            [(s.doc_id, bool(s.why)) for s in answer.sections],
            [("94", False), ("93", True), ("92", True), ("91", True)],
        )
        for d in ("91", "92", "93"):
            self.assertIn(NOTICES[d].title, text)
        self.assertIn("공급하는 집이 없다는 뜻은 아니다", text)

    def test_average_is_called_average(self):
        supply = [home("94", option="평균", deposit=5_000_000), home("93", deposit=10_000_000)]
        answer = look_up("보증금", said((1, "agency", "SH")), catalog(supply))
        self.assertIn("평균(집마다의 금액이 아님) 보증금 500만 원", render(answer))
        self.assertFalse(any("500만" in line for line in answer.compared))  # 평균은 견주지 않는다

    def test_units_counted_once(self):
        rows = [
            home("94"),
            home("94", option=lookup.UP),
            home("94", group="고령자"),
            home("94", number=2, units="4", units_incl_waitlist="9"),
        ]
        self.assertEqual(units_of(rows), (7, 9, ["12쪽"]))
        self.assertEqual(
            units_of(
                [
                    home("94", units="2"),
                    home("94", number=5, level="주택별", units="1"),
                    home("94", number=6, level="주택별", units="1"),
                ]
            )[0],
            2,
        )

    def test_options_are_joined_to_their_home(self):
        supply = [
            home("94"),
            home("94", option=lookup.UP, deposit=18_000_000, rent=50_000, page="51"),
            home("94", group="고령자", deposit=12_345_000),
        ]
        lines = (
            look_up("보증금", said((1, "round", "3차"), (1, "announced", "2026")), catalog(supply))
            .sections[0]
            .lines
        )
        self.assertEqual(len(lines), 3)  # 호수 한 줄과 집 두 줄
        self.assertIn(
            "보증금 1,000만 원, 월 임대료 10만 원 [12쪽]; 보증금을 최대로 올리면 보증금 1,800만 원, 월 임대료 5만 원 [51쪽]",
            lines[1],
        )
        self.assertIn("1,234만 5,000원", lines[2])

    def test_filters(self):
        supply = [
            home("94"),
            home("94", group="고령자", number=2),
            home("94", district="마포구", number=3),
            home("94", number=4, supply_type="재공급"),
        ]

        def rows(question, *search, **more):
            return [
                r["units_group"]
                for r in look_up(
                    question,
                    said((1, "round", "3차"), (1, "announced", "2026"), *search, **more),
                    catalog(supply),
                )
                .sections[0]
                .rows
            ]

        self.assertEqual(rows("보증금", (1, "region", "강남구"), group="청년"), ["94#1", "94#4"])
        self.assertEqual(rows("재공급 보증금"), ["94#4"])
        self.assertEqual(rows("보증금", (1, "housing_type", "36B")), [])
        none = look_up(
            "보증금",
            said((1, "round", "3차"), (1, "announced", "2026"), group="대학생"),
            catalog(supply),
        ).sections[0]
        self.assertIn("표에 있는 대상: 고령자, 청년", none.why)

    def test_schedule_event_and_end_order(self):
        schedule = [
            step("94", "2027-01-11", "2027-01-13"),
            step("94", "2027-05-28", "2027-05-28", "당첨자 발표", ""),
            step("93", "2026-09-09", "2026-09-11", end_time="17:00"),
        ]
        answer = look_up(
            "신청 기간", said((1, "agency", "SH"), asked=["일정"]), catalog(schedule=schedule)
        )
        text = render(answer)
        self.assertIn("2027년 1월 11일 ~ 2027년 1월 13일, 원문 `2027-01-11~2027-01-13` [9쪽]", text)
        self.assertNotIn("5월 28일", text)
        self.assertEqual(
            [bool(s.notes) for s in answer.sections], [True, False, False, False]
        )  # 94는 시각이 없고 93은 17:00이 있다
        self.assertTrue(answer.compared[0].index("2차") < answer.compared[0].index("3차"))
        self.assertIn(
            "5월 28일",
            render(
                look_up(
                    "당첨자 발표일",
                    said((1, "round", "3차"), asked=["일정"]),
                    catalog(schedule=schedule),
                )
            ),
        )

    def test_long_list_says_what_it_leaves_out(self):
        supply = [home("94", number=n, deposit=10_000_000 + n * 1000) for n in range(40)]
        lines = (
            look_up("보증금", said((1, "round", "3차"), (1, "announced", "2026")), catalog(supply))
            .sections[0]
            .lines
        )
        self.assertIn("40개라 앞의 10개만", " ".join(lines))
        self.assertIn("1,000만 원 ~ 1,003만 9,000원", " ".join(lines))

    def test_hidden_notice_shows_only_counts(self):
        supply = [home("94", deposit=30_000_000), home("91", deposit=77_000_000)]
        answer = look_up("보증금", said((1, "round", "3차")), catalog(supply), hide={"91"})
        text = render(answer)
        self.assertIn("답할 줄 1개, 쪽 12", text)
        self.assertNotIn("7,700만", text)
        self.assertEqual(answer.compared, [])  # 견줄 공고가 하나뿐이면 견주지 않는다
        self.assertEqual([s.rows for s in answer.sections if s.doc_id == "91"], [[]])
        none = look_up(
            "보증금", said((1, "round", "3차"), group="고령자"), catalog(supply), hide={"91"}
        )
        self.assertNotIn("청년", next(s.why for s in none.sections if s.doc_id == "91"))

    def test_same_home_in_two_notices(self):
        """동과 호를 대면 그 집만 보고, 같은 집의 금액이 얼마나 달라졌는지 적는다. `8동`은 `108동`이 아니다"""

        def unit(doc_id, no, **more):
            return home(doc_id, unit_no=no, number=no, **more)

        supply = [
            unit("93", "108동 202호"),
            unit("93", "101동 202호", deposit=1_000_000),
            unit("94", "108동 202호", deposit=12_000_000),
            unit("94", "8동 202호", deposit=1_000_000),
        ]
        answer = look_up("108동 202호 보증금 올랐어요?", said((1, "agency", "SH")), catalog(supply))
        self.assertFalse(any("101동" in line for s in answer.sections for line in s.lines))
        self.assertTrue(
            any(
                "같은 집 가단지 · 108동 202호" in x
                and "보증금 1,000만 원에서 1,200만 원으로(200만 원 높다), 월 임대료 10만 원에서 10만 원으로(같다)"
                in x
                for x in answer.compared
            ),
            answer.compared,
        )
        self.assertEqual(
            [
                len(s.rows)
                for s in look_up(
                    "지금 101동 1203호에 사는데 보증금은?",
                    said((1, "agency", "SH")),
                    catalog([unit("93", "1동 201호")]),
                ).sections
                if s.rows
            ],
            [1],
        )  # 사는 집을 말한 것일 수 있다
        zero = [unit("93", "1동 0201호"), unit("93", "1동 201호", group="고령자"), home("94")]
        answer = look_up("1동 201호 보증금", said((1, "agency", "SH")), catalog(zero))
        self.assertEqual(
            [len(s.rows) for s in answer.sections if s.rows], [1, 2]
        )  # 앞의 0은 떼고 견준다. 동호가 빈 표는 그것으로 거르지 않는다
        self.assertTrue(
            any(
                "8동202호인 줄이 없어" in n
                for s in look_up(
                    "8동 202호 보증금", said((1, "agency", "SH")), catalog(supply)
                ).sections
                for n in s.notes
            )
        )  # `108동`을 `8동`으로 보지 않는다

    def test_unknown_unit_is_told_with_the_places(self):
        """표에 없는 동호나 비어 있는 칸으로는 거르지 않되, 어디인지 답할 때도 그렇다고 적는다"""
        rows = [
            home("93", unit_no="101동 202호", number=1),
            home("93", "나단지", district="중랑구", unit_no="1동 201호", number=2),
        ]
        section = place_section(
            NOTICES["93"], rows, filters("77동 7777호는 어느 구에 있어요?", [], [])
        )
        self.assertEqual(
            (len(section.lines), section.why, section.notes),
            (2, "", ["표에 77동7777호인 줄이 없어 그것으로는 거르지 않았다"]),
        )
        self.assertIn(
            "칸이 비어 있어",
            place_section(
                NOTICES["93"], [home("93")], filters("재공급 단지는 어디예요?", [], [])
            ).notes[0],
        )

    def test_rooms_and_counts_are_not_mixed(self):
        """호실과 집의 수를 헷갈리지 않게 적는다. 같은 집이 소득마다 여러 줄이면 호수는 한 번만 적는다"""
        room = place_section(
            NOTICES["93"],
            [home("93", unit_no="304호", units="1")],
            filters("강남구 집 호수까지 알려 주세요", [], []),
        ).lines[0]
        self.assertIn("동호 304호", room)
        self.assertNotIn("1호 [", room)
        many = [home("93", unit_no=f"{n}호", units="1", number=n) for n in range(101, 108)]
        self.assertIn(
            "· 7호 [", place_section(NOTICES["93"], many, []).lines[0]
        )  # 많으면 집의 수만 적는다
        same = [
            home("93", group="청년 소득 있음", units_incl_waitlist="9"),
            home("93", group="청년 소득 없음", units_incl_waitlist="9", rent=90_000),
        ]
        text = render(
            look_up(
                "가단지 몇 호 뽑아요?",
                said((1, "round", "2차"), (1, "complex", "가단지"), asked=("공급 호수",)),
                catalog(same),
            )
        )
        self.assertEqual(
            (text.count("3호, 예비자까지 9명"), text.count("위에 적은 것과 같은 집")), (1, 1)
        )

    def test_veiled_table_is_not_called_unreadable(self):
        """표를 일부러 비운 공고는 읽지 못했다고 하지 않는다. 줄의 수도 적지 않는다"""
        supply, schedule = (
            [home("94"), home("93"), home("92", district="마포구")],
            [step("93", "2026-09-09", "2026-09-11")],
        )
        veiled = Catalog(NOTICES, supply, schedule, date(2026, 12, 31), hide={"93"})
        for asked in (["보증금과 임대료"], ["일정"]):
            text = render(
                look_up(
                    "보증금과 신청 날짜",
                    said((1, "agency", "SH"), (1, "round", "2차"), asked=asked),
                    veiled,
                )
            )
            self.assertIn("답하지 못함: 평가용으로 떼어 둔 공고라 확인하지 않았다", text)
            self.assertNotRegex(text, r"읽지 못|답할 줄")
        why = dict(veiled.choose([("agency", "SH"), ("region", "강남구")]).left_out)
        self.assertEqual(
            (why["93"], "집이 없다" in why["92"], "읽지 못해" in why["91"]),
            ("평가용으로 떼어 둔 공고라 확인하지 않았다", True, True),
        )

    def test_compared_says_who_is_missing(self):
        supply = [
            home("94", deposit=30_000_000),
            home("93", deposit=20_000_000),
            home("91", deposit=1_000_000),
        ]
        compared = look_up(
            "보증금", said((1, "agency", "SH")), catalog(supply), hide={"91"}
        ).compared
        self.assertIn("가장 낮은 것은 SH 2026년 2차", compared[0])
        self.assertEqual(
            compared[-1], f"견주지 못한 공고: {NOTICES['92'].name}, {NOTICES['91'].name}"
        )

    def test_amounts_of_the_attached_list(self):
        """금액이 첨부 주택목록(pdf)에만 있는 SH 매입임대"""
        from notice_rag import lookup
        from preprocessing import housing_list

        self.assertEqual(lookup.PLANNED, housing_list.PLANNED)
        listed = {
            "page": "",
            "level": "주택별",
            "units": "1",
            "source_file": "94_SH_housing_list.pdf",
            "source_page": "3",
        }
        supply = [
            home(
                "94",
                deposit="",
                rent="",
                number=1,
                note="호별 금액은 첨부 주택목록(94_SH_housing_list.pdf)",
            ),
            home(
                "94",
                number=2,
                unit_no="0201호",
                source_row="12",
                note="부가세 포함 월 임대료 110,000원",
                **listed,
            ),
            home("94", number=3, unit_no="0202호", source_row="13", deposit=20_000_000, **listed),
            home("94", number=4, name="나단지 102동", unit_no="0201호", source_row="14", **listed),
        ]

        def ask(question, name, rows=supply):
            search = (1, "round", "3차"), (1, "announced", "2026"), (1, "complex", name)
            return look_up(question, said(*search), catalog(rows)).sections[0]

        section = ask("가단지 201호 보증금", "가단지")
        self.assertEqual([r["source_row"] for r in section.rows], ["12"])
        self.assertIn(
            "월 임대료 10만 원(부가세를 더하면 110,000원) [94_SH_housing_list.pdf 3쪽 12번]",
            section.lines[-1],
        )
        self.assertEqual(
            [r["source_row"] for r in ask("가단지 보증금", "가단지").rows], ["12", "13"]
        )
        self.assertEqual(
            [r["source_row"] for r in ask("나단지 102동 201호 보증금", "나단지").rows], ["14"]
        )
        here = place_section(NOTICES["94"], supply[:3], [])
        self.assertEqual((len(here.lines), [r["units_group"] for r in here.rows]), (1, ["94#1"]))
        planned = [r | {"units": "", "note": lookup.PLANNED} for r in supply[1:3]]
        section = ask("가단지 보증금", "가단지", planned)
        self.assertIn("공급예정(참고용) 목록에 있는 2호", " ".join(section.notes))
        self.assertNotIn("이번에 공급하는 집", " ".join(section.lines))

    def test_rows_of_the_attached_list_are_told_apart(self):
        """첨부 목록의 집을 물었을 때 다른 건물, 사는 집, 대상, 이름이 섞이지 않는지"""
        here = {
            "page": "",
            "level": "주택별",
            "units": "1",
            "source_file": "94_SH_housing_list.pdf",
        }
        one, other = "강동구 가로 1 (천호동 38-8)", "강동구 나로 2 (고덕동 180-5)"
        rows = [
            home(
                "94",
                "가단지[천호동]",
                group="",
                deposit="",
                rent="",
                note="호별 금액은 첨부 주택목록",
            ),
            home("94", number=2, unit_no="0201호", address=one, source_row="1", **here),
            home("94", number=3, unit_no="0201호", address=other, source_row="2", **here),
            home("94", "", number=4, unit_no="0301호", address=one, source_row="3", **here),
            home("94", "스테이III", number=5, unit_no="0101호", source_row="4", **here),
        ]

        def ask(question, name, who=(), asked=("보증금과 임대료",)):
            search = (1, "round", "3차"), (1, "announced", "2026"), (1, "complex", name)
            conditions = said(*search, asked=asked)
            conditions["applicant"] = [
                {"whose": "본인", "field": "group", "value": w, "source_text": w} for w in who
            ]
            section = look_up(question, conditions, catalog(rows)).sections[0]
            return [r["source_row"] for r in section.rows], section

        found, section = ask("가단지 0201호 보증금", "가단지")
        self.assertEqual(found, ["1", "2"])
        self.assertTrue(one in section.lines[1] and other in section.lines[2])
        self.assertIn("201호인 집만 적었다", section.notes)
        self.assertEqual(ask("보증금", "가단지[천호동]")[0], ["1"])
        self.assertEqual(ask("보증금", "명칭없음")[0], ["3"])
        self.assertEqual(ask("보증금", "스테이Ⅲ")[0], ["4"])
        self.assertEqual(ask("지금 101호 사는데 가단지 보증금", "가단지")[1].notes, [])
        self.assertEqual(ask("가단지 201호에 살고 싶은데 보증금", "가단지")[0], ["1", "2"])
        found, section = ask("보증금", "가단지", ["한부모가족"])
        self.assertEqual((found, section.why), (["1", "2"], ""))
        self.assertIn("한부모가족(으)로는 거르지 않았다", section.notes[0])
        self.assertEqual(
            ask("몇 집이고 얼마", "가단지", asked=("보증금과 임대료", "공급 호수"))[0], ["1", "2"]
        )

    def test_same_name_in_another_place_is_not_the_same_home(self):
        from notice_rag.lookup import same_homes, supply_section

        def sides(second):
            return [
                supply_section(NOTICES[d], [home(d, unit_no="0304호", address=where)], [])
                for d, where in (("94", "천호동 181-10"), ("93", second))
            ]

        self.assertEqual(len(same_homes(sides("천호동 181-10"))), 1)
        self.assertEqual(same_homes(sides("성내동 521-3")), [])

    def test_no_amount_is_said_once(self):
        supply = [
            home("94", deposit="", rent="", number=n, note="금액은 공고문에 없고 첨부에 있음")
            for n in range(3)
        ]

        def ask(*asked):
            return look_up(
                "보증금",
                said((1, "round", "3차"), (1, "announced", "2026"), asked=asked),
                catalog(supply),
            ).sections[0]

        section = ask("보증금과 임대료")
        self.assertEqual(
            (len(section.lines), section.why),
            (1, "맞는 줄 3개에 금액이 없다(금액은 공고문에 없고 첨부에 있음)"),
        )
        self.assertEqual(
            (len(ask("보증금과 임대료", "공급 호수").lines), ask("공급 호수").why), (4, "")
        )

    def test_month_only_date(self):
        """달까지만 적힌 일정이 있어도 멈추지 않는다"""
        rows = [
            step("94", "2027-01-11", "2027-01-13"),
            step("94", "2027-02", "2027-02", event="자격검증·소명"),
        ]
        lines = (
            look_up(
                "일정",
                said((1, "round", "3차"), (1, "announced", "2026"), asked=("일정",)),
                catalog(schedule=rows),
            )
            .sections[0]
            .lines
        )
        self.assertIn("2027년 1월 11일 ~ 2027년 1월 13일", lines[0])
        self.assertIn("2027년 2월, 원문", lines[1])

    def test_odd_type_does_not_stop(self):
        """숫자처럼 보이는 다른 글자나 아주 긴 수에도 멈추지 않는다"""
        for odd in ("²", "①", "٣٦", "36²", "1" * 400):
            self.assertFalse(lookup.fits_type(home("93"), odd), odd)
        self.assertTrue(
            all(lookup.fits_type(home("93"), v) for v in ("22", "22㎡", "22형", "22.64"))
        )

    def test_types_in_one_cell(self):
        """`36A,B`처럼 한 칸에 둘을 적은 표에서도 하나로 찾는다"""

        def fits(cell, *said):
            return [
                v for v in said if lookup.fits_type({"housing_type": cell, "area_raw": "36.48"}, v)
            ]

        self.assertEqual(
            fits("36A,B", "36A형", "36B", "36형", "36A,B", "36C", "B", "26A"),
            ["36A형", "36B", "36형", "36A,B"],
        )
        self.assertEqual(fits("26A, 26B", "26A", "26B형", "26형"), ["26A", "26B형"])
        self.assertEqual(fits("", "36A", "A"), [])

    def test_type_names(self):
        self.assertEqual(
            [
                lookup.type_name({"housing_type": t, "area_raw": "22.64"})
                for t in ("22", "29A", "29형", "29A (남성)", "")
            ],
            ["22형", "29A형", "29형", "29A (남성)", "22.64㎡"],
        )
        row = {
            "housing_type": "",
            "area_raw": "80.540000000000006",
        }  # 엑셀의 소수 오차. 보인 값으로 다시 물어도 찾는다
        self.assertEqual(
            (
                lookup.type_name(row),
                lookup.fits_type(row, "80.54㎡"),
                bool(lookup.fits_type(row, "80.5㎡")),
            ),
            ("80.54㎡", True, False),
        )

    def test_won(self):
        self.assertEqual(
            [won(v) for v in (84_960_000, 339_000, 155_830, 7_000, 0)],
            ["8,496만 원", "33만 9,000원", "155,830원", "7,000원", "0원"],
        )


class PlaceTest(unittest.TestCase):
    def test_type_and_group_stay_together(self):
        """주택형마다 뽑는 계층이 다르면 짝지어 적고, 같으면 따로 적는다"""

        def line(*pairs):
            return place_section(
                NOTICES["91"],
                [home("91", group=g, housing_type=t, number=n) for n, (t, g) in enumerate(pairs)],
                [],
            ).lines[0]

        self.assertIn(
            "22형(청년, 대학생), 36형(신혼부부)",
            line(("22", "청년"), ("22", "대학생"), ("36", "신혼부부")),
        )
        self.assertIn("22형, 36형 · 청년", line(("22", "청년"), ("36", "청년")))


class FoundByReviewTest(unittest.TestCase):
    """코드를 다시 읽어 찾은 것"""

    def test_turned_money_is_said(self):
        """한도로 걸러 전환한 금액만 남았으면 기본 금액처럼 적지 않는다"""
        rows = [
            home("94", deposit=49_300_000, rent=172_550),
            home("94", deposit=7_300_000, rent=295_050, option=lookup.DOWN),
            home("94", deposit=69_300_000, rent=72_550, option=lookup.UP),
        ]

        def lines(*search):
            return "\n".join(
                look_up(
                    "보증금 얼마예요?",
                    said((1, "round", "3차"), (1, "announced", "2026"), *search),
                    catalog(rows),
                )
                .sections[0]
                .lines
            )

        self.assertIn(
            "보증금을 최대로 내렸을 때 보증금 730만 원", lines((1, "deposit_max", "15000000원"))
        )
        self.assertIn(
            "보증금을 최대로 올렸을 때 보증금 6,930만 원", lines((1, "rent_max", "100000원"))
        )
        self.assertIn("청년: 보증금 4,930만 원, 월 임대료 172,550원", lines())
        self.assertNotIn("내렸을 때", lines())

    def test_bundled_complexes(self):
        """`2,9,10단지`와 `3~6단지`처럼 묶어 적은 줄도 그 단지의 것이다"""
        row = {"complex_name": "강일지구 - 강일리버파크 2,9,10단지"}
        self.assertEqual(
            [at_complex(row, f"강일리버파크 {n}단지") for n in (1, 2, 9, 10, 29)],
            [False, True, True, True, False],
        )
        self.assertEqual(
            [
                at_complex({"complex_name": "마곡엠밸리 1~8, 10~12단지"}, f"마곡엠밸리{n}단지")
                for n in (4, 9, 11)
            ],
            [True, False, True],
        )
        self.assertFalse(at_complex(row, "송파파크데일 2단지"))

    def test_name_only_in_title(self):
        """공고의 이름으로만 찾은 단지로는 표를 거르지 않고, 그렇다고 적는다"""
        found = look_up(
            "보증금", said((1, "complex", "가좌 행복주택")), catalog([home("95", name="서가좌1")])
        )
        self.assertEqual((found.sections[0].doc_id, len(found.sections[0].rows)), ("95", 1))
        self.assertIn("공고의 이름으로만 찾았다", found.sections[0].notes[0])

    def test_two_steps(self):
        for question, events in (
            ("서류 제출이랑 계약은 언제예요?", ["서류제출", "계약체결"]),
            ("접수 기간이랑 당첨자 발표일이요", ["당첨자 발표", "신청접수"]),
            ("서류제출 대상자 발표일이 언제예요?", ["서류제출 대상자 발표"]),
            ("2차랑 3차 접수 언제예요?", ["신청접수"]),
            ("서류는 접수하고 바로 내나요?", ["서류제출"]),
            ("보증금이요", []),
        ):
            self.assertEqual(lookup.events_asked(question), events, question)

    def test_when(self):
        """`지난달`은 기준일로 바꾸고, 날짜로 바꿀 수 없는 `최근`으로는 거르지 않는다"""

        def find(value, as_of):
            return catalog(as_of=as_of).choose([("agency", "SH"), ("announced", value)])

        self.assertEqual(find("지난달", date(2027, 1, 1)).doc_ids, ["94"])
        self.assertEqual(find("이번 달", date(2026, 8, 31)).doc_ids, ["93"])
        self.assertEqual(len(find("최근", date(2027, 1, 1)).doc_ids), 4)
        self.assertIn("공고한 때를 날짜로 알 수 없어", find("최근", date(2027, 1, 1)).notes[0])

    def test_district_is_not_part_of_a_name(self):
        self.assertFalse(
            in_region(
                {"district": "강남구", "address": "강남구 삼성동 1", "complex_name": ""}, "성동"
            )
        )
        self.assertFalse(
            in_region(
                {"district": "서초구", "address": "서초구 강남대로 1", "complex_name": ""}, "강남"
            )
        )
        self.assertTrue(
            in_region({"district": "성동구", "address": "", "complex_name": ""}, "성동")
        )


if __name__ == "__main__":
    unittest.main()
