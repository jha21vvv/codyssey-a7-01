"""한 차례 처리의 작은 시험. 모델도 API도 부르지 않는다: python -m unittest discover -s tests"""

import io
import json
import os
import runpy
import sys
import unittest
import warnings
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "tests")]
from test_limits import limit  # noqa: E402
from test_lookup import NOTICES, home, notice, step  # noqa: E402
from test_understand import FakeClient  # noqa: E402

from notice_rag.answering import SETTINGS as ANSWER_SETTINGS  # noqa: E402
from notice_rag.answering import WrongModel  # noqa: E402
from notice_rag.conversation import (  # noqa: E402
    ANSWER,
    FIRST,
    HIDDEN,
    NOTHING,
    PLACE,
    REWORDED,
    WITH_TABLE,
    add_steps,
    facts,
    table_evidence,
    take_turn,
    text_evidence,
)
from notice_rag.held import SWITCH, held_out, listed  # noqa: E402
from notice_rag.lookup import groups_said  # noqa: E402
from notice_rag.memory import (  # noqa: E402
    OTHER,
    dong_is_region,  # noqa: E402
    empty,
    read_state,
)
from notice_rag.notices import Catalog, in_region, read_table  # noqa: E402
from notice_rag.understand import FOLLOW, FOLLOW_SETTINGS, PROMPT, SETTINGS  # noqa: E402

SH2, SH3 = (
    [
        (1, "agency", "SH", "SH"),
        (1, "category", "행복주택", "행복주택"),
        (1, "round", "2차", "2차"),
    ],
    [(1, "round", "3차", "3차")],
)
TOPIC = "보증금과 임대료"


def first(*search, person=(), intent="notice_content", asked=(TOPIC,)):
    return {
        "intent": intent,
        "asked": list(asked),
        "search": [
            dict(zip(("notice", "field", "value", "source_text"), r, strict=False)) for r in search
        ],
        "applicant": [
            dict(zip(("whose", "field", "value", "source_text"), r, strict=False)) for r in person
        ],
    }


def later(
    *search,
    question="SH 행복주택 3차 보증금은 얼마인가요?",
    about="same",
    who="본인",
    picked=(),
    more=(),
    drop=(),
    **rest,
):
    return {
        **first(*search, **rest),
        "question": question,
        "who": who,
        "about": about,
        "picked": list(picked),
        "more": list(more),
        "drop": list(drop),
    }


def written(answer="표에 있는 금액입니다.", used=(1,), status="answered", need=(), look_for=""):
    return {
        "answer": answer,
        "used": list(used),
        "status": status,
        "need": list(need),
        "look_for": look_for,
    }


MORE = 10  # 다시 찾는 길을 볼 때만 켠다. 서비스의 AGAIN은 0이다 (D-033)
again_on = patch("notice_rag.conversation.AGAIN", MORE)


class FakeSearcher:
    """공고마다 글 조각을 돌려준다. 조각의 수는 size로 정한다(기본 둘)."""

    def __init__(self, size=2):
        self.asked, self.size = [], size

    def search(self, query, k, doc_ids=None, method="hybrid"):
        self.asked.append((query, k, doc_ids))
        return [
            (
                0.5,
                {
                    "chunk_id": f"{d}-S3-{n}",
                    "doc_id": d,
                    "pages": [n],
                    "text": f"{d}번 공고의 글 {n}",
                    "text_raw": f"{d}번 공고의 글 {n}",
                },
            )
            for d in doc_ids or []
            for n in range(1, self.size + 1)
        ][:k]

    def after(self, chunk):
        return None  # 이어지는 글을 더하는 것은 WidenTest에서 본다

    def rare(self, phrases, doc_id):
        return []


HOMES = [
    home("93", "가단지"),
    home("93", "나단지", district="중랑구", deposit=20_000_000, number=2),
    home("94", "가단지", deposit=30_000_000),
    home("92", "가단지", deposit=5_000_000),
]
ONE_EACH = {d: n for d, n in NOTICES.items() if d != "91"}  # 회차가 겹치지 않게 한다
STEPS = [step("93", "2026-09-09", "2026-09-11"), step("94", "2027-01-11", "2027-01-13")]


class Talk:
    """가짜 LLM의 답을 차례로 주며 대화한다."""

    def __init__(self, *answers, hide=(), **more):
        self.client, self.searcher, self.state = FakeClient(*answers), FakeSearcher(), None
        self.tools = {
            "client": self.client,
            "searcher": self.searcher,
            "catalog": Catalog(ONE_EACH, HOMES, STEPS, date(2027, 1, 1)),
            "hide": hide,
            **more,
        }

    def say(self, text):
        reply = take_turn(text, self.state, **self.tools)
        self.state = json.loads(json.dumps(reply.state))
        return reply


