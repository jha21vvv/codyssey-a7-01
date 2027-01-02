"""되묻기의 작은 시험. 지어낸 공고로 본다. API를 부르지 않는다: python -m unittest discover -s tests"""

import json
import re
import sys
import tempfile
import unittest
from dataclasses import replace
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from notice_rag.asking import NEEDS, PERSONAL, decide, josa, only_counts, read_person, span  # noqa: E402
from notice_rag.notices import KINDS, Catalog, read_notices  # noqa: E402

ROWS = [  # 번호, 기관, 유형, 제목, 공고일, 접수 시작, 접수 끝
    (
        "80",
        "SH",
        "청년안심주택",
        "2026년 3차 청년안심주택(공공임대) 입주자 모집",
        "2026-12-28",
        "2027-01-25",
        "2027-01-27",
    ),
    (
        "81",
        "SH",
        "행복주택",
        "2025년 3차 행복주택 입주자 모집",
        "2025-12-31",
        "2026-01-16",
        "2026-01-20",
    ),
    (
        "82",
        "SH",
        "행복주택",
        "2026년 2차 행복주택 입주자 모집",
        "2026-08-28",
        "2026-09-09",
        "2026-09-11",
    ),
    (
        "83",
        "SH",
        "행복주택",
        "2026년 3차 행복주택 입주자 모집",
        "2026-12-23",
        "2027-01-11",
        "2027-01-13",
    ),
    (
        "84",
        "LH",
        "행복주택",
        "서울가좌 행복주택 예비입주자 모집공고(2026.05.07)",
        "2026-05-07",
        "2026-05-19",
        "2026-05-21",
    ),
    (
        "85",
        "LH",
        "행복주택",
        "서울가좌,휘경 행복주택 예비입주자 모집공고",
        "2026-11-30",
        "2026-12-14",
        "2026-12-15",
    ),
    (
        "86",
        "SH",
        "매입임대",
        "2026년 2차 청년 매입임대주택 입주자 모집",
        "2026-12-28",
        "2027-01-18",
        "2027-01-20",
    ),
    (
        "87",
        "SH",
        "미리내집",
        "제9차 장기전세주택2(미리내집) 입주자 모집",
        "2026-12-21",
        "2027-01-04",
        "2027-01-06",
    ),
    (
        "88",
        "LH",
        "매입임대",
        "26년 1차 신혼·신생아 매입임대Ⅰ 예비입주자 모집공고",
        "2026-03-31",
        "2026-04-15",
        "2026-04-17",
    ),
    (
        "89",
        "LH",
        "매입임대",
        "26년 2차 신혼·신생아 매입임대Ⅰ 예비입주자 모집공고",
        "2026-06-25",
        "2026-07-06",
        "2026-07-08",
    ),
    (
        "90",
        "SH",
        "매입임대",
        "2026년 상반기 신혼·신생아 매입임대Ⅰ 입주대기자 모집",
        "2026-02-10",
        "2026-03-02",
        "2026-03-04",
    ),
    (
        "91",
        "LH",
        "행복주택",
        "서울공릉 행복주택 예비입주자 모집공고",
        "2026-12-22",
        "2027-01-04",
        "2027-01-06",
    ),
    (
        "92",
        "SH",
        "장기전세주택",
        "제52차 장기전세주택 입주자 모집",
        "2026-12-21",
        "2027-01-14",
        "2027-01-19",
    ),
]
HOMES = [
    {"doc_id": d, "district": place, "address": "", "complex_name": ""}
    for d, place in (
        ("82", "강남구"),
        ("83", "강남구"),
        ("86", "강남구"),
        ("87", "강남구"),
        ("88", "강남구"),
        ("89", "강남구"),
        ("90", "마포구"),
        ("80", "강남구"),
        ("91", "노원구"),
    )
]


def notices(rows=ROWS):
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "metadata.jsonl"
        names = (
            "doc_id",
            "agency",
            "category",
            "title",
            "announce_date",
            "apply_start",
            "apply_end",
        )
        path.write_text(
            "".join(
                json.dumps(dict(zip(names, r, strict=False)), ensure_ascii=False) + "\n"
                for r in rows
            ),
            encoding="utf-8",
        )
        return read_notices(path)


NOTICES, TODAY = notices(), date(2027, 1, 1)


def said(*search, intent="eligibility", asked=("신청 자격과 예외",), who=()):
    return {
        "intent": intent,
        "asked": list(asked),
        "search": [{"notice": n, "field": f, "value": v} for n, f, v in search],
        "applicant": [{"whose": w, "field": f, "value": v, "source_text": v} for w, f, v in who],
    }


def go(question, conditions, as_of=TODAY, more=None, **state):
    return decide(question, conditions, Catalog(NOTICES | (more or {}), HOMES, [], as_of), **state)


YOUTH = (1, "agency", "SH"), (1, "category", "청년 매입임대"), (1, "round", "2차")
HAPPY, HAPPY3 = (
    (1, "category", "행복주택"),
    ((1, "agency", "SH"), (1, "category", "행복주택"), (1, "round", "3차")),
)
SAFE = (1, "category", "청년안심주택"), (1, "round", "3차")
NEWLY = (1, "agency", "LH"), (1, "category", "신혼·신생아 매입임대Ⅰ"), (1, "round", "2차")
CONTENT = {"intent": "notice_content", "asked": ("보증금과 임대료",)}
MONEY = ["소득", "자산"]  # 신청할 수 있는지 되물을 때 함께 묻는 것 (D-036)


def ME(**facts):
    return [("본인", f, v) for f, v in facts.items()]


