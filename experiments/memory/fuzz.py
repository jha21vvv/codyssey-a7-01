"""지어낸 대화를 이어 넣어 멈추거나 새는 곳을 찾는다. LLM을 부르지 않는다. 검토한 AI가 쓴 것을 다듬었다.

    python experiments/memory/fuzz.py [--talks 600] [--seed 7]

진짜 공고 목록에, 아무렇게나 고른 조건과 말을 LLM이 뽑은 것처럼 넣는다. 말이 되는 대화가 아니므로 답이 맞는지는 보지 않는다.
보는 것: 멈춤, 2KB를 넘은 상태, 사용자의 말이 통째로 든 상태, 떼어 둔 공고의 글이나 그 공고에만 있는 단지 이름이 LLM에 간 것, 세 번 연달아 물은 것, 돌려준 상태를 다시 읽으면 달라지는 것(물은 항목의 순서는 뺀다).
"""
import argparse
import json
import random
import re
import sys
import traceback
from collections import Counter
from types import SimpleNamespace

from measure import AS_OF, HELD
from notice_rag.conversation import take_turn
from notice_rag.memory import LIMIT, read_state, size
from notice_rag.notices import Catalog
from notice_rag.understand import APPLICANT, CATEGORIES, GROUPS, INTENTS, SEARCH, TOPICS, WHOSE

NOTICE_ROWS = [("agency", "SH"), ("agency", "LH"), *(("category", c) for c in CATEGORIES), *(("round", r) for r in ("1차", "2차", "3차", "4차", "5차", "하반기", "이전", "최근")),
               ("announced", "2026"), ("announced", "2025"), ("announced", "작년"), ("announced", "2026-06"), ("complex", "공릉"), ("complex", "가좌"), ("complex", "없는단지"), ("complex", "크로시티"),
               ("region", "강남구"), ("region", "노원구"), ("region", "세종시"), ("housing_type", "29형"), ("housing_type", "36㎡"), ("deposit_max", "50000000원"), ("rent_max", "300000원"),
               ("status", "접수 예정"), ("status", "접수 중")]
PERSON_ROWS = [("age", "29세"), ("age", "70세"), ("age", "1998년생"), ("housing", "무주택"), ("housing", "유주택"), ("residence", "강서구"), *(("group", g) for g in GROUPS), ("rank", "1순위"),
               ("income", "월 3000000원"), ("income", "80%"), ("income", "있음"), ("assets", "100000000원"), ("car", "없음"), ("household_size", "3명"), *(("marital", m) for m in ("미혼", "기혼", "예비부부", "이혼·사별")),
               ("married_for", "3년"), ("married_for", "2015-03"), ("children", "1명"), ("children", "임신 중"), ("child_age", "4세"), ("savings", "24회"), ("head", "세대주"), ("gender", "남")]
WORDS = ("그럼 {}", "아까 {}", "{}는요?", "{} 신청할 수 있나요?", "{} 몇 순위예요?", "{} 언제 접수해요?", "다시 {}", "{} 전세형", "{} 견주면요?", "{} 넣어서요", "어머니가 {} 신청하시면")
bare = lambda text: re.sub(r"[\W_]", "", text)
in_order = lambda state: {**state, "question": {**state["question"], "asked": sorted(state["question"]["asked"])}}


class FakeSearcher:
    def search(self, question, k, doc_ids=None, method="hybrid"):
        return [(0.5, {"chunk_id": f"{d}-{n}", "doc_id": d, "pages": [n], "text": f"본문조각{d}번", "text_raw": f"본문조각{d}번"}) for d in doc_ids or [] for n in (1, 2)][:k]


class FakeClient:
    """받은 지시문을 적어 두고 정한 답을 차례로 돌려준다"""

    def __init__(self, *answers):
        self.answers, self.prompts, self.messages = list(answers), [], SimpleNamespace(create=self.create)

    def create(self, **kwargs):
        self.prompts.append(kwargs["messages"][0]["content"])
        answer = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
        return SimpleNamespace(content=[SimpleNamespace(type="text", text=json.dumps(answer, ensure_ascii=False))], stop_reason="end_turn", usage=SimpleNamespace(input_tokens=1, output_tokens=1))