class TurnTest(unittest.TestCase):
    def test_first_then_follow_up(self):
        """첫 말은 앞에서 재 둔 지시문 그대로 읽고, 다음 말은 앞의 상태를 붙여 읽는다"""
        talk = Talk(
            first(*SH2, person=[("본인", "group", "청년", "청년")]),
            written(),
            later(*SH3, about="other"),
            written("3,000만 원입니다."),
        )
        got = talk.say("SH 행복주택 2차 청년 보증금 얼마예요?")
        self.assertEqual((got.action, got.doc_ids, got.warnings), ("answer", ["93"], []))
        self.assertEqual(
            talk.client.prompts[0],
            PROMPT.replace("{question}", "SH 행복주택 2차 청년 보증금 얼마예요?"),
        )
        self.assertIn("기준으로 삼은 공고: SH 2026년 2차", got.text)
        self.assertIn("가단지", talk.client.prompts[1])
        got = talk.say("그럼 3차는요?")
        self.assertEqual(
            (got.doc_ids, got.state["focus_doc_ids"], got.state["recent_doc_ids"]),
            (["94"], ["94"], ["93"]),
        )
        prompt = talk.client.prompts[2]
        self.assertIn("그럼 3차는요?", prompt)
        self.assertNotIn("SH 행복주택 2차 청년 보증금 얼마예요?", prompt)  # 앞의 말은 넘기지 않는다
        self.assertIn("본인 group=청년", prompt)
        self.assertNotIn("{", prompt.replace("{memory}", ""))
        self.assertIn("3,000만 원", talk.client.prompts[3])
        self.assertEqual(len(talk.client.prompts), 4)  # 한 차례에 두 번

    def test_same_notice_is_not_announced_again(self):
        talk = Talk(
            first(*SH2), written(), later(question="SH 행복주택 2차 나단지 보증금은?"), written()
        )
        self.assertIn("기준으로 삼은 공고", talk.say("SH 행복주택 2차 보증금 얼마예요?").text)
        self.assertNotIn("기준으로 삼은 공고", talk.say("나단지는요?").text)

    def test_ask_then_answer(self):
        """공고를 되묻고, 고르면 앞의 물음에 답한다"""
        talk = Talk(
            first((1, "category", "행복주택", "행복주택")),
            later(intent="unclear", asked=(), question="", picked=["94"]),
            written("3,000만 원입니다."),
        )
        got = talk.say("행복주택 보증금 얼마예요?")
        self.assertEqual(
            (got.action, got.ask, len(talk.client.prompts)), ("ask", ["공고"], 1)
        )  # 되물을 때는 답을 쓰지 않는다
        self.assertEqual(
            (got.state["asking"], got.state["ask_count"], got.state["focus_doc_ids"]),
            (["공고"], 1, []),
        )
        self.assertIn("94", got.state["candidate_doc_ids"])
        got = talk.say("12월에 나온 거요")
        self.assertEqual(
            (got.action, got.doc_ids, got.state["asking"], got.state["ask_count"]),
            ("answer", ["94"], [], 0),
        )
        self.assertIn("보증금과 임대료", talk.client.prompts[1])
        self.assertIn("표에서 찾은 줄(임대조건)", talk.client.prompts[2])

    def test_asked_while_answering(self):
        """답을 쓰는 LLM이 되물은 것도 상태에 남고, 두 번까지만 되묻는다"""
        ask = written(
            "소득에 따라 갈립니다. 소득이 얼마인가요?", status="need_info", need=["소득", "소득"]
        )
        more = later(intent="unclear", asked=(), question="")
        talk = Talk(first(*SH2), ask, more, written("무엇인가요?", status="need_info"), more, ask)
        got = talk.say("SH 행복주택 2차 보증금이 할증되나요?")
        self.assertEqual(
            (got.action, got.ask, got.state["asking"], got.state["ask_count"]),
            ("ask", ["소득"], ["소득"], 1),
        )
        talk.client.answers[0]["question"] = "보증금이 할증되나요?"
        got = talk.say("잘 모르겠어요")
        self.assertEqual(
            (got.action, got.ask, got.state["ask_count"]), ("ask", [OTHER], 2)
        )  # 무엇을 물었는지 적지 않았어도 물은 것은 남는다
        self.assertIn("이미 물어본 것: 소득", talk.client.prompts[3])
        talk.client.answers[0]["question"] = "보증금이 할증되나요?"
        got = talk.say("모르겠어요")
        self.assertEqual((got.action, got.ask, got.state["asking"]), ("answer", [], []))
        self.assertIn("이번에는 더 묻지 않는다", talk.client.prompts[5])

    def test_greeting_keeps_the_state(self):
        talk = Talk(
            first(intent="unclear", asked=()),
            first(*SH2),
            written(),
            later(intent="unclear", asked=(), question=""),
        )
        got = talk.say("안녕하세요")
        self.assertEqual((got.action, got.state), ("chat", empty()))
        before = talk.say("SH 행복주택 2차 보증금 얼마예요?").state
        got = talk.say("고마워요")
        self.assertEqual((got.action, got.state), ("chat", before))

    def test_family_value_does_not_filter_my_homes(self):
        """어머니의 계층으로 내 집을 거르지 않는다"""
        old = [home("93", "가단지", group="고령자", deposit=40_000_000, number=9)]
        talk = Talk(
            first(
                *SH2,
                person=[
                    ("본인", "group", "청년", "저는 청년"),
                    ("부모", "group", "고령자", "어머니는 고령자"),
                ],
            ),
            written(),
        )
        talk.tools["catalog"] = Catalog(ONE_EACH, HOMES + old, STEPS, date(2027, 1, 1))
        talk.say("저는 청년이고 어머니는 고령자예요. SH 행복주택 2차 보증금 얼마예요?")
        self.assertNotIn("4,000만", talk.client.prompts[1])
        self.assertIn("1,000만", talk.client.prompts[1])
        self.assertIn("부모의", talk.client.prompts[1])  # 말한 것은 누구의 것인지 적어 넘긴다

    def test_who_applies_decides_the_homes(self):
        """어머니가 신청하면 어머니의 계층으로 거른다. 신청자가 상태에 남아 다음 말에도 이어진다"""
        old = [home("93", "가단지", group="고령자", deposit=40_000_000, number=9)]
        mother = later(
            person=[("부모", "group", "고령자", "어머니는 고령자")],
            who="부모",
            question="어머니가 SH 행복주택 2차를 신청하면 보증금은?",
        )
        talk = Talk(
            first(*SH2, person=[("본인", "group", "청년", "청년")]),
            written(),
            mother,
            written("4,000만 원입니다."),
            later(who="부모", asked=("일정",), question="신청은 언제인가요?"),
            written("9월 9일입니다."),
        )
        talk.tools["catalog"] = Catalog(ONE_EACH, HOMES + old, STEPS, date(2027, 1, 1))
        talk.say("청년인데 SH 행복주택 2차 보증금 얼마예요?")
        got = talk.say("어머니는 고령자인데 어머니가 신청하면요?")
        self.assertIn("4,000만", talk.client.prompts[3])
        self.assertNotIn("1,000만", talk.client.prompts[3])
        self.assertIn("신청하는 사람: 부모", talk.client.prompts[3])
        self.assertEqual((got.state["question"]["who"], got.warnings), ("부모", []))
        talk.say("신청은 언제예요?")
        self.assertIn("신청하는 사람: 부모", talk.client.prompts[5])

    def test_couple_condition_is_only_for_the_couple(self):
        """가구의 것은 묻는 사람 부부의 것이다. 부모가 신청할 때 집을 거르는 데 쓰지 않는다"""
        rows = [
            {"whose": w, "field": "group", "value": v}
            for w, v in (
                ("본인", "청년"),
                ("배우자", "고령자"),
                ("가구", "신혼부부"),
                ("부모", "고령자"),
            )
        ]

        def used(who):
            return [r["whose"] for r in facts(rows, who)]

        self.assertEqual(
            [used(w) for w in ("본인", "배우자", "부모", "자녀")],
            [["본인", "가구"], ["배우자", "가구"], ["부모"], []],
        )

    def test_far_region_does_not_empty_the_table(self):
        """강남구를 찾다가 중랑구의 단지를 물으면 앞의 지역으로 표를 비우지 않는다. 상태에는 남긴다"""
        talk = Talk(
            first(*SH2, (1, "region", "강남구", "강남구")),
            written(),
            later((1, "complex", "나단지", "나단지"), question="SH 행복주택 2차 나단지 보증금은?"),
            written("2,000만 원입니다."),
        )
        talk.say("SH 행복주택 2차 강남구 보증금 얼마예요?")
        self.assertNotIn("2,000만", talk.client.prompts[1])
        got = talk.say("나단지는 얼마예요?")
        self.assertIn("2,000만", talk.client.prompts[3])
        self.assertIn("나단지는 강남구가 아니라 중랑구에 있습니다", got.text)
        self.assertIn({"notice": 1, "field": "region", "value": "강남구"}, got.state["search"])

    def test_looking_then_asking_where(self):
        """공고를 하나 정해 두고 그 지역의 집이 있는지 물으면 그 공고의 공급 위치로 답한다"""
        talk = Talk(
            first(*SH2),
            written(),
            later(
                (1, "region", "중랑구", "중랑구"),
                intent="find_notices",
                asked=(),
                question="SH 행복주택 2차에 중랑구 집이 있나요?",
            ),
            written("나단지입니다."),
        )
        talk.say("SH 행복주택 2차 보증금 얼마예요?")
        got = talk.say("거기 중랑구 집도 나왔어요?")
        self.assertEqual((got.doc_ids, got.state["question"]["asked"]), (["93"], [PLACE]))
        self.assertIn("표에서 찾은 줄(공급 위치)", talk.client.prompts[3])
        self.assertIn("나단지 (중랑구)", talk.client.prompts[3])

    def test_same_thing_is_not_asked_again(self):
        """답을 쓰는 LLM이 이미 물어본 것만 또 물으면 답으로 끝낸다"""
        ask = written(
            "소득에 따라 갈립니다. 소득을 알려 주세요.", status="need_info", need=["소득"]
        )
        talk = Talk(
            first(*SH2),
            ask,
            later(intent="unclear", asked=(), question="보증금이 할증되나요?"),
            ask,
        )
        self.assertEqual(talk.say("SH 행복주택 2차 보증금이 할증되나요?").ask, ["소득"])
        got = talk.say("글쎄요")
        self.assertEqual((got.action, got.ask, got.state["asking"]), ("answer", [], []))

    def test_told_condition_is_not_asked(self):
        """소득을 말했는데 답을 쓰는 LLM이 또 필요하다고 하면 답으로 끝낸다. 배우자의 것만 말했거나 다른 것도 필요하면 묻는다"""
        for whose, need, action in (
            ("본인", ["소득"], "answer"),
            ("배우자", ["소득"], "ask"),
            ("본인", ["소득", "자산"], "ask"),
            ("본인", [], "ask"),
        ):
            heard = {
                **first(*SH2),
                "applicant": [
                    {
                        "whose": whose,
                        "field": "income",
                        "value": "월 300만원",
                        "source_text": "월급은 300만원",
                    }
                ],
            }
            got = Talk(
                heard,
                written(
                    "가단지는 1,000만 원입니다. 더 알려 주세요.", status="need_info", need=need
                ),
            ).say("SH 행복주택 2차 월급은 300만원인데 보증금 얼마예요?")
            self.assertEqual(
                (got.action, got.state["asking"] == []), (action, action == "answer"), (whose, need)
            )

    def test_worker_is_not_asked_for_income(self):
        """회사에 다닌다고 했으면 임대료를 물을 때 소득이 있는지 다시 묻지 않고, 다음 차례에도 기억한다. 자격을 물으면 얼마인지는 묻는다 (fin-10)"""
        ask, said = (
            written(
                "가단지는 1,000만 원입니다. 소득을 알려 주세요.", status="need_info", need=["소득"]
            ),
            "SH 행복주택 2차 회사 다니는 청년인데 ",
        )
        young = ("본인", "group", "청년", "청년")
        talk = Talk(
            first(*SH2, person=[young]),
            ask,
            later(question="SH 행복주택 2차 월세는 얼마인가요?"),
            ask,
        )
        for words in (said + "보증금 얼마예요?", "월세는요?"):
            got = talk.say(words)
            self.assertEqual((got.action, got.state["asking"]), ("answer", []), words)
            self.assertIn("본인의 소득: 있음", talk.client.prompts[-1])
        got = Talk(
            first(*SH2, person=[young], intent="eligibility", asked=("신청 자격과 예외",))
        ).say(said + "신청할 수 있나요?")
        self.assertEqual(got.action, "ask")
        self.assertIn("소득", got.ask)
        got = Talk(first(*SH2, person=[young], asked=("소득·자산 기준과 계산",)), ask).say(
            said + "소득 기준은 얼마까지예요?"
        )
        self.assertEqual(got.ask, ["소득"])

    def test_nothing_is_asked_in_words(self):
        """되묻는다면서 묻는 말이 없으면 답이다. 다음 물음이 앞 물음에 섞이지 않게 묻는 중으로 두지 않는다"""
        for text, action in (
            ("가단지는 1,000만 원입니다.", "answer"),
            ("가단지는 1,000만 원입니다. 소득 기준은 공고문을 봐야 합니다.", "answer"),
            ("가단지는 1,000만 원입니다. 나이가 어떻게 되세요?", "ask"),
            ("나이를 말씀해 주시면 더 볼 수 있습니다.", "ask"),
        ):
            got = Talk(first(*SH2), written(text, status="need_info", need=["나이"])).say(
                "SH 행복주택 2차 보증금 얼마예요?"
            )
            self.assertEqual(
                (got.action, got.state["ask_count"]), (action, int(action == "ask")), text
            )

    def test_value_that_is_not_in_the_evidence(self):
        """근거에 없는 값은 다시 찾은 뒤에도 남으면 내보내지 않고, 확인할 곳을 알려 준다"""
        talk = Talk(first(*SH2), written("가단지는 1,000만 원입니다. 관리비는 7,777만 원입니다."))
        got = talk.say("SH 행복주택 2차 보증금 얼마예요?")
        self.assertIn("가단지는 1,000만 원입니다.", got.text)
        self.assertNotIn("7,777", got.text)
        self.assertIn("문장 1개를 뺐습니다", got.text)
        self.assertEqual(
            (got.action, got.warnings, got.log["blocked"]),
            ("answer", [], ["관리비는 7,777만 원입니다."]),
        )
        got = Talk(first(*SH2), written("7,777만 원입니다.")).say(
            "SH 행복주택 2차 보증금 얼마예요?"
        )
        self.assertEqual(
            (got.action, NOTHING in got.text, "7,777" in got.text, got.sources),
            ("not_found", True, False, []),
        )

    @again_on
    def test_search_again_once(self):
        """근거에 없다고 하면 쓴 근거만 남기고 새 글을 더해 한 번만 다시 묻는다. 넘긴 글은 되풀이하지 않는다"""
        talk = Talk(
            first(*SH2, asked=("신청 방법",)),
            written(
                "찾지 못했습니다.", used=(4,), status="not_found", look_for="방문접수 구비서류"
            ),
            written("신분증입니다.", used=(3,)),
        )  # 1번은 일정표의 신청접수다
        talk.searcher.size = 30
        got = talk.say("SH 행복주택 2차 직접 가면 뭐 들고 가요?")
        self.assertEqual(
            (got.action, len(talk.client.prompts), got.log["retry"]["taken"]), ("answer", 3, True)
        )
        before, now = (
            [e["chunk_id"] for e in got.log["retry"]["first"] if not e["table"]],
            [e["chunk_id"] for e in got.log["evidence"] if not e["table"]],
        )
        self.assertEqual((len(before), now[0], len(now)), (FIRST + REWORDED, "93-S3-3", 1 + MORE))
        self.assertFalse(set(before) & set(now[1:]))
        self.assertIn("방문접수 구비서류", got.log["retry"]["query"])
        self.assertIn(
            "- 근거에 없다고 한 것: 방문접수 구비서류\n[3]번부터는 다시 찾아 더한 근거다",
            talk.client.prompts[2],
        )
        self.assertEqual(got.sources[0]["pages"], [FIRST + REWORDED + 1])
        talk = Talk(
            first(*SH2, asked=("신청 방법",)),
            written("없습니다.", used=(), status="not_found"),
            written("없습니다.", used=(), status="not_found", look_for="또"),
        )
        talk.searcher.size = 30
        got = talk.say("SH 행복주택 2차 직접 가면 뭐 들고 가요?")
        self.assertEqual(
            (got.action, len(talk.client.prompts)), ("not_found", 3)
        )  # 두 번 다시 찾지 않는다

    def test_search_again_can_be_off(self):
        """AGAIN을 0으로 두면 모자라도 다시 찾지 않고, 찾았다는 기록도 남기지 않는다"""
        talk = Talk(
            first(*SH2, asked=("신청 방법",)),
            written("없습니다.", used=(), status="not_found", look_for="방문접수 구비서류"),
        )
        talk.searcher.size = 30
        with patch("notice_rag.conversation.AGAIN", 0):
            got = talk.say("SH 행복주택 2차 직접 가면 뭐 들고 가요?")
        self.assertEqual(
            (got.action, len(talk.client.prompts), got.log.get("retry")), ("not_found", 2, None)
        )

    @again_on
    def test_part_of_the_answer_is_kept(self):
        """일부는 답했는데 다시 찾아도 없으면 앞의 답을 쓴다. 되물은 때는 다시 찾지 않는다"""
        talk = Talk(
            first(*SH2, asked=("신청 방법",)),
            written("인터넷으로 합니다. 준비물은 없습니다.", look_for="준비물"),
            written("없습니다.", status="not_found"),
        )
        talk.searcher.size = 30
        got = talk.say("SH 행복주택 2차 어떻게 신청해요?")
        self.assertEqual(
            (got.action, "인터넷으로" in got.text, got.log["retry"]["taken"]),
            ("answer", True, False),
        )
        talk = Talk(
            first(*SH2, asked=("신청 방법",)),
            written("소득이 얼마인가요?", status="need_info", need=["소득"], look_for="소득"),
        )
        talk.searcher.size = 30
        self.assertEqual(
            (talk.say("SH 행복주택 2차 어떻게 신청해요?").action, len(talk.client.prompts)),
            ("ask", 2),
        )

    @again_on
    def test_first_answer_survives_the_second(self):
        """둘째 답이 막히거나, 못 찾았다거나, 되묻거나, 부르다 끊겨도 처음 답의 맞는 문장은 남는다"""
        partly = written("가단지는 1,000만 원입니다. 관리비는 7,777만 원입니다.")
        clean = written("가단지는 1,000만 원입니다.", look_for="관리비")
        for first_answer, second in (
            (clean, written("8,888만 원입니다.")),
            (partly, written("없습니다.", status="not_found")),
            (clean, written("소득이 얼마인가요?", status="need_info", need=["소득"])),
        ):
            talk = Talk(first(*SH2), first_answer, second)
            talk.searcher.size = 30
            got = talk.say("SH 행복주택 2차 보증금 얼마예요?")
            self.assertEqual(
                (got.action, "1,000만 원" in got.text, "7,777" in got.text, got.warnings),
                ("answer", True, False, []),
            )
        talk = Talk(first(*SH2), clean)
        talk.searcher.size = 30
        with patch(
            "notice_rag.conversation.write_answer",
            side_effect=[
                {**clean, "seconds": 1.0, "input_tokens": 1, "output_tokens": 1},
                RuntimeError("끊김"),
            ],
        ):
            got = talk.say("SH 행복주택 2차 보증금 얼마예요?")
        self.assertEqual(
            (got.action, got.log["retry"]["error"], "1,000만 원" in got.text),
            ("answer", "RuntimeError", True),
        )

    @again_on
    def test_whole_first_answer_beats_a_cut_second(self):
        """둘째 답이 새 근거를 댔어도 물은 값이 든 문장이 빠졌으면, 온전한 처음 답을 쓴다"""
        talk = Talk(
            first(*SH2),
            written("보증금은 1,000만 원입니다. 관리비는 찾은 글에 없습니다.", look_for="관리비"),
            written(
                "보증금은 1,000만 원이고 관리비는 월 7만 원입니다. 자세한 것은 관리사무소에 물어보세요.",
                used=(1, 4),
            ),
        )
        talk.searcher.size = 30
        got = talk.say("SH 행복주택 2차 보증금이랑 관리비 얼마예요?")
        self.assertEqual(
            (
                got.action,
                "1,000만 원" in got.text,
                "7만 원" in got.text,
                got.log["retry"]["taken"],
                got.log["blocked"],
            ),
            ("answer", True, False, False, []),
        )

    def test_worked_out_from_what_the_user_said(self):
        """밑값을 되풀이하지 않은 셈도 막지 않는다. 밑값은 질문에 있다"""
        got = Talk(
            first(*SH2),
            written("계약금은 보증금의 10%인 100만 원이고, 나머지 900만 원은 입주할 때 냅니다."),
        ).say("SH 행복주택 2차 가단지 보증금 1,000만 원이면 계약금 10%는 얼마예요?")
        self.assertEqual(
            (got.action, "100만 원" in got.text, got.log["blocked"]), ("answer", True, [])
        )

    @again_on
    def test_other_model_stops(self):
        """부른 것과 다른 모델이 답하면 그 답을 쓰지 않고 멈춘다. 다시 묻다가 바뀌었으면 처음 답을 쓰고 까닭을 남긴다"""
        real = FakeClient.create
        for turn in range(3):
            talk = Talk(
                first(*SH2, asked=("신청 방법",)),
                written("없습니다.", status="not_found"),
                written("있습니다."),
            )
            talk.searcher.size = 30

            def create(client, model, messages, **settings):
                message = real(client, model, messages, **settings)
                message.model = (
                    "claude-opus-4-8" if len(client.prompts) == turn + 1 else f"{model}-20260101"
                )
                return message

            with patch.object(FakeClient, "create", create):
                if turn < 2:
                    with self.assertRaises(WrongModel):
                        talk.say("SH 행복주택 2차 어떻게 신청해요?")
                else:
                    got = talk.say("SH 행복주택 2차 어떻게 신청해요?")
                    self.assertEqual(
                        (got.action, got.log["retry"]["error"]), ("not_found", "WrongModel")
                    )
            self.assertEqual(len(talk.client.prompts), turn + 1)

    @again_on
    def test_longer_answer_is_not_lost(self):
        """둘째 답이 새 근거를 쓰지 않았으면 처음의 온전한 답을 쓴다"""
        whole = written("인터넷과 방문으로 합니다. 준비물은 없습니다.", look_for="준비물")
        for used, taken in (((1,), False), ((1, 2), True)):
            talk = Talk(
                first(*SH2, asked=("신청 방법",)),
                whole,
                written("준비물은 신분증입니다.", used=used),
            )
            talk.searcher.size = 30
            self.assertEqual(
                talk.say("SH 행복주택 2차 어떻게 신청해요?").log["retry"]["taken"], taken
            )

    def test_blocked_question_is_asked_again(self):
        """되묻는 문장이 막혀 빠지면 무엇을 알려 달라는지 다시 적는다"""
        got = Talk(
            first(*SH2),
            written("월 소득이 512만 원 이하인가요?", status="need_info", need=["소득"]),
        ).say("SH 행복주택 2차 신청돼요?")
        self.assertEqual(
            (got.action, "512" in got.text, "이것을 알려 주세요: 소득" in got.text),
            ("ask", False, True),
        )

    @again_on
    def test_one_sided_comparison(self):
        """견주는 답이 한쪽 공고의 근거만 쓰면 다시 찾고, 그래도 없으면 그렇다고 적는다"""
        both = first(
            *SH2,
            (2, "category", "행복주택", "행복주택"),
            (2, "round", "3차", "3차"),
            intent="compare_notices",
            asked=("신청 방법",),
        )
        talk = Talk(
            both, written("2차가 더 쉽습니다.", used=(1,)), written("2차가 더 쉽습니다.", used=(1,))
        )
        talk.searcher.size = 30
        got = talk.say("SH 행복주택 2차랑 3차 중에 어디가 신청하기 쉬워요?")
        self.assertIn("견주는데 근거가 없는 공고: SH 2026년 3차", got.log["retry"]["why"][0])
        self.assertIn("의 근거를 찾지 못했습니다. 어느 쪽이 낫다는 말은", got.text)
        both["asked"] = [TOPIC, "신청 방법"]  # 두 공고의 표가 [1]과 [2]로 다시 찾은 뒤에도 남는다
        talk = Talk(
            both,
            written("2차는 1,000만 원입니다.", used=(1,)),
            written("2차와 3차 모두 1,000만 원입니다.", used=(1, 2)),
        )
        talk.searcher.size = 30
        got = talk.say("SH 행복주택 2차랑 3차 보증금이랑 신청 방법 견줘 주세요")
        self.assertEqual(
            (got.log["retry"]["taken"], "찾지 못했습니다" in got.text), (True, False)
        )  # 처음에 넘긴 근거로도 빠진 공고를 채웠으면 그 답을 쓴다
        talk = Talk(both, written("둘 다 인터넷입니다.", used=(1, 2)))
        talk.searcher.size = 30
        got = talk.say("SH 행복주택 2차랑 3차 중에 어디가 신청하기 쉬워요?")
        self.assertEqual((len(talk.client.prompts), "찾지 못했습니다" in got.text), (2, False))

    def test_said_group_filters_the_comparison(self):
        """`둘 다 청년으로 넣으면`은 그 계층의 줄만 견준다. `청년 매입임대`의 청년은 계층이 아니다"""
        old = [home(d, "가단지", group="고령자", deposit=1_000_000, number=9) for d in ("93", "94")]
        talk = Talk(
            first(
                *SH2,
                (2, "category", "행복주택", "행복주택"),
                (2, "round", "3차", "3차"),
                intent="compare_notices",
                asked=(TOPIC, "공고 사이의 비교"),
            )
        )
        talk.tools["catalog"] = Catalog(ONE_EACH, HOMES + old, STEPS, date(2027, 1, 1))
        self.assertNotIn(
            "고령자", talk.say("SH 행복주택 2차랑 3차 둘 다 청년으로 넣는다 치면 어디가 싸요?").text
        )
        self.assertEqual(
            (groups_said("SH 청년 매입임대 2차"), groups_said("고령자 계층으로 넣으면")),
            ([], ["고령자"]),
        )

    def test_sum_is_not_blocked(self):
        got = Talk(first(*SH2), written("1,000만 원 + 2,000만 원 = 3,000만 원입니다.")).say(
            "SH 행복주택 2차 보증금 얼마예요?"
        )
        self.assertEqual((got.warnings, got.log["blocked"], "3,000만" in got.text), ([], [], True))

    def test_what_the_table_cannot_answer(self):
        """시세의 비율을 물으면 집 목록을 넘기지 않고 글로 찾는다. 여러 공고를 견줄 때도 같다"""
        talk = Talk(first(*SH2), written("70%입니다. 확인했습니다."))
        talk.say("SH 행복주택 2차 임대조건은 시세의 몇 %예요?")
        self.assertNotIn("표에서 찾은 줄(임대조건)", talk.client.prompts[1])
        self.assertEqual(talk.searcher.asked[0][1], FIRST)
        talk = Talk(
            first(
                *SH2,
                (2, "category", "행복주택", "행복주택"),
                (2, "round", "3차", "3차"),
                intent="compare_notices",
            ),
            written(),
        )
        talk.say("SH 행복주택 2차랑 3차 할증비율은 어디가 커요?")
        self.assertEqual(len(talk.client.prompts), 2)  # 코드가 집 목록으로 답하지 않는다

    def test_limits_table_is_given(self):
        """소득을 물으면 표에서 그 계층의 줄을 찾아 원문의 값과 쪽을 넘긴다"""
        talk = Talk(
            first(
                *SH2, person=[("본인", "group", "청년", "청년")], asked=("소득·자산 기준과 계산",)
            ),
            written("4,576,036원 이하입니다."),
        )
        talk.tools["catalog"] = Catalog(
            ONE_EACH,
            HOMES,
            STEPS,
            date(2027, 1, 1),
            [limit("93", group="청년 계층"), limit("93", group="고령자", raw="9,999,999원")],
        )
        got = talk.say("SH 행복주택 2차 청년 소득 얼마까지예요?")
        self.assertIn("표에서 찾은 줄(소득·자산 기준)", talk.client.prompts[1])
        self.assertIn(
            "청년 계층 · 소득 120% · 월평균소득금액: 1인 4,576,036원 이하 [7쪽]",
            talk.client.prompts[1],
        )
        self.assertNotIn("9,999,999", talk.client.prompts[1])
        self.assertEqual((got.action, got.log["blocked"]), ("answer", []))

    def test_rent_that_depends_on_income(self):
        """소득에 따라 내는 돈이 갈리는 공고면 금액을 물어도 그 소득 기준을 함께 넘긴다. 신청자격의 소득과, 소득을 말하지 않은 물음에는 넘기지 않는다"""
        tables = [
            limit("93", group="공통", raw="4,693,016원", purpose="임대조건"),
            limit("93", group="공통", raw="9,999,999원"),
        ]
        for person, given in (
            ([("본인", "income", "월 6900000원", "690만 원")], True),
            ([], False),
        ):
            talk = Talk(first(*SH2, person=person), written())
            talk.tools["catalog"] = Catalog(ONE_EACH, HOMES, STEPS, date(2027, 1, 1), tables)
            talk.say(
                "월 690만 원인데 SH 행복주택 2차 보증금 얼마예요?"
                if given
                else "SH 행복주택 2차 보증금 얼마예요?"
            )
            self.assertEqual(
                ("4,693,016" in talk.client.prompts[1], "9,999,999" in talk.client.prompts[1]),
                (given, False),
            )
            self.assertEqual(talk.searcher.asked[0][1], WITH_TABLE)
        for group, given in (
            ("신혼부부", True),
            ("청년", False),
        ):  # 청년에게 신혼부부의 기준만 보이지 않는다
            talk = Talk(
                first(
                    *SH2,
                    person=[
                        ("본인", "income", "월 3000000원", "300만 원"),
                        ("본인", "group", "청년", "청년"),
                    ],
                ),
                written(),
            )
            talk.tools["catalog"] = Catalog(
                ONE_EACH,
                HOMES,
                STEPS,
                date(2027, 1, 1),
                [limit("93", group=group, raw="3,519,762원", purpose="임대조건")],
            )
            talk.say("청년이고 월 300만 원 버는데 SH 행복주택 2차 보증금 얼마예요?")
            self.assertEqual("3,519,762" in talk.client.prompts[1], not given)
        talk = Talk(
            first(
                *SH2,
                (1, "housing_type", "84형", "84형"),
                person=[("본인", "income", "월 6900000원", "690만 원")],
            ),
            written(),
        )
        talk.tools["catalog"] = Catalog(ONE_EACH, HOMES, STEPS, date(2027, 1, 1), tables)
        talk.say("월 690만 원인데 SH 행복주택 2차 84형 보증금 얼마예요?")
        self.assertEqual(
            talk.searcher.asked[0][1], FIRST
        )  # 소득 기준만 찾고 금액은 못 찾았으면 글을 적게 넘기지 않는다

    def test_who_the_home_is_for(self):
        """집을 대고 되는지 물으면 그 집이 모집하는 계층을 넘긴다. 말한 계층이 없어도 보인다. 집을 대지 않았으면 넘기지 않는다"""
        homes = [
            {**home("93", "가단지"), "target_group": "대학생"},
            home("93", "나단지", district="중랑구", number=2),
        ]
        for place, given in (([(1, "complex", "가단지", "가단지")], True), ([], False)):
            talk = Talk(
                first(
                    *SH2,
                    *place,
                    person=[("본인", "group", "고령자", "고령자")],
                    intent="eligibility",
                    asked=("신청 자격과 예외",),
                ),
                written(),
            )
            talk.tools["catalog"] = Catalog(ONE_EACH, homes, STEPS, date(2027, 1, 1))
            talk.say(
                "고령자인데 SH 행복주택 2차 가단지 신청되나요?"
                if given
                else "고령자인데 SH 행복주택 2차 신청되나요?"
            )
            prompt = talk.client.prompts[-1]
            self.assertEqual(
                ("표에서 찾은 줄(공급 위치)" in prompt, "· 대학생" in prompt, "나단지" in prompt),
                (given, given, False),
            )

    def test_dong_matches_whole_words(self):
        """동의 이름은 더 긴 이름의 동이나 길에 걸리지 않는다. 주소가 없으면 단지 이름의 첫머리에서 본다"""
        cases = (
            ("목동", "중랑구 면목동 191-124", "더스테이", False),
            ("목동", "양천구 목동 1-2", "", True),
            ("구로동", "구로구 구로동로7길 25(가리봉동)", "", False),
            ("성수동", "성동구 성수동2가 3", "", True),
            ("수유동", "강북구 삼양로 406(수유동,해밀)", "", True),
            ("공덕동", "", "공덕동 크로시티", True),
            ("목동", "", "중랑면목동(이니지오)", False),
            ("길동", "신길동 173-6", "길동빌", False),
        )
        for name, address, home_name, want in cases:
            self.assertEqual(
                in_region({"district": "", "address": address, "complex_name": home_name}, name),
                want,
                (name, address, home_name),
            )
        self.assertTrue(
            in_region({"district": "강동구", "address": "천호동 1", "complex_name": ""}, "강동")
        )  # 자치구를 줄인 말이다

    def test_dong_said_as_a_complex(self):
        """`수유동`을 단지로 뽑았으면 지역으로 본다. 단지 이름, 건물의 동, 공고 이름에 든 동, 주소에 없는 동은 그대로 둔다. 품은 자치구를 함께 말했으면 동만 남긴다"""
        homes = [
            home("93", "해밀 가동", district="강북구", address="강북구 수유동 3"),
            home("92", "나단지", district="강동구", number=2, address="강동구 천호동 1 가동"),
        ]
        catalog = Catalog(
            {**NOTICES, "93": notice("93", "2026년 2차 번동3 행복주택 입주자 모집", "2026-10-01")},
            homes,
            STEPS,
            date(2027, 1, 1),
        )

        def read(*rows):
            return [
                (r["notice"], r["field"], r["value"])
                for r in dong_is_region(
                    catalog, [{"notice": n, "field": f, "value": v} for n, f, v in rows]
                )
            ]

        self.assertEqual(read((1, "complex", "수유동")), [(1, "region", "수유동")])
        for same in ("해밀", "가동", "번동", "목동", "수유", "강동"):
            self.assertEqual(read((1, "complex", same)), [(1, "complex", same)])
        self.assertEqual(
            read((1, "region", "강북구"), (1, "complex", "수유동"), (2, "region", "강북구")),
            [(1, "region", "수유동"), (2, "region", "강북구")],
        )
        self.assertEqual(
            read((1, "region", "강동구"), (1, "complex", "수유동")),
            [(1, "region", "강동구"), (1, "region", "수유동")],
        )

    def test_another_district_after_a_dong(self):
        """`수유동`을 본 뒤 `강동구 집은요?`라고 하면 강동구의 집을 넘긴다"""
        homes = [
            home("93", "가단지", district="강북구", address="강북구 수유동 3"),
            home("93", "나단지", district="강동구", number=2, address="강동구 천호동 1"),
        ]
        talk = Talk(
            first(*SH2, (1, "complex", "수유동", "수유동")),
            written(),
            later(
                (1, "region", "강동구", "강동구"),
                question="SH 행복주택 2차 강동구 집의 보증금은 얼마인가요?",
            ),
            written(),
        )
        talk.tools["catalog"] = Catalog(ONE_EACH, homes, STEPS, date(2027, 1, 1))
        talk.say("SH 행복주택 2차 수유동 보증금 얼마예요?")
        talk.say("그럼 강동구 집은요?")
        self.assertEqual(
            [[name in talk.client.prompts[n] for name in ("가단지", "나단지")] for n in (1, 3)],
            [[True, False], [False, True]],
        )

    def test_held_out_is_the_default(self):
        """hide를 주지 않으면 떼어 둔 공고를 막는다. 스위치를 켜면 열린다"""
        held = sorted(listed())[0]
        self.assertEqual(len(listed()), 13)
        with patch.dict(os.environ):
            os.environ.pop(SWITCH, None)
            self.assertIn(held, held_out())
            os.environ[SWITCH] = "1"
            self.assertEqual(held_out(), frozenset())
            os.environ[SWITCH] = "0"
            self.assertIn(held, held_out())
        with patch("notice_rag.conversation.held_out", return_value=frozenset({"93"})):
            talk = Talk(first(*SH2))
            del talk.tools["hide"]
            got = talk.say("SH 행복주택 2차 보증금 얼마예요?")
        self.assertEqual((got.action, len(talk.client.prompts)), ("held", 1))

    def test_commands_open_every_notice(self):
        """사람이 켜는 명령은 50개를 모두 열고, 0을 주면 막는다. 불러 쓰는 코드의 기본값은 그대로 막힌 것이다"""
        for name in ("conversation", "web", "mcp_server", "search", "answering", "lookup"):
            for given, want in ((None, "1"), ("0", "0")):
                with (
                    self.subTest(name=name, given=given),
                    patch.dict(os.environ),
                    patch.object(sys, "argv", [name, "--help"]),
                    patch("sys.stdout", io.StringIO()),
                    patch.dict(sys.modules, {"uvicorn": SimpleNamespace()}),
                ):
                    os.environ.pop(SWITCH, None)
                    if given:
                        os.environ[SWITCH] = given
                    with warnings.catch_warnings(), self.assertRaises(SystemExit):
                        warnings.simplefilter("ignore")
                        runpy.run_module(f"notice_rag.{name}", run_name="__main__")
                    self.assertEqual(os.environ[SWITCH], want)

    def test_tables_of_held_out_notices_are_empty(self):
        """명령줄이 여는 Catalog도 떼어 둔 공고의 표를 들고 있지 않다. 스위치를 켜면 파일에 있는 줄이 모두 살아 있다. 내용은 보지 않고 수만 센다"""
        names, held = ("supply", "schedule", "criteria"), listed()

        def rows(catalog):
            return {name: sum(len(getattr(catalog, name)[d]) for d in held) for name in names}

        whole = {name: sum(r["doc_id"] in held for r in read_table(name)) for name in names}
        with patch.dict(os.environ):
            os.environ.pop(SWITCH, None)
            shut = Catalog(as_of=date(2027, 1, 1))
            os.environ[SWITCH] = "1"
            opened = Catalog(as_of=date(2027, 1, 1))
        self.assertEqual((rows(shut), shut.hidden), (dict.fromkeys(names, 0), held))
        self.assertEqual((rows(opened), opened.hidden), (whole, frozenset()))
        self.assertTrue(all(whole.values()))

        def others(catalog):
            return {
                name: sum(len(getattr(catalog, name)[d]) for d in catalog.notices if d not in held)
                for name in names
            }

        self.assertEqual(others(shut), others(opened))

    def test_place_of_a_held_notice_is_not_told(self):
        """막은 93번에만 있는 중랑구와 `나단지`로는 명령줄에서도 93번이 골라지지 않는다. 표를 비운 공고는 hide를 비워 불러도 막는다"""
        for row in (("region", "중랑구"), ("complex", "나단지")):
            for intent, asked in (
                ("find_notices", ()),
                ("notice_content", (TOPIC,)),
                ("eligibility", ()),
            ):
                seen = []
                for homes in (HOMES, [h for h in HOMES if h["doc_id"] != "93"]):
                    talk = Talk(
                        first((1, *row, row[1]), intent=intent, asked=asked),
                        written(),
                        catalog=Catalog(ONE_EACH, homes, STEPS, date(2027, 1, 1), hide={"93"}),
                    )
                    got = talk.say(f"{row[1]} 공고 알려 주세요")
                    seen.append((got.action, got.text, got.state))
                self.assertEqual(seen[0], seen[1])
        talk = Talk(
            first(*SH2), catalog=Catalog(ONE_EACH, HOMES, STEPS, date(2027, 1, 1), hide={"93"})
        )
        got = talk.say("SH 행복주택 2차 보증금 얼마예요?")
        self.assertEqual((got.action, len(talk.client.prompts)), ("held", 1))

    def test_two_complexes_of_one_notice(self):
        """93번에 함께 든 두 단지를 LLM이 공고 둘로 뽑아도 93번 하나로 보고, 다음 차례에도 하나다. 견주는 말이면 둘로 둔다"""
        both = [
            (n, *row)
            for n, name in ((1, "가단지"), (2, "나단지"))
            for row in (("agency", "SH", "SH"), ("complex", name, name))
        ]
        talk = Talk(
            first(*both),
            written(),
            later(question="가단지와 나단지는 언제 신청하나요?", asked=("일정",)),
            written(),
        )
        for text in ("SH 가단지, 나단지 보증금 얼마예요?", "신청은 언제예요?"):
            got = talk.say(text)
            self.assertEqual(
                (
                    got.action,
                    got.doc_ids,
                    got.state["focus_doc_ids"],
                    {r["notice"] for r in got.state["search"]},
                ),
                ("answer", ["93"], ["93"], {1}),
            )
        placed = [
            *both,
            (1, "housing_type", "22형", "22형"),
            (2, "region", "중랑구", "중랑구"),
        ]  # 집을 가리키는 조건은 단지마다 달라도 된다
        talk = Talk(
            first(*placed, asked=(TOPIC, "일정", PLACE)),
            written(),
            later((1, "complex", "나단지", "나단지"), question="SH 나단지 보증금은?"),
            written(),
        )
        got = talk.say("SH 가단지 22형이랑 중랑구 나단지 보증금이랑 신청일, 위치 알려 주세요")
        self.assertEqual(
            (got.action, got.doc_ids, got.state["focus_doc_ids"]), ("answer", ["93"], ["93"])
        )
        evidence = talk.client.prompts[1].split("## 찾은 근거")[
            1
        ]  # 한 단지에만 건 조건이 다른 단지의 집을 빼지 않는다
        self.assertEqual(
            [
                evidence.count(some)
                for some in (
                    "- 가단지 · 22형",
                    "- 나단지 · 22형",
                    "- 가단지 (강남구)",
                    "- 나단지 (중랑구)",
                    "표에서 찾은 줄(일정)",
                    "표에서 찾지 못함",
                )
            ],
            [1, 1, 1, 1, 1, 0],
        )
        self.assertIn(
            "1번 단지 가단지, 1번 단지 22형, 2번 단지 나단지, 2번 단지 중랑구",
            talk.client.prompts[1],
        )
        talk.say("나단지만 다시요")
        self.assertEqual(
            [
                talk.client.prompts[3].split("## 찾은 근거")[1].count(some)
                for some in ("- 가단지", "- 나단지")
            ],
            [0, 1],
        )
        talk = Talk(
            first(*both, (1, "housing_type", "22형", "22형"), (2, "housing_type", "36형", "36형")),
            written(),
        )
        talk.say("SH 가단지 22형이랑 나단지 36형 보증금 얼마예요?")
        evidence = talk.client.prompts[1].split("## 찾은 근거")[1]
        self.assertEqual(
            [
                some in evidence
                for some in ("- 가단지 · 22형", "- 나단지", "주택형 `36형`에 맞는 줄이 없다")
            ],
            [True, False, True],
        )
        got = Talk(first(*both, intent="compare_notices", asked=(TOPIC, "공고 사이의 비교"))).say(
            "SH 가단지랑 나단지 중에 어디가 보증금이 싸요?"
        )
        self.assertEqual({r["notice"] for r in got.state["search"]}, {1, 2})

    def test_compared_notices_are_written_by_code(self):
        talk = Talk(
            first(*SH2),
            written(),
            later(
                (2, "round", "3차", "3차"),
                intent="compare_notices",
                question="SH 행복주택 2차와 3차의 보증금을 견주면?",
            ),
        )
        talk.say("SH 행복주택 2차 보증금 얼마예요?")
        got = talk.say("3차랑 견주면요?")
        self.assertEqual(
            (got.action, got.doc_ids, len(talk.client.prompts)), ("answer", ["93", "94"], 3)
        )  # 답은 LLM이 쓰지 않는다
        self.assertIn("3,000만 원", got.text)

    def test_left_out_because_it_is_held(self):
        """지역으로 좁혀 견줄 때, 표를 비워 둔 공고가 빠졌으면 이름을 적는다. 그 지역에 집이 있든 없든 같은 글이다"""
        seen = []
        for homes in (HOMES, [h for h in HOMES if h["doc_id"] != "92"]):
            for region in ("강남구", "중랑구"):
                talk = Talk(
                    first(
                        (1, "category", "행복주택", "행복주택"),
                        (1, "region", region, region),
                        intent="compare_notices",
                    ),
                    catalog=Catalog(
                        ONE_EACH,
                        homes + [home("94", "다단지", district="중랑구")],
                        STEPS,
                        date(2027, 1, 1),
                        hide={"92"},
                    ),
                )
                got = talk.say(f"행복주택 {region} 보증금 견줘 주세요")
                self.assertEqual((got.action, got.doc_ids), ("answer", ["94", "93"]))
                self.assertIn("가장 낮은 것은", got.text)
                seen.append([line for line in got.text.splitlines() if ONE_EACH["92"].name in line])
        self.assertEqual(
            seen,
            [
                [
                    f"- 평가용으로 떼어 둔 공고라 이 조건에 맞는지 확인하지 않았습니다: {ONE_EACH['92'].name}."
                ]
            ]
            * 4,
        )
        got = Talk(
            first((1, "category", "행복주택", "행복주택"), intent="compare_notices"),
            catalog=Catalog(ONE_EACH, HOMES, STEPS, date(2027, 1, 1), hide={"92"}),
        ).say("행복주택 보증금 견줘 주세요")
        self.assertIn(
            "답하지 못함: 평가용으로 떼어 둔 공고라 확인하지 않았다", got.text
        )  # 표를 읽지 못한 것이 아니다
        self.assertNotIn("이 조건에 맞는지", got.text)
        named = [
            (n, *row)
            for n, name in ((1, "가단지"), (2, "다단지"))
            for row in (("category", "행복주택", "행복주택"), ("complex", name, name))
        ]  # 단지 이름으로 하나씩 정해졌으면 적지 않는다
        got = Talk(
            first(*named, intent="compare_notices"),
            catalog=Catalog(
                ONE_EACH,
                [h for h in HOMES if h["doc_id"] != "94"] + [home("94", "다단지")],
                STEPS,
                date(2027, 1, 1),
                hide={"92"},
            ),
        ).say("행복주택 가단지랑 다단지 중에 어디가 싸요?")
        self.assertEqual((got.doc_ids, "떼어 둔" in got.text), (["93", "94"], False))

    def test_places(self):
        talk = Talk(first(*SH2, asked=("공급 위치",)), written("나단지입니다."))
        talk.say("SH 행복주택 2차는 어디에 나왔어요?")
        self.assertIn("나단지 (중랑구)", talk.client.prompts[1])
        self.assertEqual(
            talk.searcher.asked[0][1:], (WITH_TABLE, ["93"])
        )  # 표에서 찾았으면 글은 적게 넘긴다

    def test_said_home_is_shown_whatever_is_asked(self):
        """집을 대고 표에 없는 것을 물어도 그 집이 어디인지 넘긴다. 표에 없는 집이면 아무것도 넘기지 않는다"""
        for name, shown in (("나단지", True), ("라단지", False)):
            talk = Talk(
                first(
                    *SH2,
                    (1, "complex", name, name),
                    intent="notice_content",
                    asked=("단지와 시설",),
                ),
                written("공고에 없습니다."),
            )
            talk.say(f"SH 행복주택 2차 {name}는 지하철역까지 얼마나 걸려요?")
            self.assertEqual("나단지 (중랑구)" in talk.client.prompts[-1], shown)
            self.assertNotIn("가단지 (", talk.client.prompts[-1])
        talk = Talk(
            first(
                *SH2,
                (1, "complex", "나단지", "나단지"),
                (1, "housing_type", "99형", "99형"),
                (1, "deposit_max", "1000만원", "천만 원"),
                intent="notice_content",
                asked=("유형과 대상",),
            ),
            written("답입니다."),
        )
        talk.say("SH 행복주택 2차 나단지 99형, 천만 원까지 되는데 신혼부부도 뽑아요?")
        self.assertIn(
            "나단지 (중랑구)", talk.client.prompts[-1]
        )  # 주택형과 낼 돈으로 거르면 다른 계층은 뽑지 않는 것처럼 보인다

    def test_held_notice_never_reaches_the_llm(self):
        talk = Talk(
            first(*SH2),
            later(
                (2, "round", "3차", "3차"),
                intent="compare_notices",
                asked=("신청 방법과 서류",),
                question="2차와 3차의 신청 방법은?",
            ),
            written(),
            hide=["93"],
        )
        got = talk.say("SH 행복주택 2차 보증금 얼마예요?")
        self.assertEqual(
            (got.action, got.doc_ids, talk.searcher.asked, len(talk.client.prompts)),
            ("held", ["93"], [], 1),
        )
        self.assertTrue(got.text.startswith(HIDDEN))
        talk.say("3차랑 신청 방법이 달라요?")
        self.assertEqual({d for *_, ids in talk.searcher.asked for d in ids}, {"94"})
        self.assertNotIn("93번 공고의 글", talk.client.prompts[2])

    def test_held_table_never_reaches_the_llm(self):
        """두 공고 가운데 하나가 떼어 둔 공고면 그 공고의 표와, 표에서 나온 말도 넘기지 않는다"""
        for asked in ((TOPIC, "신청 자격과 예외"), (PLACE,)):
            both = [
                *SH2,
                (2, "agency", "SH", "SH"),
                (2, "category", "행복주택", "행복주택"),
                (2, "round", "3차", "3차"),
            ]
            talk = Talk(first(*both, intent="compare_notices", asked=asked), written(), hide=["93"])
            got = talk.say("SH 행복주택 2차랑 3차 견주면?")
            self.assertEqual((got.action, got.doc_ids), ("answer", ["93", "94"]))
            self.assertIn("가단지", talk.client.prompts[1])
            for word in ("나단지", "중랑구", "1,000만", "2,000만", "93번 공고의 글"):
                self.assertNotIn(word, talk.client.prompts[1])

    def test_broken_state_starts_over(self):
        talk = Talk(first(*SH2), written())
        talk.state = {"version": 9}
        got = talk.say("SH 행복주택 2차 보증금 얼마예요?")
        self.assertEqual(got.action, "answer")
        self.assertIn("앞의 상태를 읽을 수 없어 새 대화로 시작한다", got.text)
        self.assertTrue(talk.client.prompts[0].startswith(PROMPT[:40]))

    def test_held_values_never_reach_the_answer(self):
        """견줄 때 코드가 쓰는 답에도 떼어 둔 공고의 값은 나오지 않는다. 그 공고의 표에서 나온 말도 지시문에 넣지 않는다"""
        both = [
            *SH2,
            (2, "agency", "SH", "SH"),
            (2, "category", "행복주택", "행복주택"),
            (2, "round", "3차", "3차"),
        ]
        got = Talk(first(*both, intent="compare_notices"), hide=["93"]).say(
            "SH 행복주택 2차랑 3차 보증금 견주면?"
        )
        self.assertIn("3,000만", got.text)
        for word in ("1,000만", "2,000만", "나단지"):
            self.assertNotIn(word, got.text)
        old = [home("93", "다단지", group="고령자", number=9)]
        me = [
            ("본인", "group", "청년", "청년"),
            ("본인", "age", "29세", "29살"),
            ("본인", "housing", "무주택", "무주택"),
            ("본인", "residence", "강남구", "강남구"),
            ("본인", "marital", "미혼", "미혼"),
        ]
        for hide in ([], ["93"]):
            talk = Talk(
                first(
                    *both,
                    (1, "complex", "다단지", "다단지"),
                    person=me,
                    intent="eligibility",
                    asked=("신청 자격과 예외",),
                ),
                written(),
                hide=hide,
            )
            talk.tools["catalog"] = Catalog(ONE_EACH, HOMES + old, STEPS, date(2027, 1, 1))
            got = talk.say(
                "29살 미혼 무주택 청년이고 강남구 살아요. SH 행복주택 2차 다단지랑 3차 넣을 수 있어요?"
            )
            self.assertEqual(
                (
                    got.action,
                    "고령자만 뽑습니다" in talk.client.prompts[1],
                    "고령자만 뽑습니다" in got.text,
                ),
                ("answer", not hide, not hide),
            )

    def test_compared_with_my_group_only(self):
        """견줄 때도 신청하는 사람의 계층으로만 거른다"""
        old = [home("93", "가단지", group="고령자", deposit=40_000_000, number=9)]
        both = [
            *SH2,
            (2, "agency", "SH", "SH"),
            (2, "category", "행복주택", "행복주택"),
            (2, "round", "3차", "3차"),
        ]
        talk = Talk(
            first(
                *both,
                person=[
                    ("본인", "group", "청년", "저는 청년"),
                    ("부모", "group", "고령자", "어머니는 고령자"),
                ],
                intent="compare_notices",
            )
        )
        talk.tools["catalog"] = Catalog(ONE_EACH, HOMES + old, STEPS, date(2027, 1, 1))
        got = talk.say("저는 청년이고 어머니는 고령자예요. SH 행복주택 2차랑 3차 보증금 견주면?")
        self.assertIn("1,000만", got.text)
        self.assertNotIn("4,000만", got.text)

    def test_found_notices_are_listed_by_code(self):
        talk = Talk(
            first(
                (1, "category", "행복주택", "행복주택"),
                (1, "region", "강남구", "강남구"),
                person=[("본인", "group", "청년", "청년")],
                intent="find_notices",
                asked=(),
            )
        )
        got = talk.say("청년인데 강남구 행복주택 있어요?")
        self.assertEqual(
            (got.action, len(talk.client.prompts), got.state["candidate_doc_ids"][0]),
            ("answer", 1, "94"),
        )
        self.assertIn("맞는 공고", got.text)
        self.assertIn("SH 2026년 3차 행복주택", got.text)

    def test_more_text_when_the_table_has_nothing(self):
        """표에서 찾았으면 글은 적게, 못 찾았거나 표로 답할 물음이 아니면 많이 넘긴다. 찾지 못했다는 답은 not_found다"""
        for search, asked, k in (
            (SH2, (TOPIC,), WITH_TABLE),
            ([*SH2, (1, "housing_type", "84형", "84형")], (TOPIC,), FIRST),
            (SH2, ("신청 방법과 서류",), FIRST),
            (SH2, (TOPIC, "신청 방법과 서류"), FIRST),
        ):
            talk = Talk(
                first(*search, asked=asked),
                written("찾지 못했습니다.", used=(), status="not_found"),
            )
            got = talk.say("SH 행복주택 2차 84형 알려 주세요")
            self.assertEqual(
                (got.action, talk.searcher.asked[0][1]), ("not_found", k), (search, asked)
            )

    def test_other_steps_of_the_schedule(self):
        """일정을 물으면 고른 단계 뒤에 다른 단계도 넘긴다. 서류를 물으면 서류의 단계만 넘긴다. 셋 이상이면 더하지 않는다"""

        def row(event, start):
            return {**step("93", start, start), "event": event, "event_raw": event}

        rows = [
            step("93", "2026-09-09", "2026-09-11"),
            row("서류제출 대상자 발표", "2026-09-20"),
            row("서류제출", "2026-09-25"),
            row("당첨자 발표", "2026-12-01"),
        ]
        catalog = Catalog(ONE_EACH, HOMES, rows, as_of=date(2027, 1, 1))

        def given(asked, text, ids=("93",)):
            out = table_evidence(
                text,
                {"asked": list(asked), "search": [], "applicant": [], "intent": "notice_content"},
                SimpleNamespace(doc_ids={1: list(ids)}, who="본인"),
                catalog,
                set(),
            )
            add_steps(out, asked, list(ids), catalog)
            return [t["text"] for t in out if t["table"] == "일정"]

        got = given(["일정"], "서류 내라고 뽑힌 사람 명단은 언제 나와요?")
        self.assertEqual(
            (len(got), got[0].startswith("- 서류제출 ·") or got[0].startswith("- 서류제출:")),
            (1, True),
        )
        for line in ("같은 일정표의 다른 단계", "서류제출 대상자 발표", "당첨자 발표"):
            self.assertIn(line, got[0])
        self.assertEqual(got[0].count("2026년 9월 25일"), 1)  # 같은 줄은 한 번만
        papers = given(["제출 서류"], "뽑히면 서류를 또 내요?")
        self.assertTrue(
            "서류제출 대상자 발표" in papers[0]
            and "당첨자" not in papers[0]
            and "다른 단계" not in papers[0],
            papers,
        )
        self.assertIn("9월 9일", given(["신청 방법"], "어떻게 신청해요?")[0])
        self.assertEqual(
            (given(["공급 위치"], "어디예요?"), given(["제출 서류"], "서류요", ("92", "93", "94"))),
            ([], []),
        )

    def test_how_many_opens_the_units(self):
        """`몇 명 뽑나요`가 `유형과 대상`으로만 읽혀도 호수 표를 연다. 대기자나 동호를 물은 것에는 열지 않는다"""
        catalog = Catalog(
            ONE_EACH, [home("93", "번동3", units="25")], STEPS, as_of=date(2027, 1, 1)
        )

        def given(text, name="번동3단지"):
            said = {
                "asked": ["유형과 대상"],
                "search": [{"notice": 1, "field": "complex", "value": name, "source_text": name}],
                "applicant": [],
                "intent": "notice_content",
            }
            out = table_evidence(
                text, said, SimpleNamespace(doc_ids={1: ["93"]}, who="본인"), catalog, set()
            )
            self.assertEqual(said["asked"], ["유형과 대상"])  # 받은 조건은 바꾸지 않는다
            return {t["table"]: t["text"] for t in out}

        for text in (
            "번동3단지는 청년을 몇 명 뽑나요?",
            "이번에 예비를 몇 명 새로 뽑아요?",
            "몇 세대나 모집해요?",
            "몇 호 공급해요?",
        ):
            self.assertIn("25호", given(text).get("임대조건", ""), text)
        for text in (
            "기존 대기자가 몇 명인지 나와요?",
            "몇 동 몇 호인지 언제 알아요?",
            "누구를 뽑아요?",
        ):
            self.assertNotIn("임대조건", given(text), text)
        self.assertIn("맞는 줄이 없다", given("몇 명 뽑아요?", "번동4단지")["임대조건"])

    def test_what_the_llm_is_told(self):
        """조건, 예산, 모르는 것, 이미 물어본 것을 말로 적어 넘긴다"""
        me = [("본인", "group", "청년", "청년"), ("본인", "age", "29세", "29살")]
        talk = Talk(
            first(
                *SH2,
                (1, "deposit_max", "50000000원", "5천만 원"),
                (1, "rent_max", "300000원", "30만 원"),
                (1, "region", "강남구", "강남구"),
                person=me,
                intent="eligibility",
                asked=("신청 자격과 예외",),
            ),
            later(intent="unclear", asked=(), question="신청할 수 있나요?"),
            written(),
        )
        self.assertEqual(
            talk.say(
                "29살 청년이에요. 보증금 5천만 원, 월세 30만 원까지 돼요. SH 행복주택 2차 강남구 신청돼요?"
            ).ask,
            ["무주택 여부", "거주지", "혼인 여부", "소득", "자산"],
        )
        talk.say("잘 모르겠어요")
        for line in (
            "- 찾는 집: 강남구\n",
            "- 낼 수 있는 돈: 보증금 50000000원 이하, 월 임대료 300000원 이하\n",
            "- 신청하는 사람: 본인(묻는 사람)\n",
            "- 본인의 나이: 29세",
            "- 모르는 것: 무주택 여부, 거주지, 혼인 여부, 소득, 자산\n",
        ):
            self.assertIn(line, talk.client.prompts[2])
        self.assertNotIn("이미 물어본 것: ", talk.client.prompts[2])  # 모르는 것에 이미 들어 있다

    def test_forgotten_is_said(self):
        talk = Talk(
            later(person=[("본인", "residence", "강남구 역삼동", "강남구 역삼동")]), written()
        )
        talk.state = {
            **empty(),
            "focus_doc_ids": ["93"],
            "applicant": [
                {
                    "whose": "부모",
                    "field": "residence",
                    "value": f"{n:02}번째로 말한 아주 긴 이름의 동네",
                }
                for n in range(18)
            ],
        }
        got = talk.say("저는 강남구 역삼동 살아요")
        self.assertIn("앞에서 말씀하신 지금 사는 곳", " ".join(got.notes))
        self.assertIn(
            {"whose": "본인", "field": "residence", "value": "강남구 역삼동"},
            got.state["applicant"],
        )

    def test_odd_type_in_the_state(self):
        """밖에서 고친 상태의 이상한 글자에도 멈추지 않는다"""
        for odd in ("²", "①", "36²", "٣٦", "㎡", "1" * 30):
            talk = Talk(later(question="SH 행복주택 2차 보증금은?"), written("표에 없습니다."))
            talk.state = {
                **empty(),
                "search": [{"notice": 1, "field": "housing_type", "value": odd}],
                "focus_doc_ids": ["93"],
            }
            self.assertEqual(talk.say("보증금은요?").action, "answer", odd)

    def test_state_only(self):
        """답을 쓰지 않고 상태만 만든다. 재는 데 쓴다"""
        talk = Talk(first(*SH2), write=False)
        got = talk.say("SH 행복주택 2차 보증금 얼마예요?")
        self.assertEqual(
            (got.text, got.state["focus_doc_ids"], len(talk.client.prompts)), ("", ["93"], 1)
        )
        self.assertEqual(read_state(got.state, talk.tools["catalog"]), (got.state, []))


