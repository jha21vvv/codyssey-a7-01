"""MCP와 화면이 함께 쓰는 층의 작은 시험. 지어낸 공고와 가짜 LLM으로 본다. 떼어 둔 공고는 막히는지만 보고 내용은 열지 않는다"""

import contextlib
import io
import json
import sys
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "tests")]
from test_conversation import HOMES, ONE_EACH, SH2, STEPS, FakeSearcher, first, later, written  # noqa: E402
from test_understand import FakeClient  # noqa: E402

from notice_rag import service as module  # noqa: E402
from notice_rag.lookup import UP  # noqa: E402
from notice_rag.memory import empty  # noqa: E402
from notice_rag.notices import Catalog  # noqa: E402
from notice_rag.service import (  # noqa: E402
    QUESTION_LIMIT,
    Service,
    blocked,
    forget,
    home_summary,
    page_texts,
    pdf_path,
)

DAY = date(2027, 1, 1)
FINAL = json.loads((ROOT / "eval" / "final_notices.json").read_text(encoding="utf-8"))
HELD = {*FINAL["final"].values(), *FINAL["held_out_with_them"]}


def fake(*answers, client=None, held=()):
    """지어낸 공고 넷(92~96)을 든 Service. held의 공고는 막은 것으로 친다."""
    with patch.object(module, "held_out", lambda: frozenset(held)):
        return Service(
            client or FakeClient(*answers),
            Catalog(ONE_EACH, [dict(h) for h in HOMES], [dict(s) for s in STEPS], DAY),
            FakeSearcher(),
            DAY,
        )


class BlockTest(unittest.TestCase):
    def test_same_list_as_the_evaluation(self):
        self.assertEqual((blocked(), len(HELD)), (HELD, 13))

    def test_every_way_is_closed(self):
        """떼어 둔 공고는 글도 PDF도 나오지 않는다. 번호를 다르게 적어도 같다"""
        real = Service(None, Catalog(as_of=DAY), None, DAY)
        for d in HELD:
            self.assertIsNone(pdf_path(d))
            for name in (d, d.lstrip("0"), f" {d} ", int(d)):
                got = real.source(name, 10)
                self.assertEqual((got["found"], got["text"]), (False, ""))
        for one in (
            real.find(),
            real.find(region="강남구"),
            real.find(deposit_max=10**9),
            real.find(category="행복주택", group="청년"),
        ):
            for card in one["notices"] + one["unchecked"]:
                if card["doc_id"] in HELD:
                    self.assertIsNone(card["homes"])
                    self.assertIn("떼어 둔 공고", card["note"])
                    self.assertEqual(card["url"], "")
        for name, table in vars(
            real.catalog
        ).items():  # 값은 아예 들고 있지 않다. 표가 더 생겨도 같다
            if name != "notices" and isinstance(table, dict):
                self.assertFalse(any(table.get(d) for d in HELD), name)
        self.assertTrue(
            all(real.catalog.period(d) for d in HELD)
        )  # 접수 기간은 공고 목록에 있어 표가 없어도 안다

    def test_place_of_a_held_notice_is_not_told(self):
        """막은 93번에만 있는 `나단지`와 중랑구로는 93번이 골라지지 않는다. 어디의 집인지도 공고의 내용이다"""
        with patch.object(module, "held_out", lambda: frozenset({"93"})):
            for row in (("region", "중랑구"), ("complex", "나단지")):
                for intent, asked in (
                    ("find_notices", ()),
                    ("notice_content", ("보증금과 임대료",)),
                    ("eligibility", ()),
                ):
                    service = fake(
                        first((1, *row, row[1]), intent=intent, asked=asked), written(), held={"93"}
                    )
                    seen = service.ask(f"{row[1]} 공고 알려 주세요")
                    other = fake(
                        first((1, *row, row[1]), intent=intent, asked=asked), written(), held={"93"}
                    )
                    other.catalog.supply["93"] = []
                    self.assertEqual(seen, other.ask(f"{row[1]} 공고 알려 주세요"))
                    self.assertNotEqual(
                        (seen["action"], seen["state"]["focus_doc_ids"]), ("held", ["93"])
                    )

    def test_mixed_question_tells_what_was_left_out(self):
        with patch.object(module, "held_out", lambda: frozenset({"93"})):
            got = fake(
                first(
                    *(
                        (n, f, v, v)
                        for n, r in ((1, "2차"), (2, "3차"))
                        for f, v in (("agency", "SH"), ("category", "행복주택"), ("round", r))
                    ),
                    asked=("공급 호수",),
                ),
                written(),
                held={"93"},
            ).ask("SH 행복주택 2차와 3차의 호수를 견줘 주세요")
        self.assertEqual(got["action"], "answer")
        self.assertIn("평가용으로 떼어 둔 공고라 내용은 확인하지 않았습니다", got["text"])
        self.assertEqual([s["doc_id"] for s in got["sources"]], ["94"])
        self.assertNotIn("답할 줄", got["text"])

    def test_answer_about_a_held_notice(self):
        with patch.object(module, "held_out", lambda: frozenset({"93"})):
            service = fake(first(*SH2), held={"93"})
            got = service.ask("SH 행복주택 2차 보증금 얼마예요?")
        self.assertEqual(
            (got["action"], got["sources"], len(service.client.prompts)), ("held", [], 1)
        )  # 답을 쓰는 LLM을 부르지 않는다
        self.assertNotIn("만 원", got["text"])

    def test_list_that_cannot_be_read_stops(self):
        """막을 목록을 읽지 못하면 모두 여는 것이 아니라 멈춘다"""

        def broken():
            raise FileNotFoundError

        with patch.object(module, "held_out", broken), self.assertRaises(FileNotFoundError):
            Service(None, Catalog(ONE_EACH, HOMES, STEPS, DAY), None, DAY)