def made_up(rng, state):
    """→ (말, LLM이 뽑은 것처럼 만든 조건)"""
    search = [(rng.choice([1, 1, 1, 2, 2, 3]), *x) for x in rng.sample(NOTICE_ROWS, rng.choice([0, 0, 1, 1, 2, 3]))]
    person = [(rng.choice(WHOSE), *x) for x in rng.sample(PERSON_ROWS, rng.choice([0, 0, 1, 2, 3]))]
    text = rng.choice(WORDS).format(" ".join(x[-1] for x in search + person) or "그거")
    shown = [d for k in ("candidate_doc_ids", "focus_doc_ids", "recent_doc_ids") for d in (state or {}).get(k, [])]
    return text, {"intent": rng.choice(INTENTS), "asked": rng.sample(TOPICS, rng.choice([0, 1, 1, 2])),
                  "search": [{"notice": n, "field": f, "value": v, "source_text": v} for n, f, v in search], "applicant": [{"whose": w, "field": f, "value": v, "source_text": v} for w, f, v in person],
                  "question": rng.choice(["", text, "그 공고의 물음은 무엇인가요?"]), "who": rng.choice(["본인", "본인", "부모", "가구", "배우자", "자녀", "이상한"]), "about": rng.choice(["same", "other"]),
                  "picked": rng.sample(shown, min(len(shown), rng.choice([0, 0, 1, 2]))), "more": rng.choice([[], [], ["공고 region"], ["공고 round"], ["자녀 child_age"]]),
                  "drop": rng.choice([[], [], [f"공고 {rng.choice(list(SEARCH))}: {text[:3]}"], [f"본인 {rng.choice(list(APPLICANT))}: {text[:3]}"]])}


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--talks", type=int, default=600)
    parser.add_argument("--seed", type=int, default=7)
    args = parser.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    rng, catalog, seen, crashed, biggest = random.Random(args.seed), Catalog(as_of=AS_OF), Counter(), Counter(), 0
    names = {d: {h["complex_name"] for h in catalog.supply[d] if h["complex_name"]} for d in catalog.notices}
    known = {n for d, some in names.items() if d not in HELD for n in some}
    only_held = {n for d in HELD for n in names[d] if len(n) >= 5 and not any(n in k for k in known)}          # 이름은 찍지 않고 LLM에 갔는지만 센다
    for _ in range(args.talks):
        state, in_a_row = None, 0
        for _ in range(rng.randrange(3, 9)):
            text, raw = made_up(rng, state)
            answer = {"answer": "답 1,234만 원", "used": [1, 99], "status": rng.choice(["answered", "need_info", "not_found"]), "need": rng.choice([[], ["소득"], ["그 밖의 조건"], ["나이", "공고"]])}
            client = FakeClient(raw, answer)
            seen["차례"] += 1
            try:
                reply = take_turn(text, state, client=client, catalog=catalog, searcher=FakeSearcher(), hide=HELD)
            except Exception as error:
                crashed[f"{type(error).__name__}: {traceback.format_exc().strip().splitlines()[-2].strip()[:120]}"] += 1
                break
            state = json.loads(json.dumps(reply.state, ensure_ascii=False))
            in_a_row = in_a_row + 1 if reply.action == "ask" else 0
            biggest = max(biggest, size(state))
            seen["2KB를 넘음"] += size(state) > LIMIT
            seen["말이 통째로 듦"] += len(bare(text)) > 6 and bare(text) in bare(state["question"]["text"])
            seen["떼어 둔 공고가 LLM에 감"] += any(n in p for p in client.prompts for n in (*only_held, *(f"본문조각{d}번" for d in HELD)))
            seen["세 번 연달아 물음"] += in_a_row > 2
            again, lost = read_state(state, catalog)
            seen["다시 읽으면 달라짐"] += bool(lost) or in_order(again) != in_order(state)
    print(f"차례 {seen.pop('차례'):,}, 멈춤 {sum(crashed.values())}, " + ", ".join(f"{k} {v}" for k, v in seen.items()) + f", 가장 큰 상태 {biggest:,}바이트")
    for why, count in crashed.most_common():
        print(count, why)


if __name__ == "__main__":
    main()