class NoticeTest(unittest.TestCase):
    def test_one_open_notice_is_assumed_and_said(self):
        """`3차`가 두 해에 있고 하나만 접수가 남았으면 묻지 않고, 무엇을 뺐는지 적는다"""
        got = go("SH 행복주택 3차 보증금은?", said(*HAPPY3, **CONTENT))
        self.assertEqual((got.action, got.doc_ids, got.focus), ("answer", {1: ["83"]}, ["83"]))
        self.assertIn("SH 2026년 3차", got.notes[0])
        self.assertIn("SH 2025년 3차", got.notes[1])

    def test_waiting_for_the_result(self):
        """발표는 접수가 끝난 뒤에 하므로, 기다리는 사람의 공고는 접수가 끝난 공고다. 그 날이 남았으면 새 공고로 넘겨짚지 않는다 (D-026)"""
        plan = [
            {"doc_id": d, "event": event, "start": day, "end": "", "status": "ok"}
            for d, event, day in (
                ("82", "서류제출 대상자 발표", "2026-09-21"),
                ("82", "당첨자 발표", "2027-01-29"),
                ("82", "계약체결", "2027-02-15"),
                ("83", "당첨자 발표", "2027-05-28"),
            )
        ]

        def asks(question, day=TODAY):
            return decide(
                question, said(*HAPPY3[:2], **CONTENT), Catalog(NOTICES, HOMES, plan, day, hide=())
            ).ask

        for question in (
            "SH 행복주택 당첨자 발표 언제예요?",
            "SH 행복주택 신청했는데 결과는 며칠에 나와요?",
            "SH 행복주택 당첨됐는지 언제 알아요?",
            "SH 행복주택 계약은 언제 해요?",
        ):
            self.assertEqual(asks(question), ["공고"], question)
        for question in (
            "SH 행복주택 서류심사 대상자 발표 언제예요?",
            "SH 행복주택 이번에 넣으려는데 발표 언제예요?",
            "SH 행복주택 접수 언제예요?",
            "SH 행복주택 보증금은?",
            "SH 행복주택 계약할 때 보증금은 얼마예요?",
        ):
            self.assertEqual(
                asks(question), [], question
            )  # 그 날이 지났거나, 이제 신청하려는 사람이거나, 때를 물은 것이 아니다
        self.assertEqual(asks("SH 행복주택 당첨자 발표 언제예요?", date(2027, 1, 13)), ["공고"])

    def test_open_day_edges(self):
        """접수를 시작하는 날과 끝나는 날은 접수 중이다"""
        for day, state in ((10, "접수 예정"), (11, "접수 중"), (13, "접수 중"), (14, "접수 끝남")):
            self.assertEqual(Catalog(NOTICES, [], [], date(2027, 1, day)).progress("83"), state)

    def test_closed_ones_are_asked(self):
        for day, action, ids in (
            (TODAY, "ask", ["85", "84"]),
            (date(2026, 12, 14), "answer", ["85"]),
        ):  # 하나가 접수 중이던 날에는 묻지 않는다
            got = go(
                "서울가좌 행복주택 보증금은?",
                said(HAPPY, (1, "complex", "서울가좌"), **CONTENT),
                day,
            )
            self.assertEqual((got.action, got.doc_ids[1]), (action, ids))
        got = go("서울가좌 행복주택 보증금은?", said(HAPPY, (1, "complex", "서울가좌"), **CONTENT))
        self.assertEqual((got.ask, got.focus), (["공고"], []))
        for part in (
            "서울가좌,휘경",
            "2026년 11월 30일 공고",
            "(2026년 5월 7일 공고, 2026년 5월 19~21일 접수 끝남)",
        ):
            self.assertIn(part, got.text)
        self.assertNotIn("(2026.05.07)", got.text)  # 이름 끝의 공고일은 두 번 적지 않는다

    def test_type_alone_is_not_a_notice(self):
        """서로 다른 종류가 걸리면 접수가 남은 것이 하나뿐이어도 묻는다"""
        got = go("행복주택 보증금 얼마예요?", said(HAPPY, **CONTENT))
        self.assertEqual((got.action, got.ask), ("ask", ["공고"]))
        self.assertIn("SH 2026년 3차", got.text)
        self.assertIn("접수가 끝난 공고가 4개 더", got.text)
        self.assertNotIn("유형(", got.text)  # 이미 말한 단서는 다시 달라고 하지 않는다

    def test_same_type_in_other_complexes_is_asked(self):
        """LH 행복주택은 회차가 아니라 단지로 나뉜다. 접수가 남은 91번 하나로 넘겨짚지 않는다"""
        self.assertEqual(
            go("LH 행복주택 보증금은?", said((1, "agency", "LH"), HAPPY, **CONTENT)).ask, ["공고"]
        )

    def test_region_does_not_mix_types(self):
        """`강남구 매입임대`에서 접수가 남은 것이 청년 유형 하나뿐이어도 신혼부부에게 그것으로 답하지 않는다"""
        got = go(
            "신혼부부인데 강남구 매입임대 신청할 수 있나요?",
            said((1, "region", "강남구"), (1, "category", "매입임대"), who=ME(group="신혼부부")),
        )
        self.assertEqual((got.action, got.doc_ids[1]), ("ask", ["86", "89", "88"]))

    def test_two_open_ones_are_asked(self):
        more = {"93": replace(NOTICES["83"], doc_id="93", round="4차")}
        self.assertEqual(
            go("SH 행복주택 보증금은?", said(*HAPPY3[:2], **CONTENT), more=more).ask, ["공고"]
        )

    def test_unknown_period_is_asked(self):
        """접수 기간을 모르는 공고가 섞이면 끝났는지 알 수 없으므로 정하지 않는다"""
        more = {"93": replace(NOTICES["82"], doc_id="93", round="1차", period=())}
        self.assertEqual(
            go("SH 행복주택 보증금은?", said(*HAPPY3[:2], **CONTENT), more=more).ask, ["공고"]
        )

    def test_words_only_in_the_name(self):
        """`전세형`과 `한옥`은 조건의 필드에 자리가 없다. 질문의 글에서 찾는다"""
        more = {
            "93": replace(
                NOTICES["89"],
                doc_id="93",
                title="26년 2차 신혼·신생아 매입임대Ⅱ(전세형) 예비입주자 모집공고",
                kinds=frozenset({"신혼·신생아 매입임대", "신혼·신생아 매입임대Ⅱ", "매입임대"}),
            )
        }
        search = said((1, "agency", "LH"), (1, "round", "2차"), **CONTENT)
        self.assertEqual(go("LH 2차 전세형 보증금", search, more=more).doc_ids, {1: ["93"]})
        self.assertEqual(go("LH 2차 보증금", search, more=more).ask, ["공고"])
        got = go("전세형 보증금", said(**CONTENT), more=more)
        self.assertEqual((got.action, got.focus), ("answer", ["93"]))
        catalog = Catalog(
            {
                "93": replace(
                    NOTICES["91"], doc_id="93", title="서울금천 중소기업 행복주택(산업단지형) 모집"
                )
            },
            [],
            [],
            TODAY,
        )
        self.assertEqual(
            [catalog.has_complex("93", n) for n in ("금천 산단", "서울금천", "금천 아파트", "")],
            [True, True, False, False],
        )
        self.assertEqual(
            [
                catalog.has_region("93", n)
                for n in ("금천구", "금천", "서울", "서울특별시 금천구", "강남구", "중구")
            ],
            [True] * 4 + [False] * 2,
        )  # 표가 없으면 이름에서 찾는다

    def test_no_clue(self):
        got = go("보증금 얼마예요?", said(**CONTENT))
        self.assertEqual(got.ask, ["공고"])
        self.assertNotIn("일 공고", got.text)
        self.assertEqual(
            go("보증금 얼마예요?", said(**CONTENT), date(2026, 1, 5)).ask, ["공고"]
        )  # 나온 공고가 하나뿐인 날에도 묻는다

    def test_unknown_place(self):
        got = go("행복주택 무지개마을 보증금", said(HAPPY, (1, "complex", "무지개마을"), **CONTENT))
        self.assertEqual(got.ask, ["공고"])
        self.assertIn(
            "`무지개마을`은 공고 이름과 주택 목록에서 찾지 못했습니다. `행복주택`에 맞는 공고가 6개",
            got.text,
        )  # 맞는 것처럼 말하지 않는다
        self.assertIn(
            "찾지 못했습니다",
            go("무지개마을 보증금", said((1, "complex", "무지개마을"), **CONTENT)).text,
        )
        got = go(
            "SH 행복주택 3차 무지개마을 보증금",
            said(*HAPPY3, (1, "complex", "무지개마을"), **CONTENT),
        )
        self.assertEqual(got.doc_ids, {1: ["83"]})
        self.assertIn("찾지 못했습니다", got.notes[-1])  # 공고가 정해져도 그 단지는 없다고 알린다

    def test_many_at_once_is_not_asked(self):
        """`지난 회차`와 `회차별`은 여러 공고를 그대로 둔다 (D-022)"""
        got = go("SH 행복주택 지난 회차 보증금", said(*HAPPY3[:2], (1, "round", "이전"), **CONTENT))
        self.assertEqual((got.action, got.doc_ids[1]), ("answer", ["82", "81"]))
        more = {
            "93": replace(NOTICES["90"], doc_id="93", round="하반기", announced=date(2026, 9, 1))
        }
        got = go(
            "신혼 매입임대1 지난 회차 보증금",
            said(NEWLY[1], (1, "round", "이전"), **CONTENT),
            more=more,
        )  # 기관이 둘이어도 유형이 하나면 묻지 않는다
        self.assertEqual((got.action, got.doc_ids[1]), ("answer", ["88", "90"]))
        got = go("LH 신혼 매입임대 회차별 보증금", said(*NEWLY[:2], **CONTENT))
        self.assertEqual((got.action, got.doc_ids[1]), ("answer", ["89", "88"]))

    def test_nothing_fits(self):
        got = go(
            "LH 행복주택 22㎡ 3차",
            said(
                (1, "agency", "LH"),
                *HAPPY3[1:],
                (1, "housing_type", "22㎡"),
                (1, "rent_max", "300000원"),
                **CONTENT,
            ),
        )
        self.assertEqual((got.action, got.ask), ("no_notice", []))
        for part in (
            "2027년 1월 1일 기준으로",
            "`LH 행복주택 3차`에 맞는 공고가 없습니다",
            "회차 조건을 빼고",
            "서울가좌",
            "주택형과 넓이, 월 임대료는 아직 맞춰 보지 않았습니다",
        ):
            self.assertIn(part, got.text)

    def test_one_of_two_is_missing(self):
        two = said(
            *HAPPY3,
            (2, "agency", "LH"),
            (2, "category", "행복주택"),
            (2, "round", "3차"),
            **CONTENT,
        )
        got = go("SH 행복주택 3차랑 LH 행복주택 3차 보증금", two)
        self.assertEqual((got.action, got.doc_ids), ("answer", {1: ["83"], 2: []}))
        self.assertIn("`LH 행복주택 3차`에 맞는 공고가 없습니다", got.notes[-1])

    def test_future_notice_is_not_offered(self):
        day = date(2026, 9, 10)
        self.assertEqual(
            go("SH 행복주택", said(*HAPPY3[:2], **CONTENT), day).doc_ids, {1: ["82"]}
        )  # 3차는 아직 나오지 않았다
        got = go(
            "서울 SH 행복주택 뭐 있어요?",
            said(
                *HAPPY3[:2],
                (1, "region", "강남구"),
                intent="find_notices",
                asked=(),
                who=ME(group="청년"),
            ),
            day,
        )
        self.assertEqual(got.doc_ids, {1: ["82"]})