class AskTest(unittest.TestCase):
    def test_turns_go_through_the_state(self):
        service = fake(
            first(*SH2),
            written(),
            later(question="SH 행복주택 2차 임대료는 얼마인가요?"),
            written("10만 원입니다."),
        )
        one = service.ask("SH 행복주택 2차 보증금 얼마예요?")
        self.assertEqual(
            (one["action"], one["as_of"], one["sources"][0]["doc_id"]),
            ("answer", "2027-01-01", "93"),
        )
        self.assertIn("공식 판정이 아닙니다", one["notice"])
        two = service.ask(
            "월세는요?", json.dumps(one["state"], ensure_ascii=False)
        )  # 글로 보내도 된다
        self.assertEqual(two["state"]["focus_doc_ids"], ["93"])

    def test_odd_input(self):
        service = fake()
        for text in ("", "   ", None, 5, ["가"], "가" * (QUESTION_LIMIT + 1), "\x00\x07"):
            got = service.ask(text)
            self.assertEqual((got["action"], got["state"]), ("error", empty()))
        self.assertEqual(service.client.prompts, [])

    def test_changed_state_does_not_stop(self):
        for state in (
            "[[[",
            "null",
            [1],
            7,
            {"version": 9},
            {
                "version": 1,
                "applicant": [{"whose": "본인", "field": "age", "value": {"a": 1}}],
                "focus_doc_ids": ["../../etc", 3, "93"],
            },
            "{" * 5000,
            {
                "version": 1,
                "question": {"text": "가" * 9000},
                "search": [{"notice": 1, "field": "region", "value": "<b>강남구</b>"}] * 999,
            },
        ):
            got = fake(later(question="", intent="unclear", asked=())).ask(
                "안녕하세요", state
            )  # 뒤의 둘은 읽을 수 있는 칸이 남아 이어지는 말이 된다
            self.assertIn(got["action"], ("chat", "ask"))
            self.assertLess(len(json.dumps(got["state"])), 4096)

    def test_failure_tells_nothing_and_keeps_memory(self):
        class Broken:
            messages = property(lambda self: self)

            def create(self, **_):
                raise RuntimeError("sk-비밀 C:/어딘가/설정.env")

        state = {**empty(), "applicant": [{"whose": "본인", "field": "age", "value": "29세"}]}
        with contextlib.redirect_stderr(io.StringIO()) as noise:
            got = fake(client=Broken()).ask("보증금은요?", state)
        self.assertEqual((got["action"], got["state"]["applicant"]), ("error", state["applicant"]))
        self.assertNotIn("비밀", json.dumps(got, ensure_ascii=False) + noise.getvalue())
        self.assertNotIn("어딘가", noise.getvalue())

    def test_other_model_is_told(self):
        class Swapped(FakeClient):
            def create(self, model, **rest):
                got = super().create(model, **rest)
                got.model = "claude-opus-4-8"
                return got

        self.assertIn(
            "claude-opus-4-8",
            fake(client=Swapped(first(*SH2), written())).ask("SH 행복주택 2차 보증금 얼마예요?")[
                "model_note"
            ],
        )
        self.assertEqual(
            fake(first(*SH2), written()).ask("SH 행복주택 2차 보증금 얼마예요?")["model_note"], ""
        )
        with contextlib.redirect_stderr(
            io.StringIO()
        ):  # 답을 쓰지 못하고 멈췄으면 모델 때문일 수 있다고 알린다
            stopped = fake(client=Swapped(first(*SH2), {"answer": "형식이 다른 답"})).ask(
                "SH 행복주택 2차 보증금 얼마예요?"
            )
        self.assertEqual((stopped["action"], stopped["text"]), ("error", module.OTHER_MODEL))
        self.assertIn("claude-opus-4-8", stopped["model_note"])

    def test_company_name_in_the_model(self):
        """회사 이름이 붙은 같은 모델이면 답한다"""

        class Named(FakeClient):
            def create(self, model, **rest):
                got = super().create(model, **rest)
                got.model = f"anthropic/{model}"
                return got

        got = fake(client=Named(first(*SH2), written())).ask("SH 행복주택 2차 보증금 얼마예요?")
        self.assertEqual((got["action"], got["model_note"]), ("answer", ""))

    def test_no_key_stops_at_the_start(self):
        """키도 설정 파일도 없으면 켜지지 않는다. 켜 두고 잠시 뒤에 다시 물으라고 하지 않는다"""
        with (
            patch.dict("os.environ", clear=True),
            self.assertRaisesRegex(SystemExit, "설정 파일의 자리"),
        ):
            Service.load()

    def test_day_moves_when_not_fixed(self):
        service = Service(None, Catalog(ONE_EACH, [], [], DAY), None)
        self.assertEqual(service.today(), date.today().isoformat())