class SettingsTest(unittest.TestCase):
    def test_first_turn_form_is_untouched(self):
        """첫 말과 앞에서 잰 답의 형식은 그대로다. 이어지는 말의 칸이 섞여 들어가지 않는다"""

        def fields(s):
            return set(s["output_config"]["format"]["schema"]["properties"])

        self.assertEqual(fields(SETTINGS), {"intent", "asked", "search", "applicant"})
        self.assertEqual(
            fields(FOLLOW_SETTINGS) - fields(SETTINGS),
            {"question", "who", "about", "picked", "more", "drop"},
        )
        self.assertEqual(fields(ANSWER) - fields(ANSWER_SETTINGS), {"check", "need", "look_for"})
        self.assertEqual(
            next(iter(ANSWER["output_config"]["format"]["schema"]["properties"])), "check"
        )  # 답보다 먼저 쓴다
        self.assertEqual((FOLLOW.count("{memory}"), FOLLOW.count("{question}")), (1, 1))


class WidenTest(unittest.TestCase):
    """공고 하나에 글 9개. 처음 질의는 1, 2, 3, …, 바꾼 질의는 9, 8, 7, …의 차례로 찾는다"""

    class Searcher:
        def search(self, query, k, doc_ids=None, method="hybrid"):
            order = (range(9, 0, -1) if method == "bm25" else (1, 5, 2, 8, 3)) if query else ()
            return [(0.5, self.chunk(doc_ids[0], n)) for n in order][:k]

        def chunk(self, d, n):
            return {"chunk_id": f"{d}-{n}", "doc_id": d, "pages": [n], "text_raw": f"글 {n}"}

        def after(self, chunk):
            d, n = chunk["chunk_id"].split("-")
            return self.chunk(d, int(n) + 1) if int(n) < 9 else None

        def rare(self, phrases, doc_id):
            return phrases[::-1]

    def given(self, ids, *more):
        return [e["chunk_id"] for e in text_evidence("질문", ids, self.Searcher(), *more)]

    def test_first_ones_stay(self):
        """처음 찾은 것은 그대로 두고, 이어지는 글은 그 글의 바로 뒤에, 바꾼 질의로 찾은 것은 맨 뒤에 둔다. 같은 글은 두 번 넘기지 않는다"""
        self.assertEqual(self.given(["93"], 3), ["93-1", "93-5", "93-2"])
        self.assertEqual(
            self.given(["93"], 3, "바꾼 질의", 2, 2),
            ["93-1", "93-5", "93-6", "93-2", "93-9", "93-8"],
        )  # 1의 다음인 2는 이미 있다
        self.assertEqual(
            self.given(["93"], 4, "", 2, 0), ["93-1", "93-5", "93-2", "93-8"]
        )  # 바꿀 말이 없으면 더하지 않는다
        self.assertEqual(
            self.given(["93"], 4, "바꾼 질의", 1, 4),
            ["93-1", "93-5", "93-6", "93-2", "93-3", "93-8", "93-9", "93-7"],
        )  # 이미 있는 글은 세지 않고 다음 것을 더한다

    def test_best_by_words_is_kept(self):
        """낱말로 찾은 1위는 섞은 순위에서 밀려도 맨 뒤에 넘긴다. 이미 있으면 더하지 않는다"""
        self.assertEqual(self.given(["93"], 3, "", 0, 0, 1), ["93-1", "93-5", "93-2", "93-9"])
        self.assertEqual(
            self.given(["93"], 3, "바꾼 질의", 2, 0, 1), ["93-1", "93-5", "93-2", "93-9", "93-8"]
        )
        self.assertEqual(len(self.given(["93", "94"], 3, "", 0, 0, 1)), 8)

    def test_rarest_word_gets_its_own_place(self):
        """바꾼 말 가운데 가장 드문 것으로 찾은 새 글 하나를 맨 뒤에 넘긴다. 정한 순위 안에 새 글이 없거나 바꿀 말이 없으면 더하지 않는다"""

        def find(query, *more, ids=("93",)):
            return [e["chunk_id"] for e in text_evidence(query, list(ids), self.Searcher(), *more)]

        self.assertEqual(
            find("은행 대출 서류요", 3, "", 0, 0, 0, 3), ["93-1", "93-5", "93-2", "93-9"]
        )
        self.assertEqual(
            find("은행 대출 서류요", 3, "바꾼 질의", 2, 0, 1, 3),
            ["93-1", "93-5", "93-2", "93-9", "93-8", "93-7"],
        )
        self.assertEqual(
            find("은행 대출 서류요", 3, "바꾼 질의", 2, 0, 1, 2),
            ["93-1", "93-5", "93-2", "93-9", "93-8"],
        )
        self.assertEqual(find("질문", 3, "", 0, 0, 0, 3), ["93-1", "93-5", "93-2"])
        self.assertEqual(len(find("은행 대출 서류요", 3, "", 0, 0, 0, 3, ids=("93", "94"))), 8)
        self.assertEqual(
            len(find("은행 대출 서류요", 3, "", 0, 0, 0, 3, ids=("92", "93", "94"))), 3
        )  # 셋부터는 더하지 않는다

    def test_each_notice_gets_its_own(self):
        """견주는 공고가 둘이면 둘 다 온전히 넘긴다. 셋부터는 둘일 때의 수를 고르게 나눈다"""
        two, four = (
            self.given(["93", "94"], 3, "바꾼 질의", 2, 1),
            self.given(["91", "92", "93", "94"], 3, "바꾼 질의", 2, 1),
        )
        self.assertEqual((len(two), sum(i.startswith("93") for i in two)), (10, 5))
        self.assertEqual(
            (len(four), {sum(i.startswith(d) for i in four) for d in ("91", "92", "93", "94")}),
            (12, {3}),
        )
        self.assertEqual(
            len(self.given(["93", "94"], 3)), 3
        )  # 더하는 수를 주지 않으면 앞 실험과 같다


if __name__ == "__main__":
    unittest.main()