class PersonTest(unittest.TestCase):
    def ask(self, question, *search, who=(), **more):
        return go(question, said(*search, who=who, **more)).ask

    def test_needs_follow_the_type(self):
        """사람이 확인한 개발 문항 dev-12와 dev-20에서 빠진 것에 소득과 자산을 더한 것이다"""
        self.assertEqual(
            self.ask("SH 청년 매입임대 2차 저도 신청할 수 있어요?", *YOUTH),
            ["나이", "무주택 여부", "혼인 여부", *MONEY],
        )
        self.assertEqual(
            self.ask(
                "저희 부부도 미리내집 9차 신청할 수 있을까요?",
                (1, "category", "미리내집"),
                (1, "round", "9차"),
                who=ME(marital="기혼"),
            ),
            ["거주지", "무주택 여부", "혼인신고일", *MONEY],
        )
        more = {
            "93": replace(NOTICES["91"], doc_id="93", kinds=frozenset({"신혼희망타운", "행복주택"}))
        }
        search = said((1, "category", "신혼희망타운"))
        self.assertEqual(
            go("신혼희망타운 신청 되나요?", search, more=more).ask,
            ["무주택 여부", "혼인신고일", "거주지", *MONEY],
        )
        self.assertEqual(
            self.ask("신청할 수 있나요?", *NEWLY, who=ME(group="한부모가족")),
            ["무주택 여부", "자녀", *MONEY],
        )  # 한부모가족은 혼인 기간이 아니라 6세 이하 자녀가 있는지로 가른다
        self.assertEqual(
            self.ask(
                "장기전세 52차 신청 되나요?", (1, "category", "장기전세주택"), (1, "round", "52차")
            ),
            ["거주지", "무주택 여부", *MONEY],
        )

    def test_every_type_has_needs(self):
        self.assertLessEqual(set(KINDS) - {"매입임대"}, set(NEEDS))
        self.assertLessEqual(
            {n for some in NEEDS.values() for part in some for n in part}, set(PERSONAL)
        )

    def test_only_what_is_missing(self):
        self.assertEqual(
            self.ask(
                "스물아홉 미혼인데 넣을 수 있나요?", *YOUTH, who=ME(age="29세", marital="미혼")
            ),
            ["무주택 여부", *MONEY],
        )
        self.assertEqual(
            go(
                "넣을 수 있나요?",
                said(*YOUTH, who=ME(age="29세", marital="미혼", housing="무주택")),
            ).action,
            "answer",
        )

    def test_notice_and_person_in_one_message(self):
        got = go("행복주택 신청할 수 있나요?", said(HAPPY))
        self.assertEqual(got.ask, ["공고", "계층", "나이", "무주택 여부", "거주지", *MONEY])
        self.assertEqual(re.findall(r"^(\d)\. ", got.text, re.M), list("1234567"))

    def test_group_changes_what_is_needed(self):
        """rules.md의 `검토를 받고 고친 것`"""
        for group, needed in (
            ("청년", ["나이", "무주택 여부", "거주지", "혼인 여부"]),
            ("대학생", ["무주택 여부", "거주지", "혼인 여부"]),
            ("사회초년생", ["무주택 여부", "거주지", "혼인 여부"]),
            ("신혼부부", ["혼인신고일", "무주택 여부", "거주지"]),
            ("예비신혼부부", ["무주택 여부", "거주지"]),
            ("한부모가족", ["무주택 여부", "거주지", "자녀"]),
            ("고령자", ["나이", "무주택 여부", "거주지"]),
        ):
            self.assertEqual(
                self.ask("행복주택 3차 신청 가능한가요?", *HAPPY3, who=ME(group=group)),
                needed + MONEY,
                group,
            )
        for group, needed in (
            ("청년", ["나이", "무주택 여부", "혼인 여부"]),
            ("대학생", ["나이", "무주택 여부", "혼인 여부"]),
            ("신혼부부", ["나이", "무주택 여부", "혼인신고일"]),
        ):
            self.assertEqual(
                self.ask("청년안심주택 3차 신청 가능한가요?", *SAFE, who=ME(group=group)),
                needed + MONEY,
                group,
            )
        self.assertEqual(
            self.ask("청년안심주택 3차 신청 가능한가요?", *SAFE),
            ["계층", "나이", "무주택 여부", "혼인 여부", *MONEY],
        )  # 결혼했는지로 계층이 갈린다
        self.assertEqual(
            self.ask("행복주택 3차 신청 되나요?", *HAPPY3, who=ME(age="72세", marital="기혼")),
            ["무주택 여부", "거주지", *MONEY],
        )  # 고령자 부부에게 혼인신고일을 묻지 않는다

    def test_whose_home(self):
        """청년은 본인의 집만, 신혼부부는 세대의 집을 본다"""
        for who in (
            ME(group="청년"),
            ME(group="청년") + [("부모", "housing", "유주택")],
            ME(group="청년") + [("가구", "housing", "유주택")],
        ):
            got = go("신청할 수 있나요?", said(*HAPPY3, who=who))
            self.assertIn("무주택 여부", got.ask)
            self.assertIn("본인 이름으로 된 집이 있는지", got.text)
        got = go("신청할 수 있나요?", said(*NEWLY))
        self.assertIn("배우자와 주민등록등본에 함께 있는 가족까지 모두 집이 없는지", got.text)
        self.assertIn(
            "본인과 주민등록등본에",
            go("신청할 수 있나요?", said(*NEWLY, who=ME(group="한부모가족"))).text,
        )
        self.assertIn(
            "함께 사는 가족에게 집이 있는지", go("신청할 수 있나요?", said(*HAPPY3)).text
        )  # 계층을 모르면 둘 다 묻는다

    def test_already_impossible(self):
        for search, who in (
            (YOUTH, ME(housing="유주택")),
            (YOUTH, ME(marital="기혼")),
            (YOUTH, [("배우자", "age", "34세")]),
            (NEWLY, [("배우자", "housing", "유주택")]),
            (HAPPY3, ME(housing="유주택")),
        ):
            got = go("신청할 수 있나요?", said(*search, who=who))
            self.assertEqual((got.action, got.unknown), ("answer", []), who)
        self.assertEqual(
            go("신청할 수 있나요?", said(*YOUTH, who=[("부모", "housing", "유주택")])).action, "ask"
        )  # 부모의 집은 본인의 집이 아니다

    def test_complex_for_others(self):
        """말한 단지가 다른 계층만 뽑으면 더 물어도 답이 같다"""

        def ask(group, *targets):
            homes = HOMES + [
                {
                    "doc_id": "91",
                    "district": "노원구",
                    "address": "",
                    "complex_name": "서울공릉",
                    "target_group": t,
                }
                for t in targets
            ]
            return decide(
                "공릉에 넣을 수 있어요?",
                said(HAPPY, (1, "complex", "공릉"), who=ME(group=group)),
                Catalog(NOTICES, homes, [], TODAY),
            )

        got = ask("청년", "대학생", "대학생 (주거약자용)")
        self.assertEqual((got.action, got.unknown), ("answer", []))
        self.assertIn("임대조건 표에서 대학생, 대학생 (주거약자용)만 뽑습니다", got.notes[-1])
        for group, targets in (
            ("청년", ("대학생", "청년")),
            ("청년", ("대학생", "일반")),
            ("청년", ()),
            ("사회초년생", ("청년",)),
            ("신혼부부", ("신혼Ⅰ",)),
            ("산업단지 근로자", ("대학생", "산업단지 근로자(청년)")),
        ):
            self.assertEqual(ask(group, *targets).action, "ask", (group, targets))

    def test_notice_without_industrial_workers(self):
        """산업단지 근로자는 단지가 아니라 공고마다 뽑는다. 뽑지 않는 공고면 물어도 답이 같다. 표가 비었거나 읽을 수 없으면 묻는다"""

        def ask(
            *targets,
            group="산업단지 근로자",
            question="LH 행복주택에 산업단지 근로자로 넣으면 몇 순위예요?",
        ):
            homes = [h for h in HOMES if h["doc_id"] != "91"] + [
                {
                    "doc_id": "91",
                    "district": "노원구",
                    "address": "",
                    "complex_name": "서울공릉",
                    "target_group": t,
                }
                for t in targets
            ]
            return decide(
                question,
                said(
                    (1, "agency", "LH"),
                    (1, "category", "행복주택"),
                    (1, "announced", "2026-12"),
                    who=ME(group=group),
                ),
                Catalog(NOTICES, homes, [], TODAY),
            )

        got = ask("대학생", "청년", "신혼부부·한부모가족")
        self.assertEqual((got.action, got.doc_ids), ("answer", {1: ["91"]}))
        self.assertIn(
            "이 공고는 임대조건 표에서 대학생, 청년, 신혼부부·한부모가족만 뽑고 산업단지 근로자는 없습니다",
            got.notes[-1],
        )
        self.assertEqual(
            ask("대학생", "청년", question="산업단지 근로자인데 신청할 수 있나요?").action, "ask"
        )  # 다른 계층으로 넣을 수 있다
        for targets in (("청년", "산업단지 근로자"), ("청년", "일반"), ()):
            self.assertEqual(ask(*targets).action, "ask", targets)
        self.assertEqual(
            ask("대학생", group="청년").action, "ask"
        )  # 다른 계층은 말한 단지가 있을 때만 본다

    def test_homes_for_the_other_gender(self):
        """말한 곳의 집이 모두 다른 성별의 것이면 더 물어도 답이 같다"""

        def ask(who, place, *targets):
            homes = HOMES + [
                {
                    "doc_id": "86",
                    "district": "성북구",
                    "address": "서울특별시 성북구 솔샘로 8 (정릉동)",
                    "complex_name": "정릉집",
                    "housing_type": kind,
                    "target_group": target,
                }
                for target, kind in targets
            ]
            return decide(
                "거기로 넣어도 돼요?",
                said(*YOUTH, *place, who=who),
                Catalog(NOTICES, homes, [], TODAY),
            )

        men, women, both, short = (
            ("기숙사형 남성전용", ""),
            ("청년", "1인 (여성)"),
            ("청년", "1인"),
            ("청년 (셰어)", "32W(여)"),
        )
        dong, name, her = [(1, "region", "정릉동")], [(1, "complex", "정릉집")], ME(gender="여")
        for who, place, targets, sex in (
            (her, dong, (men, men), "남성"),
            (ME(gender="남"), name, (women,), "여성"),
            (ME(gender="남"), name, (short, ("셰어형(여)", "29W")), "여성"),
        ):
            got = ask(who, place, *targets)
            self.assertEqual(
                (got.action, got.unknown, got.notes[-1]),
                ("answer", [], f"말씀하신 곳의 집은 주택 목록에 모두 {sex}용으로 적혀 있습니다"),
            )
        for who, place, targets in (
            (her, dong, (men, women)),
            (her, dong, (men, short)),
            (ME(gender="남"), dong, (("주거급여수급자", "19"),)),
            (her, dong, (men, both)),
            (her, dong, ()),
            (her, [], (men,)),
            (ME(gender="남"), dong, (men,)),
            (ME(age="25세"), dong, (men,)),
            ([("자녀", "gender", "여")], dong, (men,)),
        ):
            self.assertEqual(ask(who, place, *targets).action, "ask", (who, place, targets))

    def test_two_notices_need_both(self):
        search = *HAPPY3, (2, "category", "미리내집"), (2, "round", "9차")
        got = self.ask("행복주택 3차랑 미리내집 9차 둘 다 신청할 수 있어요?", *search)
        self.assertEqual(got, ["계층", "나이", "무주택 여부", "거주지", "혼인신고일", *MONEY])

    def test_rank_only(self):
        facts = [("본인", "married_for", "5년"), ("자녀", "child_age", "4세")]
        self.assertEqual(
            go("저희는 몇 순위예요?", said(*NEWLY, who=facts)).action, "answer"
        )  # 집과 사는 곳은 순위를 가르지 않는다
        self.assertEqual(self.ask("저희는 몇 순위예요?", *NEWLY), ["혼인신고일", "자녀"])
        self.assertEqual(
            self.ask(
                "장기전세 몇 순위예요?", (1, "category", "장기전세주택"), who=ME(savings="있음")
            ),
            ["청약통장"],
        )  # 횟수를 말하지 않았다
        self.assertEqual(
            go(
                "장기전세 몇 순위예요?",
                said((1, "category", "장기전세주택"), who=ME(savings="24회")),
            ).action,
            "answer",
        )
        self.assertEqual(
            self.ask("몇 순위예요?", *SAFE, who=ME(group="신혼부부")), ["혼인신고일", "자녀"]
        )
        self.assertEqual(self.ask("몇 순위예요?", *HAPPY3), ["계층", "거주지"])

    def test_words_for_rank(self):
        for question in (
            "저는 몇 순위예요?",
            "순위가 어떻게 되나요?",
            "제가 1순위인가요?",
            "무슨 순위예요?",
            "제가 몇 순위가 되나요?",
            "몇 순위인지 알려 주세요",
            "저 1순위 되나요?",
            "저 1순위 맞나요?",
        ):
            self.assertEqual(self.ask(question, *YOUTH), ["소득"], question)
        self.assertEqual(
            self.ask("저 1순위 되나요?", *YOUTH, who=ME(rank="1순위")), ["소득"]
        )  # 물은 순위는 말한 소득이 아니다
        self.assertEqual(
            go(
                "1순위면 신청할 수 있나요? 몇 순위인지도요",
                said(*YOUTH, who=ME(age="29세", housing="무주택", marital="미혼", rank="1순위")),
            ).action,
            "answer",
        )
        for question in (
            "신청할 수 있는지랑 몇 순위인지 알려 주세요",
            "저도 되나요? 되면 몇 순위예요?",
            "신청이 가능한지, 몇 순위인지 궁금해요",
            "넣어도 되는지랑 몇 순위인지요",
        ):
            self.assertEqual(
                self.ask(question, *YOUTH), ["나이", "무주택 여부", "혼인 여부", *MONEY], question
            )

    def test_money_is_asked_with_the_rest(self):
        """소득과 자산은 어차피 되물을 때만 함께 묻는다. 둘만 빠졌거나 이미 말했거나 수급자면 묻지 않는다 (D-036)"""
        question, full = "저도 신청할 수 있어요?", dict(age="29세", marital="미혼")
        self.assertEqual(
            go(question, said(*YOUTH, who=ME(housing="무주택", **full))).action, "answer"
        )
        self.assertEqual(
            self.ask(question, *YOUTH, who=ME(income="월 2500000원", assets="100000000원", **full)),
            ["무주택 여부"],
        )
        self.assertEqual(
            self.ask(question, *YOUTH, who=ME(income="월 2500000원", **full)),
            ["무주택 여부", "자산"],
        )
        self.assertEqual(
            self.ask(question, *HAPPY3, who=ME(group="주거급여수급자")),
            ["나이", "무주택 여부", "거주지"],
        )
        for words in ("저는 몇 순위예요?", "1순위가 맞나요?"):
            self.assertNotIn("자산", self.ask(words, *YOUTH), words)  # 순위만 물었다
        self.assertEqual(
            self.ask(question, *YOUTH, who=ME(income="있음", **full)), ["무주택 여부", *MONEY]
        )  # 있다는 말만으로는 얼마인지 모른다
        later = go(
            question,
            said(*YOUTH, who=ME(housing="무주택", **full)),
            asked_fields=["무주택 여부", *MONEY],
            ask_count=1,
        )
        self.assertEqual(later.action, "answer")
        self.assertIn(
            "맞벌이면 두 분의 소득을 따로", go(question, said(*NEWLY, who=ME(marital="기혼"))).text
        )
        self.assertNotIn("맞벌이", go(question, said(*NEWLY, who=ME(group="한부모가족"))).text)
        self.assertEqual(
            self.ask(
                "소득이랑 자산은 기준 안 넘는 거 확인했어요. 저도 신청할 수 있나요?",
                *YOUTH,
                who=ME(**full),
            ),
            ["무주택 여부"],
        )
        for words in (
            "소득이랑 자산은 기준 안 넘는데 신청할 수 있나요?",
            "소득이랑 자산은 기준 이하예요. 신청할 수 있나요?",
            "생계급여를 받고 있어요. 신청할 수 있나요?",
            "차상위계층이고 신청할 수 있나요?",
        ):
            self.assertEqual(self.ask(words, *YOUTH, who=ME(**full)), ["무주택 여부"], words)
        for words in (
            "소득 기준이 안 넘는지도 봐 주세요. 신청할 수 있나요?",
            "차상위계층은 아니에요. 신청할 수 있나요?",
        ):
            self.assertEqual(
                self.ask(words, *YOUTH, who=ME(**full)), ["무주택 여부", *MONEY], words
            )
        mother = ME(group="한부모가족", housing="무주택") + [("본인", "children", "1명")]
        self.assertIn(
            "자녀", self.ask("아이 하나 키워요. 신청할 수 있나요?", *NEWLY, who=mother)
        )  # 아이가 있다는 말만으로는 6세 이하인지 모른다
        self.assertEqual(
            go("아이가 초등학교 3학년이에요. 신청할 수 있나요?", said(*NEWLY, who=mother)).action,
            "answer",
        )

        def income(*rows):
            return next(
                line
                for line in go(question, said(*HAPPY3, who=rows)).text.split("\n")
                if "한 달 소득" in line
            )[3:]

        self.assertEqual(
            income(("본인", "group", "대학생"), ("부모", "income", "월 5000000원")),
            "본인의 한 달 소득(세전)과 가구원 수",
        )  # 말한 것은 다시 묻지 않는다
        self.assertEqual(
            income(
                ("본인", "group", "청년"),
                ("본인", "head", "세대주"),
                ("본인", "household_size", "1명"),
            ),
            "본인의 한 달 소득(세전)",
        )
        student = said(*HAPPY3, who=[("본인", "group", "대학생"), ("본인", "group", "한부모가족")])
        self.assertNotIn("자녀", go(question, student).ask)  # 한부모 가정의 자녀다
        self.assertIn(
            "자녀가 태어난 때", go(question, said(*NEWLY, who=ME(group="한부모가족"))).text
        )

    def test_income(self):
        money = {"asked": ("소득·자산 기준과 계산",)}
        self.assertEqual(
            go(
                "자산 기준에 걸리나요?", said(*YOUTH, who=[("부모", "car", "있음")], **money)
            ).action,
            "answer",
        )
        self.assertEqual(self.ask("제가 소득 기준에 걸리나요?", *YOUTH, **money), ["소득"])
        self.assertEqual(
            self.ask(
                "월 250 버는데 신청할 수 있어요?", *YOUTH, who=ME(income="월 2500000원"), **money
            ),
            ["나이", "무주택 여부", "혼인 여부", "자산"],
        )  # 소득을 대고 자격을 물었다
        self.assertEqual(
            self.ask(
                "아버지 월급이 500인데 저는 몇 순위예요?",
                *YOUTH,
                who=[("부모", "income", "월 5000000원")],
            ),
            ["소득"],
        )  # 부모의 소득은 본인의 소득이 아니다
        self.assertIn("부모님의 한 달 소득", go("저는 몇 순위예요?", said(*YOUTH)).text)
        for group, words in (
            ("대학생", "본인과 부모님의 한 달 소득"),
            ("청년", "세대주이신지"),
            ("신혼부부", "함께 사는 가족을 합쳐서"),
        ):  # 08번 19·21·23쪽
            self.assertIn(
                words, go("소득 기준에 걸리나요?", said(*HAPPY3, who=ME(group=group), **money)).text
            )

    def test_only_counts(self):
        for question in (
            "태아도 세대구성원에 포함되나요?",
            "부모는 어떤 경우에 포함되나요?",
            "태아도 가구원 수에 들어가나요?",
            "조카도 자녀로 인정되나요?",
            "따로 사는 배우자도 세대구성원으로 보나요?",
            "저는 어머니랑 사는데 어머니도 포함되나요?",
            "3대가 같이 사는 가족만 넣을 수 있는 거죠? 저희는 셋뿐이라서요",
            "남편은 Ⅰ, 저는 Ⅱ에 하나씩 넣으려는데 괜찮죠?",
            "중복 신청 되나요?",
        ):
            self.assertTrue(only_counts(question), question)
            self.assertEqual(go(question, said(*YOUTH)).action, "answer")
        for question in (
            "저희도 신청 대상에 포함되나요?",
            "예비부부도 신청 대상에 포함되나요?",
            "부모님도 세대에 포함되나요? 그럼 저 신청할 수 있나요?",
            "저도 되나요?",
            "저 들어갈 수 있나요?",
            "저도 같이 포함되나요?",
            "저도 대상에 들어가나요?",
            "저도 혼자 사는 청년으로 인정되나요?",
            "들어가고 싶은데 조건이 맞을까요?",
            "무주택자만 신청할 수 있는데 저도 되나요?",
            "나이만 되면 신청할 수 있나요?",
            "둘 다 신청할 수 있나요?",
        ):
            self.assertFalse(only_counts(question), question)

    def test_one_rule_is_answered(self):
        """규칙 하나를 묻는 말에는 나머지 조건을 되묻지 않고, 열어 놓고 물으면 되묻는다 (D-034)"""
        for question in (
            "공대생이니까 2순위로 넣으면 되는 거 맞죠?",
            "동의서에 아빠 서명까지 받아야 하나요?",
            "한부모로 넣는 유형도 있어요?",
            "서울 사람만 넣을 수 있는 거죠?",
            "대학생 자격으로 넣을 수 있는 게 어느 쪽이에요?",
            "둘이 한 팀으로 신청해도 되나요?",
            "저는 수급자가 아니에요. 이래도 1순위로 신청이 돼요?",
            "저는 동의서를 안 내도 되나요?",
        ):
            self.assertEqual(go(question, said(*YOUTH)).action, "answer", question)
        for question in (
            "저도 신청할 수 있어요?",
            "저희도 되나요?",
            "3순위로 넣으려는데 가능할까요?",
            "신청 자격 되나요?",
            "1순위로 넣어도 되나요?",
            "저 같은 사람도 신청되나요?",
            "저는 몇 순위예요?",
            "스물아홉이고 넣어 보려고요",
            "29살인데 청년 매입임대 되나요?",
            "저도 해당되나요?",
            "저도 신청할 수 있는 건가요?",
            "제가 조건이 되나요?",
            "저 들어갈 수 있을까요?",
            "저 대상인가요?",
            "나도 됨?",
            "제가 지원해도 괜찮나요?",
        ):
            self.assertEqual(go(question, said(*YOUTH)).action, "ask", question)

    def test_am_i_the_one(self):
        """`저 되는 거 맞죠?`는 규칙이 아니라 묻는 사람이 되는지를 묻는다"""
        for question in (
            "청년으로 넣으면 저 되는 거 맞죠?",
            "이러면 저희 되는 거죠?",
            "저희도 되는 건가요?",
        ):
            self.assertEqual(go(question, said(*YOUTH)).action, "ask", question)
        for question in (
            "저는 서류 안 내도 되는 거 맞죠?",
            "저 이 서류만 내면 되는 거 맞죠?",
            "서류는 대리인이 내도 저 되는 거 맞죠?",
            "전입신고 안 해도 저 되는 거 맞죠?",
        ):
            self.assertEqual(go(question, said(*YOUTH)).action, "answer", question)

    def test_asking_for_the_limit(self):
        """기준 금액을 물으면 그 사람의 소득을 묻지 않는다"""
        money = {"asked": ("소득·자산 기준과 계산",)}
        for question in ("소득이 월 얼마까지면 돼요?", "소득이 얼마 이하여야 해요?"):
            self.assertEqual(go(question, said(*YOUTH, **money)).action, "answer", question)
        for question in (
            "제 소득이 기준에 걸려요?",
            "제 소득이 기준을 얼마 넘는지 봐 주세요",
            "제 월급이 기준에 맞나요? 보증금은 얼마까지 대출돼요?",
        ):
            self.assertEqual(self.ask(question, *YOUTH, **money), ["소득"], question)
        for question in (
            "퇴직금도 소득 기준에 들어가요?",
            "부모님 소득도 소득 기준에 들어가나요?",
        ):  # 누구에게나 같은 규칙이다
            self.assertEqual(go(question, said(*YOUTH, **money)).action, "answer", question)

    def test_already_applied(self):
        """이미 신청했다고 하면 접수를 시작하지 않은 공고로 답하지 않는다"""
        happy = [(1, "agency", "SH"), HAPPY]

        def ids(question):
            return [
                d
                for some in go(
                    question, said(*happy, intent="notice_content", asked=("일정",))
                ).doc_ids.values()
                for d in some
            ]

        for question in (
            "SH 행복주택 서류심사 대상자가 됐어요. 서류는 언제까지 내요?",
            "SH 행복주택 신청해 놨는데 결과는 언제 나와요?",
        ):
            self.assertEqual(ids(question), ["82", "81"], question)
        for question in (
            "SH 행복주택 접수는 언제예요?",
            "작년에 당첨됐어요. 이번 SH 행복주택 서류는 뭐예요?",
            "친구가 당첨됐어요. 저도 넣으려는데 SH 행복주택 서류는 뭐예요?",
            "SH 행복주택 보증금 얼마예요? 전세대출은 신청했어요",
            "미리내집 당첨됐는데 SH 행복주택도 넣을 수 있어요?",
            "SH 행복주택 당첨됐다면 계약은 언제예요?",
        ):
            self.assertEqual(ids(question), ["83"], question)

    def test_numbered_complex(self):
        """`번동3단지`는 이름이 `번동3`인 공고다. `3차`나 `13`에 걸리지 않는다"""
        some = Catalog(
            notices(
                [
                    (
                        "70",
                        "LH",
                        "행복주택",
                        "서울번동3 행복주택 예비입주자 모집",
                        "2026-08-19",
                        "2026-08-31",
                        "2026-09-02",
                    ),
                    (
                        "71",
                        "LH",
                        "행복주택",
                        "번동 3차 행복주택 예비입주자 모집",
                        "2026-08-19",
                        "2026-08-31",
                        "2026-09-02",
                    ),
                ]
            ),
            [],
            [],
            TODAY,
        )

        def found(name):
            return [d for d in some.notices if some.has_complex(d, name)]

        self.assertEqual(
            [found(n) for n in ("번동3단지", "번동 3단지", "번동13단지", "번동1단지", "3단지")],
            [["70"], ["70"], [], [], []],
        )

    def test_question_about_a_notice_is_not_unclear(self):
        self.assertEqual(
            go("단지를 바꾸면 되는 거죠?", said(*HAPPY3, intent="unclear")).action, "answer"
        )
        self.assertEqual(go("SH 행복주택 3차요", said(*HAPPY3, intent="unclear")).action, "ask")

    def test_who_applies(self):
        def who(question, *rows):
            return read_person(question, said(who=rows)["applicant"], TODAY)

        mother = (
            ("부모", "age", "74세"),
            ("부모", "residence", "인천"),
            ("본인", "residence", "서울"),
        )
        self.assertEqual(
            who("저는 서울 살고 74세 어머니가 신청하실 수 있을까요?", *mother).who, "부모"
        )
        self.assertEqual(
            who("아내 이름으로 신청 가능해요?", ("배우자", "age", "29세")).who, "배우자"
        )
        self.assertEqual(who("언니가 넣었다는데 저도 되나요?", ("기타", "age", "26세")).who, "본인")
        self.assertEqual(
            who("친구는 26살에 됐다는데 저도 될까요?", ("기타", "age", "26세")).said, set()
        )
        self.assertEqual(who("아이가 4살인데 되나요?", ("자녀", "age", "4세")).who, "본인")
        self.assertEqual(
            who("어머니가 1952년생인데 되나요?", ("부모", "age", "1952년생")).groups, {"고령자"}
        )
        for born, groups in (
            ("1961년생", {"고령자"}),
            ("1962년생", set()),
        ):  # 1962년생은 2027-01-01에 대부분 만 64세다
            self.assertEqual(who("되나요?", ("본인", "age", born)).groups, groups)
        for question in (
            "29형도 신청할 수 있어요?",
            "59A형이 신청 가능한가요?",
            "엄마가 신청해 보래서요. 저도 되나요?",
            "부모님이 지원해 주시는 돈이 있는데 되나요?",
            "누나가 접수 중인데 저도 되나요?",
            "아버지가 신청하라고 하셔서요",
            "엄마가 신청하는 게 아니라 제가 해요",
            "아이가 둘 있는데 신청 되나요?",
        ):
            self.assertEqual(who(question, ("본인", "age", "29세")).who, "본인", question)
        for question in (
            "어머니가 SH 행복주택 3차 넣을 수 있을까요?",
            "어머니가 이번 청년안심주택에 신청 가능한가요?",
            "74세 어머니 행복주택 신청해 드리려고요",
            "어머니가 71세이신데 SH 행복주택 3차에 넣어 드릴 수 있을까요?",
            "71세 어머니 신청해 드려도 되나요?",
        ):
            self.assertEqual(who(question, *mother).who, "부모", question)
        for question in (
            "작년에 어머니 신청해 드린 적이 있는데 이번에는 저도 신청할 수 있나요?",
            "어머니는 LH에 넣어 드린 상태예요. 저는 신청할 수 있나요?",
            "아버지 청약 신청해 드린 뒤에 제 것도 넣을 수 있나요?",
            "작년에 어머니 신청해 드리고 이번에는 제가 신청하려고 하는데 되나요?",
            "지난번에 할머니 청약 신청해 드려서 됐는데 저도 신청할 수 있나요?",
        ):  # 이미 끝난 일이다
            self.assertEqual(who(question, ("본인", "age", "29세")).who, "본인", question)
        for question in (
            "어머니 신청해 드린다고 하면 되나요?",
            "작년에 떨어져서 이번에는 어머니 신청해 드리고 싶어요",
            "작년에 어머니 신청해 드리고 떨어졌는데 이번에도 어머니 신청해 드리려고요",
        ):
            self.assertEqual(who(question, *mother).who, "부모", question)
        self.assertEqual(
            who("되나요?", ("부모", "group", "고령자"), ("본인", "residence", "서울")).who, "부모"
        )
        self.assertNotIn(
            "거주지",
            who("되나요?", ("부모", "group", "고령자"), ("본인", "residence", "서울")).said,
        )
        self.assertEqual(
            who("되나요?", ("부모", "group", "고령자"), ("본인", "group", "청년")).groups, {"청년"}
        )
        self.assertEqual(
            who("되나요?", ("부모", "age", "74세"), ("본인", "age", "41세")).who, "본인"
        )
        self.assertEqual(
            who("되나요?", ("부모", "age", "74세"), ("본인", "residence", "서울")).who, "본인"
        )  # 자기 이야기를 했으면 본인이 신청하는 것이다
        got = go(
            "대학생인 우리 애가 넣을 거예요. 되나요?",
            said(*YOUTH, who=[("자녀", "group", "대학생"), ("본인", "housing", "유주택")]),
        )
        self.assertEqual(got.ask, ["무주택 여부", "혼인 여부", *MONEY])
        self.assertIn("자녀분 이름으로 된 집", got.text)
        self.assertIn("자녀분 기준으로", got.text)

    def test_marriage(self):
        def who(*rows):
            return read_person("되나요?", said(who=rows)["applicant"], TODAY)

        self.assertTrue(who(("배우자", "age", "34세")).married)  # 배우자를 말했으면 결혼한 것이다
        self.assertFalse(who(("배우자", "age", "34세"), ("본인", "group", "예비신혼부부")).married)
        self.assertFalse(
            who(("자녀", "marital", "기혼"), ("본인", "age", "67세")).married
        )  # 자녀가 결혼한 것은 본인의 혼인이 아니다
        self.assertEqual(who(("본인", "age", "65세")).groups, {"고령자"})
        self.assertEqual(who(("본인", "age", "64세")).groups, set())
        self.assertIn(
            "결혼할 예정이 있으신지",
            go(
                "미리내집 신청할 수 있나요?",
                said((1, "category", "미리내집"), who=ME(marital="미혼")),
            ).text,
        )

    def test_closed_notice_is_said_first(self):
        self.assertIn("접수가 끝난 공고라", go("신청할 수 있나요?", said(*NEWLY)).text)
        self.assertNotIn("접수가 끝난 공고라", go("신청할 수 있나요?", said(*YOUTH)).text)
        self.assertIn(
            "접수를 앞둔 것은 없습니다", go("신혼 매입임대 신청할 수 있나요?", said(NEWLY[1])).text
        )