class FindTest(unittest.TestCase):
    def test_homes_are_checked(self):
        service = fake()
        got = service.find(category="행복주택", region="강남구", deposit_max=15_000_000)
        self.assertEqual(
            {n["doc_id"]: n["homes"]["deposit"] for n in got["notices"]},
            {"93": "1,000만 원", "92": "500만 원"},
        )  # 94번은 3,000만 원이라 빠진다
        self.assertEqual(
            {n["doc_id"] for n in got["unchecked"]}, {"95", "96"}
        )  # 표가 없는 공고는 맞는다고 하지 않는다
        self.assertEqual(service.find(round="3차")["notices"][0]["status"], "접수 예정")

    def test_group_that_the_table_does_not_tell(self):
        """표의 대상이 `일반`이면 신혼부부용이 아니라고도 맞는다고도 하지 않는다. 말없이 빼지도 않는다"""
        service = fake()
        for d in ("93", "94"):
            for r in service.catalog.supply[d]:
                r["target_group"] = "일반" if d == "93" else "청년"
        got = service.find(group="신혼부부", category="행복주택")
        self.assertNotIn("93", {n["doc_id"] for n in got["notices"]})
        self.assertNotIn("94", {n["doc_id"] for n in got["notices"] + got["unchecked"]})
        self.assertIn(
            "신청 자격을 확인", next(n for n in got["unchecked"] if n["doc_id"] == "93")["note"]
        )
        self.assertIn(
            "확인해야 하는 공고가", " ".join(got["notes"])
        )  # `맞는 공고가 없다`고 하지 않는다
        real = Service(
            None, Catalog(as_of=DAY), None, DAY
        )  # 유형이 그 계층의 것이면 표에 대상이 없어도 맞는 공고다
        for kind, group in (("청년 매입임대", "청년"), ("미리내집", "신혼부부")):
            self.assertTrue(real.find(category=kind, group=group)["notices"], kind)

    def test_targets_of_the_attached_list_do_not_tell_who_can_apply(self):
        """SH의 첨부 목록은 금액을 나누려고 `청년`이라고 적은 것이라, 그것으로 신청 자격을 확인했다고 하지 않는다"""
        got = Service(None, Catalog(as_of=DAY), None, DAY).find(
            agency="SH", category="청년 매입임대", group="주거급여수급자"
        )
        self.assertEqual(got["notices"], [])
        cards = [c for c in got["unchecked"] if c["homes"]]
        self.assertTrue(cards)
        for card in cards:
            self.assertIn("신청 자격을 확인해야", card["note"])
            self.assertIn("deposit", card["homes"])

    def test_planned_list_is_told(self):
        planned = {**HOMES[0], "note": "공급예정(참고용) 목록"}
        service = Service(None, Catalog(ONE_EACH, [planned], STEPS, DAY), None, DAY)
        got = service.find(region=planned["district"])
        cards = [c for c in got["unchecked"] if c["doc_id"] == planned["doc_id"]]
        self.assertIn("최종 공급 목록은 달라질 수 있다", cards[0]["note"])

    def test_cut_list_is_told(self):
        got = Service(None, Catalog(as_of=DAY), None, DAY).find(group="주거급여수급자")
        self.assertGreater(got["unchecked_total"], len(got["unchecked"]))
        held = [n["doc_id"] in HELD for n in got["unchecked"]]
        self.assertEqual(held, sorted(held))  # 떼어 둔 공고가 자리를 먼저 차지하지 않는다

    def test_converted_money_is_apart(self):
        base = dict(
            units_group="g",
            target_group="청년",
            area_raw="29",
            housing_type="29",
            unit_no="1호",
            district="강남구",
            complex_name="가",
            page="3",
        )
        rows = [
            {
                **base,
                "rent_option": "기본",
                "deposit_krw": "10000000",
                "monthly_rent_krw": "300000",
            },
            {**base, "rent_option": UP, "deposit_krw": "50000000", "monthly_rent_krw": "90000"},
        ]
        self.assertEqual(home_summary(rows)["monthly_rent"], "30만 원")
        self.assertNotIn("after_conversion", home_summary(rows))
        only = home_summary(rows[1:])
        self.assertEqual(
            (only["after_conversion"]["monthly_rent"], "monthly_rent" in only), ("9만 원", False)
        )

    def test_wrong_condition_is_told(self):
        service = fake()
        for bad in (
            {"agency": "GH"},
            {"round": "아무거나"},
            {"region": "가" * 100},
            {"rent_max": "비싸게"},
            {"없는칸": "1"},
            {"region": "("},
            {"complex": "_"},
            {"housing_type": "형"},
            {"housing_type": "㎡"},
            {"complex": "-"},
            {"region": "-"},
            {"housing_type": "-"},
            {"complex": "~"},
        ):
            got = service.find(**bad)
            self.assertEqual((got["notices"], got["total"]), ([], 0))
            self.assertIn("쓸 수 없는 값", got["notes"][0])


