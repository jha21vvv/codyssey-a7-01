"""한 공고의 단지 둘이나 셋을 물으며 시작하는 무작위 대화를 돌려, 멈추지 않는지, 말한 단지가 말없이 빠지지 않는지, 상태가 다시 읽히는지 본다. LLM을 부르지 않는다.

    python experiments/retry/random_talks.py 코드의_뿌리 [대화의 수] [씨앗]

조건은 표에 있는 이름으로 지어내고, 답은 가짜 클라이언트가 한다. 고치기 전의 코드는 `git archive`로 저장소 밖에 풀어 그 뿌리를 준다.
떼어 둔 공고의 표는 비어 있어 나오지 않는다.
"""

import json
import random
import re
import sys
from datetime import date

ROOT = sys.argv[1]
sys.path[:0] = [f"{ROOT}/src", f"{ROOT}/tests"]
sys.stdout.reconfigure(encoding="utf-8")

import notice_rag  # noqa: E402
from notice_rag.conversation import take_turn  # noqa: E402
from notice_rag.memory import LIMIT, read_state, size  # noqa: E402
from notice_rag.notices import Catalog, squeeze  # noqa: E402
from test_conversation import FakeSearcher, first, later, written  # noqa: E402
from test_understand import FakeClient  # noqa: E402

RENT = "보증금과 임대료"
CATALOG = Catalog(as_of=date(2027, 1, 1))
HOMES = {d: [r for r in rows if r["status"] == "ok" and r["complex_name"]] for d, rows in CATALOG.supply.items()}
MANY = sorted(d for d, rows in HOMES.items() if len({r["complex_name"] for r in rows}) > 1)          # 단지가 둘 이상인 공고


def complexes(rng, doc_id):
    """그 공고의 단지 둘이나 셋과, 단지마다 따로 말한 주택형, 지역, 보증금의 한도. 공고의 이름은 한 단지에만 붙는다"""
    names = sorted({r["complex_name"] for r in HOMES[doc_id]})
    names = rng.sample(names, min(len(names), rng.choice((2, 2, 3))))
    rows = []
    for n, name in enumerate(names, 1):
        home = rng.choice([r for r in HOMES[doc_id] if r["complex_name"] == name])
        rows.append((n, "complex", name, name))
        rows += [(n, f, home[c], home[c]) for f, c, often in (("housing_type", "housing_type", 0.4), ("region", "district", 0.3)) if home[c] and rng.random() < often]
        rows += [(n, "deposit_max", "50000000원", "5천만 원")] * (rng.random() < 0.15)
    notice, n = CATALOG.notices[doc_id], rng.randint(1, len(names))
    return rows + [(n, f, v, v) for f, v in (("agency", notice.agency), ("category", notice.series[1]), ("round", notice.round)) if v]


def follow(rng, state):
    """이어지는 말에서 뽑은 조건과 고른 공고"""
    seen = state["candidate_doc_ids"] + state["focus_doc_ids"] + state["recent_doc_ids"]
    rows = rng.choice(([], [(1, "housing_type", "29형", "29형")], [(1, "region", "강남구", "강남구")], [(1, "round", "2차", "2차")],
                       [(1, "agency", "SH", "SH"), (1, "category", "행복주택", "행복주택")], complexes(rng, rng.choice(MANY))[:1], complexes(rng, rng.choice(MANY))))
    return rows, [rng.choice(seen)] if seen and rng.random() < 0.25 else []


def main(count=600, seed=1):
    rng, turns, biggest, lost, asked_of, missing = random.Random(int(seed)), 0, 0, 0, 0, []
    for _ in range(int(count)):
        state = None
        for turn in range(rng.randint(1, 4)):
            asked = rng.choice(((RENT,), ("공급 위치",), (RENT, "일정"), ("신청 자격과 예외",)))
            person = [("본인", "group", "청년", "청년")] * (rng.random() < 0.2)
            rows, picked = (complexes(rng, rng.choice(MANY)), []) if not turn else follow(rng, state)
            text = " ".join(dict.fromkeys([r[3] for r in rows] + [p[3] for p in person])) + " 알려 주세요"
            if turn:
                intent = rng.choice(("notice_content", "eligibility", "compare_notices", "find_notices"))
                heard = later(*rows, asked=asked, intent=intent, person=person, question=text, about=rng.choice(("same", "other")), picked=picked)
            else:
                intent = rng.choice(("notice_content", "notice_content", "eligibility"))
                heard = first(*rows, asked=asked, intent=intent, person=person)
            client = FakeClient(heard, written("답입니다."), written("답입니다."))
            got = take_turn(text, state, client=client, catalog=CATALOG, searcher=FakeSearcher(), hide=None)
            turns += 1
            state = json.loads(json.dumps(got.state))
            biggest = max(biggest, size(state))
            again, dropped = read_state(state, CATALOG)
            lost += bool(dropped) or any(again[k] != state[k] for k in state if k != "question")
            if not turn and intent == "notice_content" and asked[0] == RENT and got.action == "answer":
                asked_of += 1
                evidence = client.prompts[1].split("## 찾은 근거")[1]
                if not re.search("앞의 [0-9]+개만|표에서 찾지 못함", evidence):          # 줄이 많아 자른 것과 맞는 줄이 없다고 적은 것은 말없이 빠진 것이 아니다
                    missing += [(got.doc_ids, r[2]) for r in rows if r[1] == "complex" and squeeze(r[2]) not in squeeze(evidence)]
    print(f"코드: {notice_rag.__file__}\n대화 {count}개, 차례 {turns}개가 멈추지 않고 돎. 가장 큰 상태 {biggest}/{LIMIT}바이트, 다시 읽을 때 달라진 상태 {lost}개")
    print(f"단지 둘이나 셋의 보증금을 물어 답으로 간 첫 차례 {asked_of}개 가운데 근거에 없고 없다고도 적지 않은 단지 {len(missing)}개", *missing[:3], sep="\n")


if __name__ == "__main__":
    main(*sys.argv[2:])
