"""떼어 둔 공고가 어디의 집인지 드러나는지 센다. 값은 찍지 않고 수만 찍는다. LLM은 부르지 않고, 조건을 바르게 뽑았다고 친다.

    python experiments/agent/leak.py [저장소]          # 고치기 전(e08004e, 명령줄은 7d0a64b)과 견주려면 그 판을 풀어 둔 폴더를 적는다

MCP와 화면이 쓰는 Service와, 명령줄이 쓰는 take_turn을 따로 센다.

- 찾기: `2026-12-21에 나온 ○○구 공고 찾아줘`의 답에 그 공고가 나오는지로 그 구에 집이 있는지 맞힐 수 있는가
- 되묻기: 신청할 수 있는지 물었을 때 되묻는 말이 그 구에 집이 있는지에 따라 달라지는가
- 단지: 공고 이름에 없는 단지를 물었을 때 그 공고로 정해지는가
- 견주기: 다른 공고(08번)와 견줄 때 떼어 둔 공고의 줄 수나 쪽이 나오는가

마지막에는 글을 찾는 명령줄(python -m notice_rag.search)에 떼어 둔 공고의 글이 나오는지 센다. 색인이 있어야 한다.
"""
import contextlib
import io
import re
import sys
from collections import defaultdict
from datetime import date
from pathlib import Path

REPO = Path(sys.argv[1] if len(sys.argv) > 1 else Path(__file__).parents[2]).resolve()
sys.path[:0] = [str(REPO / "src"), str(REPO / "tests")]
from notice_rag.conversation import take_turn  # noqa: E402
from notice_rag.notices import Catalog, read_table, squeeze  # noqa: E402
from notice_rag.service import Service, blocked  # noqa: E402
from test_conversation import FakeSearcher, first, written  # noqa: E402
from test_understand import FakeClient  # noqa: E402

DAY = date(2027, 1, 1)
DISTRICTS = [f"{g}구" for g in "강남 강동 강북 강서 관악 광진 구로 금천 노원 도봉 동대문 동작 마포 서대문 서초 성동 성북 송파 양천 영등포 용산 은평 종로 중랑".split()] + ["중구"]


def by_service():
    service = Service(None, Catalog(as_of=DAY), FakeSearcher(), DAY)

    def ask(question, client):
        service.client = client
        got = service.ask(question)
        return got["action"], got["text"]

    return ask


def by_command_line():
    catalog = Catalog(as_of=DAY)

    def ask(question, client):
        got = take_turn(question, client=client, catalog=catalog, searcher=FakeSearcher())
        return got.action, got.text

    return ask


def count(way, run):
    truth, homes = Catalog(as_of=DAY), defaultdict(list)
    for row in read_table("supply"):                                  # Catalog의 표는 비어 있으므로 파일에서 바로 읽는다
        homes[row["doc_id"]].append(row)
    ask = lambda question, *search, **more: run(question, FakeClient(first(*((1, *row) for row in search), **more), written("답")))
    pairs = there = told = named = settled = counted = 0
    replies = {True: set(), False: set()}                             # 되묻는 말에서 구의 이름을 지운 것
    for d in sorted(blocked()):
        notice = truth.notices[d]
        day = notice.announced.isoformat()
        alone = sum(n.announced == notice.announced for n in truth.notices.values()) == 1          # 같은 날 나온 다른 공고 때문에 갈린 것은 세지 않는다
        for district in DISTRICTS:
            got = ask(f"{day}에 나온 {district} 공고 찾아줘. 청년이에요", ("announced", day, day), ("region", district, district), intent="find_notices", asked=(), person=(("본인", "group", "청년", "청년"),))
            shown, real = notice.name in got[1] and "찾지 못" not in got[1], any(r["district"] == district for r in homes[d])
            pairs, there, told = pairs + 1, there + real, told + (shown and real)
            got = ask(f"{day}에 나온 {district} 공고에 신청할 수 있나요?", ("announced", day, day), ("region", district, district), intent="eligibility", asked=())
            if alone:
                replies[real].add((d, got[1].replace(district, "")))
            both = [(n, f, v, v) for n, when in ((1, day), (2, "2026-12-23")) for f, v in (("announced", when), ("region", district))]
            client = FakeClient(first(*both, intent="compare_notices", asked=("공급 호수",)), written("답"))
            counted += real and bool(re.search(r"답할 줄 \d+개", run(f"{day}에 나온 공고와 2026-12-23에 나온 공고의 {district} 호수를 견줘 주세요", client)[1]))
        for name in {r["complex_name"] for r in homes[d] if len(r["complex_name"]) > 1 and squeeze(r["complex_name"]) not in squeeze(notice.title)}:
            got = ask(f"{name} 보증금 얼마예요?", ("complex", name, name))
            named, settled = named + 1, settled + (got[0] == "held")
    print(f"## {way}\n찾기: 물은 것 {pairs}, 그 구에 집이 있는 것 {there}, 그 가운데 드러난 것 {told}")
    seen = [{(real, words) for real in replies for doc, words in replies[real] if doc == d} for d in {doc for some in replies.values() for doc, _ in some}]
    both = [s for s in seen if len({real for real, _ in s}) == 2]     # 집이 있는 구와 없는 구가 모두 있는 공고
    print(f"되묻기: 그날 하나뿐인 공고 {len(both)}개 가운데 집이 있는 구에서만 다른 말이 나온 것 {sum(len({w for _, w in s}) > 1 for s in both)}")
    print(f"견주기: 집이 있는 구에서 줄 수가 나온 것 {counted}/{there}")
    print(f"단지: 물은 것 {named}, 그 공고로 정해진 것 {settled}")


def count_search():
    """찾기 명령줄이 찍은 줄 가운데 떼어 둔 공고의 것. 모델 없이 BM25로만 본다."""
    from notice_rag import search
    searcher = search.Searcher.load()
    search.Searcher.load = lambda strategy: searcher

    def shown(*words):
        out, sys.argv = io.TextIOWrapper(io.BytesIO(), encoding="utf-8"), ["search", *words, "--method", "bm25"]
        with contextlib.redirect_stdout(out), contextlib.suppress(SystemExit):
            search.main()
        out.flush()
        found = re.findall(r"^\d+\. \S+ (\d+)-", out.buffer.getvalue().decode("utf-8"), re.M)
        return len(found), sum(d in blocked() for d in found)

    alone = [shown("신청 자격과 보증금", "--doc", d)[1] for d in sorted(blocked())]
    whole, held = shown("청년 매입임대 보증금 얼마예요?", "-k", "30")
    print(f"## 글을 찾는 명령줄\n공고 번호를 댐: 글이 나온 공고 {sum(map(bool, alone))}/{len(alone)}\n번호를 대지 않음: {whole}줄 가운데 떼어 둔 공고의 것 {held}")


if __name__ == "__main__":
    count("MCP와 화면", by_service())
    count("명령줄", by_command_line())
    count_search()