class SourceTest(unittest.TestCase):
    def test_page(self):
        real = Service(None, Catalog(as_of=DAY), None, DAY)
        got = real.source("8", 22)
        self.assertTrue(got["found"])
        self.assertIn("입주자 선정기준", got["text"])
        for d, page in (
            ("99", 1),
            ("08", 0),
            ("08", 61),
            ("08", True),
            ("08", "3"),
            ("08", None),
            ("../08", 3),
            (None, 3),
            ("0" * 5000, 3),
            (["08"], 3),
            (10**5000, 3),
            (-8, 3),
        ):
            self.assertFalse(real.source(d, page)["found"])
        self.assertIn("60쪽까지", real.source("08", 999)["message"])

    def test_continued_table_repeats_the_names(self):
        self.assertTrue(page_texts("01")[8].startswith("(앞쪽에서 이어진 표)\n| 단지명"))


class ForgetTest(unittest.TestCase):
    STATE = {
        **empty(),
        "applicant": [
            {"whose": "본인", "field": "age", "value": "29세"},
            {"whose": "본인", "field": "housing", "value": "무주택"},
        ],
        "search": [
            {"notice": 1, "field": "agency", "value": "SH"},
            {"notice": 1, "field": "region", "value": "강남구"},
        ],
        "focus_doc_ids": ["93"],
        "asked_fields": ["나이", "무주택 여부"],
        "question": {
            "text": "강남구 보증금은 얼마인가요?",
            "intent": "notice_content",
            "asked": ["보증금과 임대료"],
            "who": "본인",
        },
    }

    def test_one_row(self):
        catalog = Catalog(ONE_EACH, HOMES, STEPS, DAY)
        got = forget(self.STATE, "applicant", 0, catalog)
        self.assertEqual(
            ([r["field"] for r in got["applicant"]], got["asked_fields"], got["focus_doc_ids"]),
            (["housing"], ["무주택 여부"], ["93"]),
        )
        self.assertEqual(
            got["question"]["text"], ""
        )  # 지운 값이 앞의 물음에 다른 꼴로 남아 되살아나지 않게 한다
        got = forget(self.STATE, "search", 1, catalog)
        self.assertEqual(
            ([r["field"] for r in got["search"]], got["question"]["text"], got["focus_doc_ids"]),
            (["agency"], "", ["93"]),
        )
        self.assertEqual(
            forget(self.STATE, "search", 0, catalog)["focus_doc_ids"], []
        )  # 공고를 가리키던 것을 지우면 공고도 놓는다

    def test_question_waiting_for_an_answer_is_kept(self):
        """되묻는 중에 조건을 지워도 물은 것은 남는다. 지운 값이 물음에 적혀 있으면 비운다"""
        catalog = Catalog(ONE_EACH, HOMES, STEPS, DAY)

        def asking(text, value):
            return {
                **self.STATE,
                "asking": ["혼인 여부"],
                "search": [{"notice": 1, "field": "deposit_max", "value": value}],
                "question": {**self.STATE["question"], "text": text},
            }

        kept = "휴학 중이어도 신청할 수 있나요?"
        self.assertEqual(
            forget(asking(kept, "50000000원"), "search", 0, catalog)["question"]["text"], kept
        )
        for said in (
            "보증금 5천만 원 이하인 집은 얼마인가요?",
            "보증금 50,000,000원까지면 되나요?",
        ):
            self.assertEqual(
                forget(asking(said, "50000000원"), "search", 0, catalog)["question"]["text"], ""
            )

    def test_same_number_of_another_thing(self):
        """`가구원 수 3명`을 지워도 `행복주택 3차`를 물은 것은 남는다. 무엇의 수인지 뚜렷하지 않으면 비운다"""
        catalog = Catalog(ONE_EACH, HOMES, STEPS, DAY)
        for name, value, text, kept in (
            ("household_size", "3명", "SH 행복주택 3차에 신청할 수 있나요?", True),
            ("age", "26세", "2026년 2차와 26형도 되나요?", True),
            ("household_size", "3명", "3인 가구도 신청할 수 있나요?", False),
            ("age", "29세", "29살도 신청할 수 있나요?", False),
            ("household_size", "3명", "식구가 3이면 되나요?", False),
            ("married_for", "2023-03", "2023년에 결혼했으면 되나요?", False),
        ):
            state = {
                **self.STATE,
                "asking": ["혼인 여부"],
                "applicant": [{"whose": "본인", "field": name, "value": value}],
                "question": {**self.STATE["question"], "text": text},
            }
            self.assertEqual(
                forget(state, "applicant", 0, catalog)["question"]["text"],
                text if kept else "",
                text,
            )

    def test_odd_input(self):
        catalog = Catalog(ONE_EACH, HOMES, STEPS, DAY)
        for kind, index in (
            ("applicant", 9),
            ("applicant", -1),
            ("applicant", "0"),
            ("applicant", True),
            ("focus_doc_ids", 0),
            (None, None),
            (["search"], 0),
        ):
            self.assertEqual(
                forget(self.STATE, kind, index, catalog)["applicant"], self.STATE["applicant"]
            )
        self.assertEqual(forget("[[", "applicant", 0, catalog), empty())


if __name__ == "__main__":
    unittest.main()