class OtherIntentTest(unittest.TestCase):
    def test_find(self):
        find = {"intent": "find_notices", "asked": ()}
        self.assertEqual(
            go("청년인데 넣을 만한 거 있어요?", said(HAPPY, who=ME(group="청년"), **find)).ask,
            ["지역"],
        )
        self.assertEqual(
            go(
                "청년인데 서울가좌에 뭐 있어요?",
                said((1, "complex", "서울가좌"), who=ME(group="청년"), **find),
            ).action,
            "answer",
        )  # 단지를 말하면 지역도 말한 것이다
        got = go(
            "강남구에 월세 30 밑으로 뭐 있어요?",
            said((1, "region", "강남구"), (1, "rent_max", "300000원"), **find),
        )
        self.assertEqual(got.ask, ["계층"])
        self.assertIn("맞는 공고는 7개", got.text)
        got = go("강남구 신혼 매입임대 있어요?", said((1, "region", "강남구"), NEWLY[1], **find))
        self.assertEqual((got.action, got.doc_ids[1]), ("answer", ["89", "88"]))
        inside = go(
            "안심주택 26년 3차에서 강남구 집은 어디예요?",
            said(*SAFE, (1, "region", "강남구"), **find),
        )
        self.assertEqual(
            (inside.action, inside.focus), ("answer", ["80"])
        )  # 정해진 공고 안에서 집을 찾는 것이라 계층을 묻지 않는다
        recent = go(
            "새로 나온 안심주택 강남구 집은 어디예요?",
            said(SAFE[0], (1, "round", "최근"), (1, "region", "강남구"), **find),
        )
        self.assertEqual(
            (recent.action, recent.focus), ("answer", ["80"])
        )  # 안심주택은 회차만 바꿔 되풀이하는 공고라 계층을 물어도 좁혀지지 않는다
        self.assertEqual(
            go("지금 접수 중인 거", said((1, "status", "접수 중"), **find)).action, "no_notice"
        )

    def test_homes_inside_a_repeated_notice(self):
        """회차만 바꿔 되풀이한 공고에서 집을 물으면 계층이 아니라 회차를 정한다. 공고를 찾거나 계층을 말했으면 전처럼 한다"""

        def ask(question, who=(), day=TODAY):
            return go(
                question,
                said(
                    *HAPPY3[:2], (1, "region", "강남구"), intent="find_notices", asked=(), who=who
                ),
                day,
            )

        got = ask("SH 행복주택으로 강남구에 나온 단지 이름이 뭐예요?")
        self.assertEqual(
            (got.intent, got.action, got.focus), ("notice_content", "answer", ["83"])
        )  # 접수가 남은 하나로 보고 그렇게 적는다 (D-026)
        self.assertIn("SH 2026년 3차", got.notes[0])
        self.assertEqual(
            ask("SH 행복주택으로 강남구에 나온 단지 이름이 뭐예요?", day=date(2027, 2, 1)).ask,
            ["공고"],
        )  # 모두 끝났으면 회차를 묻는다
        for question in (
            "강남구에 SH 행복주택 공고 있어요?",
            "강남구에 SH 행복주택 집 있으면 찾아 주세요",
            "지금까지 강남구에 나온 SH 행복주택 단지 다 알려 주세요",
            "강남구에 SH 행복주택 나온 거 있어요?",
            "강남구에 지금 신청할 수 있는 SH 행복주택 단지 있어요?",
        ):
            self.assertEqual(
                (ask(question).intent, ask(question).ask), ("find_notices", ["계층"]), question
            )
        self.assertEqual(
            ask("SH 행복주택으로 강남구에 나온 집 있어요?", ME(group="청년")).intent, "find_notices"
        )
        self.assertEqual(
            go(
                "행복주택 강남구 집 있어요?",
                said(
                    HAPPY,
                    (1, "region", "강남구"),
                    (1, "agency", "LH"),
                    intent="find_notices",
                    asked=(),
                ),
            ).intent,
            "find_notices",
        )  # 회차가 없는 공고다

    def test_kind_that_is_only_mentioned(self):
        """옮겨 갈 곳으로 이름만 부른 유형의 회차는 묻지 않고 그렇게 알린다. 그 유형을 물었거나 신청 자격을 물으면 묻는다"""

        def ask(question, first="행복주택 3차", second="신혼 매입임대", **more):
            search = said(*HAPPY3, (2, "category", "신혼·신생아 매입임대Ⅰ"), **{**CONTENT, **more})
            for r in search["search"]:
                r["source_text"] = first if r["notice"] == 1 else second
            return go(question, search)

        got = ask("SH 행복주택 3차에 들어가 살다가 신혼 매입임대로 옮길 수 있나요?")
        self.assertEqual((got.action, got.doc_ids), ("answer", {1: ["83"]}))
        self.assertIn(
            "`신혼·신생아 매입임대Ⅰ`은(는) 어느 공고인지 정해지지 않아", "".join(got.notes)
        )
        for question in (
            "SH 행복주택 3차 떨어졌는데 신혼 매입임대 접수는 언제예요?",
            "SH 행복주택 3차는 언제고 신혼 매입임대는 언제예요?",
            "SH 행복주택 3차 보증금이요. 그리고 신혼 매입임대도 알려 주세요",
            "SH 행복주택 3차에 사는데 신혼 매입임대로 옮기고 싶어요. 접수는 언제예요?",
            "SH 행복주택 3차에 살다가 신혼 매입임대로 이사하려면 보증금이 얼마예요?",
            "SH 행복주택 3차랑 신혼 매입임대 보증금 알려 주세요",
            "SH 행복주택 3차하고 신혼 매입임대 보증금은요?",
            "SH 행복주택 3차, 신혼 매입임대 보증금요",
        ):
            self.assertEqual(ask(question).ask, ["공고"], question)
        self.assertIn(
            "공고",
            ask(
                "SH 행복주택 3차에 살다가 신혼 매입임대 신청할 수 있나요?",
                intent="eligibility",
                asked=("신청 자격과 예외",),
            ).ask,
        )

    def test_month_without_year(self):
        """`11월에 나온`은 그 달의 공고만 남긴다. 두 해에 있으면 묻는다"""

        def month(value, rows=()):
            return go(
                "가좌 행복주택 보증금",
                said((1, "complex", "서울가좌"), (1, "announced", value), **CONTENT),
                more=dict(rows),
            )

        self.assertEqual(month("11월").doc_ids, {1: ["85"]})
        self.assertEqual(month("5월").doc_ids, {1: ["84"]})
        older = replace(NOTICES["85"], doc_id="95", announced=date(2025, 11, 20))
        self.assertEqual(month("11월", {"95": older}).ask, ["공고"])

    def test_find_uses_the_group(self):
        def find(group):
            return go(
                "강남구에 뭐 있어요?",
                said(
                    (1, "region", "강남구"),
                    (1, "rent_max", "300000원"),
                    intent="find_notices",
                    asked=(),
                    who=ME(group=group),
                ),
            )

        self.assertEqual(find("청년").doc_ids[1], ["86", "80", "83", "82"])
        self.assertEqual(find("신혼부부").doc_ids[1], ["80", "83", "87", "82", "89", "88"])
        self.assertIn("월 임대료는 아직 맞춰 보지 않았습니다", find("청년").notes[1])
        self.assertEqual(find("고령자").doc_ids[1], ["83", "82"])
        self.assertNotIn("87", find("한부모가족").doc_ids[1])
        both = go(
            "강남구에 뭐 있어요?",
            said(
                (1, "region", "강남구"),
                intent="find_notices",
                asked=(),
                who=ME(group="청년", marital="기혼"),
            ),
        )
        self.assertNotIn("86", both.doc_ids[1])  # 결혼했으면 청년 매입임대에 신청할 수 없다
        got = go(
            "청년인데 강남구 신혼 매입임대 있어요?",
            said(
                (1, "region", "강남구"),
                NEWLY[1],
                intent="find_notices",
                asked=(),
                who=ME(group="청년"),
            ),
        )
        self.assertEqual(got.doc_ids[1], ["89", "88"])
        self.assertIn("신청할 수 있는 유형인지는", got.notes[1])

    def test_find_in_unknown_region(self):
        got = go(
            "청년인데 수원에 행복주택 있어요?",
            said(
                HAPPY, (1, "region", "수원"), intent="find_notices", asked=(), who=ME(group="청년")
            ),
        )
        self.assertEqual(got.action, "no_notice")
        self.assertIn("`수원 행복주택`에 맞는 공고가 없습니다", got.text)
        got = go(
            "수원에 지금 접수 중인 행복주택 있어요?",
            said(
                HAPPY,
                (1, "region", "수원"),
                (1, "status", "접수 중"),
                intent="find_notices",
                asked=(),
                who=ME(group="청년"),
            ),
        )
        self.assertIn("`수원`은 공고 이름과 주택 목록에서 찾지 못했습니다", got.text)
        self.assertNotIn("이런 공고가 있습니다", got.text)  # 다른 지역의 공고를 보이지 않는다
        got = go(
            "신혼부부인데 강남구에 접수 중인 매입임대",
            said(
                (1, "category", "매입임대"),
                (1, "region", "강남구"),
                (1, "status", "접수 중"),
                intent="find_notices",
                asked=(),
                who=ME(group="신혼부부"),
            ),
        )
        self.assertIn("이런 공고가 있습니다", got.text)
        self.assertNotIn("청년 매입임대", got.text)
        self.assertIn("확인하지 못했습니다", got.text)  # 주택 목록이 없는 공고는 모른다고 한다

    def test_compare(self):
        compare = {"intent": "compare_notices"}
        self.assertEqual(
            go(
                "SH 행복주택 3차랑 뭐가 달라요?",
                said(*HAPPY3, asked=("공고 사이의 비교",), **compare),
            ).ask,
            ["견줄 공고", "견줄 항목"],
        )
        rent = {"asked": ("보증금과 임대료", "공고 사이의 비교"), **compare}
        got = go("SH 행복주택 중에 어느 회차가 싸요?", said(*HAPPY3[:2], **rent))
        self.assertEqual(
            (got.action, got.doc_ids[1]), ("answer", ["83", "82", "81"])
        )  # 끝난 회차도 견준다
        got = go(
            "SH 2026년 행복주택 중에 어느 회차가 싸요?",
            said(*HAPPY3[:2], (1, "announced", "2026"), **rent),
        )
        self.assertEqual((got.action, got.doc_ids[1]), ("answer", ["83", "82"]))
        got = go(
            "3차랑 서울가좌 중에 어디가 싸요?", said(*HAPPY3, (2, "complex", "서울가좌"), **rent)
        )
        self.assertEqual((got.action, got.doc_ids), ("answer", {1: ["83"], 2: ["85", "84"]}))
        self.assertIn("서울가좌,휘경", got.notes[0])
        got = go(
            "SH 행복주택 3차랑 5차 보증금",
            said(*HAPPY3, (2, "category", "행복주택"), (2, "round", "5차"), **rent),
        )
        self.assertEqual(got.action, "no_notice")  # 하나만 있으면 견줄 수 없다고 알린다
        self.assertIn("`행복주택 5차`", got.text)
        self.assertIn("함께 말씀하신 공고는 찾았습니다: SH 2026년 3차", got.text)

    def test_no_question(self):
        got = go("3순위요", said(intent="unclear", asked=(), who=ME(rank="3순위")))
        self.assertEqual((got.ask, got.focus), (["궁금한 것"], []))
        self.assertIn("(3순위)", got.text)
        kids = said(
            intent="unclear",
            asked=(),
            who=[("본인", "children", "애는 다섯 살 하나"), ("자녀", "child_age", "다섯 살")],
        )
        self.assertIn(
            "(애는 다섯 살 하나)", go("애는 다섯 살 하나", kids).text
        )  # 같은 말을 두 번 적지 않는다
        self.assertIn("어느 공고의 무엇이", got.text)
        got = go("SH 행복주택 3차요", said(*HAPPY3, intent="unclear", asked=()))
        self.assertIn("이 공고의 무엇이", got.text)  # 이미 말한 공고를 또 묻지 않는다
        self.assertEqual(go("감사합니다", said(intent="unclear", asked=())).action, "chat")


