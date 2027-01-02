"""다시 찾기: 질의를 공고문의 말로 바꿔 아직 넘기지 않은 글을 더 찾고, 근거에 없는 값을 답에서 뺀다. LLM을 부르지 않는다.

언제 다시 찾는지는 conversation.take_turn이 정한다. 재는 규칙은 experiments/retry/rules.md에 있다.
"""

import re

from notice_rag.search import DEPTH, fuse
from notice_rag.values import items, unexplained_items

# 사람들이 쓰는 말 → 공고문에 적힌 말. 질문에 앞의 말이 있으면 뒤의 말을 질의에 더한다
NOTICE_WORDS = (
    (r"월세|다달이|달마다", "월임대료"),
    (r"보증금|목돈", "임대보증금"),
    (r"전세금|전세", "전세금액"),
    (r"시세", "시중 시세 임대조건"),
    (r"할증|재계약|갱신", "갱신계약 할증비율"),
    (r"직접\s*(?:가|방문)|찾아가|방문", "방문접수 현장접수 장소"),
    (r"인터넷|온라인|앱|핸드폰|휴대폰", "인터넷 모바일 청약"),
    (r"대신|대리", "대리인 위임장"),
    (r"몇\s*년|얼마나\s*(?:오래\s*)?살|오래\s*살|언제까지\s*살", "최대 거주기간"),
    (r"식구|가족이\s*\S+\s*명", "가구원수"),
    (r"아이|애기|애가|아기|딸|아들", "자녀"),
    (r"임신|배\s*속|뱃속", "태아"),
    (r"(?<![가-힣0-9])차(?:가|를|는|도|값)?(?=\s|$)|자동차|자가용", "자동차가액"),
    (r"재산|모은\s*돈|예금", "총자산가액"),
    (r"월급|연봉|버는|벌어|벌고|소득", "월평균소득"),
    (r"혼자|독립", "단독세대주 1인 가구"),
    (r"떨어지|대기|예비", "예비입주자"),
    (r"붙으면|당첨|발표", "당첨자 발표"),
    (
        r"서류|떼(?!어\s*(?:둔|두|놓|놨|논|준)\S*\s*(?:게|것|건|거|집|호|물량|몫|주택))|(?:등본|초본|증명)[^.?!\n]{0,20}떼",
        "제출서류",
    ),
    (r"시공|지은|건설사", "시공업체"),
    (r"주차", "주차대수 주차장"),
    (r"관리비", "관리비"),
    (r"취소|무르|철회", "취소 철회"),
    (r"이사|들어가는\s*날|입주", "입주예정"),
    (r"둘\s*다|하나씩|중복|겹쳐", "중복신청"),
    (r"동점|같은\s*점수", "동점자 추첨"),
    (r"점수|배점|가점", "배점 가점"),
    (
        r"집(?:을|이)?\s*(?:가진|갖고|갖은|가지고|있었|소유)|(?:집|아파트|빌라|주택)[^.?!\n]{0,25}?(?:팔았|팔고|(?<![가-힣])판\s|처분)",
        "주택을 소유 무주택자",
    ),
    (
        r"지하철|전철|(?<![지구권내영전현용광])역(?:까지|에서)|버스|걸어서|도보|(?:근처|주변)(?![^.?!\n]{0,12}시세)|가까[운이](?!\s*(?:친척|가족|시일|사이))",
        "소재지 주택위치",
    ),
    (r"대출|융자|버팀목|은행", "금융권 대출 기금대출"),
    (r"명단|(?:서류|심사)[^.?!\n]{0,12}(?:뽑|대상)", "서류심사대상자 서류제출대상자 발표"),
    (
        r"우편|등기로|(?:서류|동의서|증명서|등본|택배)[^.?!\n]{0,12}(?:부치|부쳐|보내)",
        "등기우편 제출",
    ),
    (
        r"(?:집|방|내부|실물)[^.?!\n]{0,15}?(?:보여\s*(?:주|준|줘)|볼\s*수\s*있)|(?:직접|미리|먼저|가서)\s*(?:가서\s*)?(?:보고\s*(?:싶|결정|계약|고르|정)|볼\s*수|봐도)|구경|둘러보|둘러볼",
        "주택개방 주택열람 주택공개",
    ),
)
# 물은 항목 → 그 내용이 든 절의 제목에 나오는 말
HEADINGS = {
    "공급 위치": "공급대상 주택위치 소재지",
    "유형과 대상": "공급대상 입주대상",
    "신청 자격과 예외": "신청자격 무주택세대구성원",
    "소득·자산 기준과 계산": "소득 자산 기준 산정방법",
    "보증금과 임대료": "임대조건 임대보증금 월임대료",
    "공급 호수": "공급호수 모집호수",
    "일정": "모집일정 신청접수 기간",
    "제출 서류": "제출서류 구비서류 발급처",
    "신청 방법": "신청방법 신청접수 장소",
    "단지와 시설": "단지 시설 주택성능등급",
    "공고 사이의 비교": "",
}
SENTENCE = re.compile(r"(?<=[가-힣)][.!?])\s+")  # `2027. 1. 12.`의 점에서는 자르지 않는다


def words_of(question):
    """질문의 말을 공고문의 말로 하나씩 바꾼 것 → [바꾼 말]. plain_query는 이것을 모두 섞고, 여기서는 섞지 않는다."""
    return list(dict.fromkeys(new for old, new in NOTICE_WORDS if re.search(old, question)))


def plain_query(question, asked=()):
    """질문의 말을 공고문의 말로 바꾼 질의. 질문의 말은 빼고 바꾼 말과 절의 제목만 남긴다."""
    words = words_of(question) + [HEADINGS.get(a, "") for a in asked]
    return " ".join(dict.fromkeys(w for text in words for w in text.split()))


def search_again(searcher, question, query, doc_ids, shown, k):
    """바꾼 질의로 찾은 것과 처음 질의의 다음 순위를 합쳐, 아직 넘기지 않은 청크를 k개까지 → [(점수, 청크)]. 공고마다 찾아 번갈아 담는다."""
    lists = []
    for d in doc_ids:
        rankings = [
            searcher.search(question, DEPTH, [d], "bm25"),
            searcher.search(question, DEPTH, [d]),
        ] + ([searcher.search(query, DEPTH, [d])] if query else [])
        fresh = [[(s, c) for s, c in ranking if c["chunk_id"] not in shown] for ranking in rankings]
        lists.append(fuse(fresh, k))
    found = {}
    for rank in range(max(map(len, lists), default=0)):
        for one in lists:
            if rank < len(one):
                found.setdefault(one[rank][1]["chunk_id"], one[rank])
    return list(found.values())[:k]


def drop_unsupported(answer, sources, said=()):
    """근거에 없는 값이 든 문장을 뺀다 → (남은 답, 뺀 문장). said는 셈의 재료로 쓸 사용자의 말이다. 값만 지우면 뜻이 달라질 수 있어 문장을 통째로 뺀다."""
    cut = []
    while bad := {
        i[:2] for i in unexplained_items(answer, sources, said)
    }:  # 셈의 앞쪽을 빼면 셈한 값의 근거도 사라지므로 남은 답을 다시 본다
        lines, before = [], len(cut)
        for line in answer.split("\n"):
            kept = []
            for sentence in SENTENCE.split(line):
                (cut if any(i[:2] in bad for i in items(sentence)) else kept).append(sentence)
            lines += [" ".join(kept)] if any(kept) or not line.strip() else []
        answer = "\n".join(lines).strip()
        if len(cut) == before:  # 뺄 문장을 찾지 못했다
            return "", [*cut, answer]
    return answer, cut