class TurnTest(unittest.TestCase):
    def test_person_is_asked_once(self):
        question, first = "신청할 수 있나요?", said(*YOUTH)
        got = go(question, first)
        self.assertEqual(
            (got.ask_count, got.asked_fields), (1, ["나이", "무주택 여부", "혼인 여부", *MONEY])
        )
        later = go(
            question,
            said(*YOUTH, who=ME(age="29세")),
            asked_fields=got.asked_fields,
            ask_count=got.ask_count,
        )
        self.assertEqual(
            (later.action, later.unknown), ("answer", ["무주택 여부", "혼인 여부", *MONEY])
        )
        self.assertEqual(later.ask_count, 0)  # 답했으면 다음 물음은 새로 센다

    def test_at_most_twice(self):
        question, state = "행복주택 보증금 얼마예요?", {}
        for count in (1, 2):
            got = go(question, said(HAPPY, **CONTENT), **state)
            self.assertEqual((got.action, got.ask_count), ("ask", count))
            state = {"asked_fields": got.asked_fields, "ask_count": got.ask_count}
        got = go(question, said(HAPPY, **CONTENT), **state)
        self.assertEqual(
            (got.action, got.unknown, got.doc_ids), ("answer", ["공고"], {1: ["83", "91"]})
        )  # 신청할 수 있는 것부터 나눠 답한다
        self.assertIn("6개 가운데 2개를 나눠", got.notes[0])
        got = go("신혼 매입임대 신청할 수 있나요?", said(NEWLY[1]), ask_count=2)
        self.assertIn("접수가 끝난 공고라", got.notes[-1])
        self.assertIn("맞는 공고 3개를 나눠", got.notes[-2])
        self.assertEqual(
            go(
                "3순위요", said(intent="unclear", asked=(), who=ME(rank="3순위")), ask_count=2
            ).action,
            "chat",
        )

    def test_what_the_state_needs(self):
        """이어지는 대화에 넘길 것: 정해진 공고, 고르라고 보인 공고, 신청하는 사람"""
        got = go("신청할 수 있나요?", said(*YOUTH, who=ME(age="29세")))
        self.assertEqual(
            (got.focus, got.shown, got.who, got.intent), (["86"], [], "본인", "eligibility")
        )
        got = go("행복주택 보증금?", said(HAPPY, **CONTENT))
        self.assertEqual(
            (got.focus, got.shown), ([], ["83", "91"])
        )  # 고르는 중이면 정해진 것은 비워 둔다
        self.assertEqual(
            [d for d in got.shown if NOTICES[d].name in got.text], got.shown
        )  # 보인 것만, 보인 차례대로 적는다

    def test_one_point_needs_nothing_else(self):
        """나이나 집 하나만 물었으면 나머지를 묻지 않는다. 순위를 물었으면 묻는다"""
        who = [("부모", "age", "68세"), ("부모", "group", "고령자")]
        self.assertEqual(
            go("어머니 나이면 고령자로 되나요?", said(*HAPPY3, who=who)).action, "answer"
        )
        self.assertEqual(
            go(
                "제 집 때문에 딸이 떨어지는 건 아니죠?",
                said(*YOUTH, who=[("본인", "housing", "유주택"), ("자녀", "group", "대학생")]),
            ).action,
            "answer",
        )
        self.assertEqual(
            go("제 집 때문에 몇 순위예요?", said(*YOUTH, who=ME(housing="무주택"))).ask, ["소득"]
        )

    def test_one_point_that_is_not_known(self):
        """물은 그 하나를 말하지 않았으면 그것만 묻는다. `3차면`, `행복주택이면`은 기준을 물은 것이 아니다"""
        self.assertEqual(go("제 나이면 신청할 수 있나요?", said(*HAPPY3)).ask, ["나이"])
        self.assertEqual(go("제 소득이면 신청할 수 있나요?", said(*HAPPY3)).ask, ["소득"])
        self.assertEqual(
            go("제 나이면 신청할 수 있나요?", said(*HAPPY3, who=ME(age="29세"))).action, "answer"
        )
        for question in (
            "SH 행복주택 3차면 저도 신청할 수 있나요?",
            "SH 행복주택이면 저도 넣을 수 있어요?",
        ):
            self.assertEqual(
                go(question, said(*HAPPY3)).ask,
                ["계층", "나이", "무주택 여부", "거주지", *MONEY],
                question,
            )

    def test_told_to_apply(self):
        self.assertEqual(
            go(
                "엄마가 넣어 보라는데 SH 청년 매입임대 2차 되나요?",
                said(*YOUTH, who=ME(age="29세")),
            ).who,
            "본인",
        )
        self.assertEqual(go("엄마가 넣어도 되나요?", said(*HAPPY3)).who, "부모")

    def test_couple_income(self):
        """부부가 함께 심사받는 유형에서 내 소득만 말하고 걸리는지 물으면 배우자의 소득과 가구원 수를 묻는다"""
        limit = {"asked": ("소득·자산 기준과 계산",)}
        future = [(1, "category", "미리내집")]

        def ask(who, question="소득에서 걸릴까요?"):
            return go(question, said(*future, who=who, **limit)).ask

        self.assertEqual(ask([("본인", "income", "월 7000000원")]), ["배우자의 소득", "가구원 수"])
        self.assertEqual(
            ask([("본인", "income", "월 7000000원"), ("배우자", "income", "없음")]), []
        )
        self.assertEqual(
            ask([("가구", "income", "월 7000000원")], "둘이 합쳐 700인데 소득에서 걸릴까요?"), []
        )
        self.assertEqual(
            ask(
                [("가구", "income", "월 7000000원")], "우리 집 소득이 700인데 소득 기준에 들어가요?"
            ),
            ["가구원 수", "맞벌이 여부"],
        )  # 둘에 따라 견줄 금액이 다르다
        self.assertEqual(
            ask(
                [("가구", "income", "월 7000000원"), ("가구", "household_size", "4명")],
                "우리 집 소득이 700인데 걸릴까요?",
            ),
            ["맞벌이 여부"],
        )
        for question in (
            "저만 벌어서 700인데 걸릴까요?",
            "아내가 전업주부고 700인데 걸릴까요?",
            "이혼하고 혼자 키우는데 700이면 걸릴까요?",
            "3인 가구 기준은 얼마예요? 우리 집은 700이에요",
        ):
            self.assertEqual(ask([("가구", "income", "월 7000000원")], question), [], question)
        self.assertEqual(
            ask([("본인", "assets", "700000000원"), ("본인", "children", "1명")]), ["자녀"]
        )  # 아이가 태어난 때로 한도가 오른다
        self.assertEqual(
            ask([("본인", "assets", "700000000원"), ("자녀", "child_age", "2024-02")]), []
        )
        self.assertEqual(ask([("본인", "assets", "700000000원")]), [])
        self.assertEqual(
            go("소득에서 걸릴까요?", said(*YOUTH, who=ME(income="월 2000000원"), **limit)).ask, []
        )  # 청년은 본인의 소득만 본다

    def test_long_married(self):
        """혼인 7년이 넘으면 아이로 가른다"""
        for since, ask in (
            ("9년", ["무주택 여부", "자녀"]),
            ("2015-03-01", ["무주택 여부", "자녀"]),
            ("2023-03", ["무주택 여부"]),
            ("5년", ["무주택 여부"]),
        ):
            self.assertEqual(
                go("신청할 수 있을까요?", said(*NEWLY, who=ME(married_for=since))).ask,
                ask + MONEY,
                since,
            )

    def test_region_is_asked_once(self):
        """지역이 상관없다고 하면 다시 묻지 않고 지금 넣을 수 있는 공고를 보인다. 빈 글을 내지 않는다"""
        find = said(intent="find_notices", asked=(), who=ME(group="청년"))
        first = go("청년인데 넣을 만한 공고 있어요?", find)
        self.assertEqual(first.ask, ["지역"])
        again = go("지역은 상관없어요", find, asked_fields=first.asked_fields, ask_count=1)
        self.assertEqual((again.action, again.shown), ("answer", ["86", "80", "83", "91", "92"]))
        self.assertIn("접수가 끝나지 않은 공고부터", again.notes[0])

    def test_compared_focus_is_per_notice(self):
        rows = said(
            (1, "complex", "휘경"),
            (2, "complex", "공릉"),
            intent="compare_notices",
            asked=("보증금과 임대료",),
        )
        self.assertEqual(go("견주면요?", rows, focus=["85"]).doc_ids, {1: ["85"], 2: ["91"]})

    def test_notice_from_before(self):
        """앞에서 정해진 공고는 조건과 어긋나지 않을 때만 쓴다"""
        for focus, ids in ((["83"], ["83"]), (["91"], ["91"]), (["87"], None)):
            got = go("행복주택 보증금?", said(HAPPY, **CONTENT), focus=focus)
            self.assertEqual(
                (got.action, got.doc_ids[1]) if ids else got.action,
                ("answer", ids) if ids else "ask",
            )
        got = go(
            "다른 행복주택은 없어요?",
            said(HAPPY, intent="find_notices", asked=()),
            focus=["83", "91"],
        )
        self.assertEqual(
            (got.intent, len(got.doc_ids[1])), ("find_notices", 6)
        )  # 찾아 달라고 하면 앞에서 보인 것에 갇히지 않는다
        self.assertEqual(go("몇 순위예요?", said(*YOUTH), who="부모").who, "부모")

    def test_broken_state_is_a_new_talk(self):
        for fields, count in (([None, 3, "나이"], "두 번"), (None, None), ("나이", -1)):
            got = go("신청할 수 있나요?", said(*YOUTH), asked_fields=fields, ask_count=count)
            self.assertEqual((got.action, got.ask_count), ("ask", 1))


class TextTest(unittest.TestCase):
    def test_every_field_is_in_the_text(self):
        """물었다고 적은 항목은 모두 글에 있다"""
        words = {
            "공고": "어느 공고인지",
            "나이": "나이",
            "계층": "해당하시는지(",
            "무주택 여부": "집이",
            "거주지": "사시는 곳",
            "혼인 여부": "결혼하셨",
            "혼인신고일": "혼인신고를 한",
            "자녀": "자녀의",
            "소득": "소득(세전",
            "청약통장": "청약통장",
            "자산": "총자산(",
        }
        for kind in NEEDS:
            for question in ("신청할 수 있나요?", "몇 순위예요?"):
                got = go(question, said((1, "category", kind), (1, "agency", "SH")))
                for name in got.ask:
                    self.assertIn(words[name], got.text, (kind, question))

    def test_dates_and_josa(self):
        self.assertEqual(
            [
                span(a, b)
                for a, b in (
                    ("2026-12-14", "2026-12-14"),
                    ("2026-12-14", "2026-12-15"),
                    ("2026-08-31", "2026-09-02"),
                    ("2026-12-30", "2027-01-02"),
                )
            ],
            [
                "2026년 12월 14일",
                "2026년 12월 14~15일",
                "2026년 8월 31일~9월 2일",
                "2026년 12월 30일~2027년 1월 2일",
            ],
        )
        self.assertEqual(
            [josa(w, "은", "는") for w in ("수원", "마포", "S1BL")], ["은", "는", "은(는)"]
        )

    def test_words_in_order(self):
        got = go(
            "작년에 나온 강남구 SH 행복주택",
            said(
                (1, "announced", "작년"),
                (1, "region", "강남구"),
                HAPPY,
                (1, "agency", "SH"),
                (1, "round", "이전"),
                (1, "status", "접수 중"),
                **CONTENT,
            ),
        )
        self.assertIn("`SH 강남구 행복주택 작년(2026년) 지난 회차 접수 중`", got.text)

    def test_not_chosen_yet(self):
        """`당첨됐는지`, `당첨됐을 때`는 아직 신청한 사람의 말이 아니다. 끝난 회차로 답하지 않는다"""
        happy = said((1, "agency", "SH"), HAPPY, (1, "round", "3차"), **CONTENT)
        self.assertEqual(
            go("SH 행복주택 3차 당첨됐는데 계약은 언제예요?", happy).doc_ids[1], ["81"]
        )
        for question in (
            "SH 행복주택 3차 당첨됐는지 언제 알아요?",
            "SH 행복주택 3차 당첨되었을 때 계약금은요?",
            "SH 행복주택 3차 당첨됐다 치고 계약금은요?",
        ):
            self.assertEqual(go(question, happy).doc_ids[1], ["83"], question)

    def test_left_out_by_name(self):
        """`한옥 말고`는 그 공고를 빼 달라는 말이다"""
        rows = [
            (
                "70",
                "SH",
                "미리내집",
                "2026년 1차 일반주택형 미리내집 입주자 모집",
                "2026-12-20",
                "2027-01-20",
                "2027-01-22",
            ),
            (
                "71",
                "SH",
                "미리내집",
                "2026년 일반주택형 미리내집(공공한옥) 입주자 모집",
                "2026-12-20",
                "2027-01-20",
                "2027-01-22",
            ),
        ]

        def ask(question):
            return go(
                question,
                said((1, "category", "일반주택형 미리내집"), **CONTENT),
                more=notices(rows),
            ).doc_ids[1]

        self.assertEqual(ask("한옥으로 된 일반주택형 미리내집 보증금 얼마예요?"), ["71"])
        for question in (
            "일반주택형 미리내집 한옥 말고 보증금 얼마예요?",
            "한옥 아닌 일반주택형 미리내집 보증금 얼마예요?",
            "일반주택형 미리내집 한옥은 빼고 보증금이요",
        ):
            self.assertEqual(ask(question), ["70"], question)


if __name__ == "__main__":
    unittest.main()
