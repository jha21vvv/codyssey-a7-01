"""이어지는 대화에서 조건 기억하기. 상태를 검사하고 합치는 일은 모두 코드가 한다. LLM을 부르지 않는다 (D-009, D-010).

상태는 서버에 두지 않고 부르는 쪽과 JSON으로 주고받는다. 모양은 docs/kjs83036/DESIGN.md에 있다. 대화는 쌓지 않고, 마지막 물음만 한 줄로 둔다 (D-027).
- read_state: 받은 상태를 검사한다. 밖에서 온 값이라 아는 칸과 아는 값만 남기고 나머지는 버린다.
- view: LLM에 넘길 글. 새 말만으로 `그럼 거기는?`을 풀 수 있게 한다.
- remember: 새 말에서 뽑은 것을 앞의 상태에 합친다. 화제가 바뀌면 앞 공고를 가리키던 조건을 버린다 (D-028).
- next_state: 답하거나 물은 뒤의 새 상태. 2KB를 넘지 않는다.
"""

import json
import re
from dataclasses import dataclass, field
from itertools import combinations

from notice_rag.asking import (
    BOTH_EARN,
    COMPARE_ON,
    COMPARE_WITH,
    COMPARING,
    EARNERS,
    HOUSING,
    MAX_ASKS,
    MEMBERS,
    NAME_WORDS,
    NOTICE,
    PERSONAL,
    REGION,
    SHOW,
    SPOUSE_INCOME,
    WHAT,
    label,
)
from notice_rag.notices import GU_LIKE_DONG, at_complex, in_region
from notice_rag.understand import (
    APPLICANT,
    APPLIERS,
    INTENTS,
    NOTICE_PART,
    SEARCH,
    SELF,
    TOPICS,
    WHOSE,
    normalize,
    squeeze,
)

VERSION, LIMIT = 1, 2048  # 상태의 판, 상태의 가장 큰 크기(빈칸 없는 JSON의 UTF-8 바이트)
RAW_LIMIT = 16_384  # 받은 글이 이보다 길면 읽지 않는다
VALUE_LENGTH, QUESTION_LENGTH, RECENT, MANY = 40, 100, 4, 60
OTHER = "그 밖의 조건"
MORE = (
    "자산",
    "자동차",
    MEMBERS,
    "세대주 여부",
    "성별",
    SPOUSE_INCOME,
    OTHER,
)  # 답을 쓰다가 더 물을 수 있는 것
ITEMS = (
    NOTICE,
    COMPARE_WITH,
    COMPARE_ON,
    WHAT,
    REGION,
    *PERSONAL,
    *MORE,
    EARNERS,
)  # 맞벌이 여부는 코드만 묻는다. 답 쓰는 LLM이 고르는 MORE에는 넣지 않는다
# 공고를 가리키는 조건과, 화제가 바뀌면 함께 버릴 것. 지역과 예산은 사람이 찾는 것이라 남긴다
POINTERS = ("category", "agency", "round", "announced", "status", "complex")
PLACES = ("region", "complex")
OF_HOMES = {
    "region",
    "complex",
    "housing_type",
    "deposit_max",
    "rent_max",
}  # 공고가 아니라 그 안의 집을 가리키는 조건
BY_COMPLEX = OF_HOMES - {"complex"}  # 그 가운데 단지마다 다르게 말할 수 있는 것
NAMES = {*POINTERS} - {
    "status"
}  # 어느 공고인지를 말한 것. 접수 상태만으로는 공고를 부른 것이 아니다
WITH_SERIES = ("round", "announced", "status", "complex", "housing_type")
LOOSEN = (
    ("status",),
    ("announced",),
    ("complex", "housing_type"),
    ("round",),
    ("category",),
    ("agency",),
)  # 맞는 공고가 없으면 앞의 것을 가장 적게 놓는다. 같은 수면 앞에 적은 것부터다
BACK = re.compile(
    r"아까|앞에|앞서|전에|처음|먼저|원래|다시|돌아|첫|예전|이전|저번|[12]번|번째"
)  # 그 앞에 본 공고로 돌아가는 말
HERE = re.compile(r"거기|거긴|여기|여긴|이거|이\s*(?:공고|집|단지)")  # 지금 보는 공고를 가리키는 말
AMONG = re.compile(r"(?:이|그|저|위)\s*(?:중|가운데|것들)")  # 방금 보인 공고를 한꺼번에 가리키는 말
FIXING = re.compile(r"아니|말고|잘못|대신")  # 고쳐 말하는 말
PHONE = re.compile(r"01\d[-\s.]?\d{3,4}[-\s.]?\d{4}|\d{6}\s*-\s*\d{7}|0\d{1,2}-\d{3,4}-\d{4}")
MORE_TOO = re.compile(r"넣어|더해|추가|함께|같이|까지")  # 견주던 것에 하나를 더하는 말
NOT_THIS = r"(?!\S*\s*(?:말고|아니|빼|제외))"
PAIR = {"본인", "배우자", "가구"}
ONE_PERSON = {
    "marital",
    "married_for",
    "children",
    "household_size",
}  # 본인과 가구 가운데 누구의 것으로 적어도 같은 값
UNCLEAR, COMPARE, FIND = "unclear", "compare_notices", "find_notices"
ABOUT = {"eligibility": "신청할 수 있는지", FIND: "맞는 공고 찾기", COMPARE: "공고 견주기"}


def bare(text):
    return re.sub(r"[\W_]", "", text)


def empty():
    return {
        "version": VERSION,
        "applicant": [],
        "search": [],
        "focus_doc_ids": [],
        "candidate_doc_ids": [],
        "recent_doc_ids": [],
        "asked_fields": [],
        "ask_count": 0,
        "asking": [],
        "question": {"text": "", "intent": UNCLEAR, "asked": [], "who": "본인"},
    }


def size(state):
    return len(json.dumps(state, ensure_ascii=False, separators=(",", ":")).encode())


def started(state):
    """앞에서 나눈 이야기가 있는지. 없으면 첫 말로 읽는다."""
    return bool(
        state["applicant"] or state["search"] or state["question"]["text"] or state["focus_doc_ids"]
    )


# ---- 받은 상태 검사


def one_line(value, length):
    """한 줄의 짧은 글만 받는다. 아니면 빈 글"""
    return (
        value.strip()
        if isinstance(value, str) and len(value) <= length and value.isprintable()
        else ""
    )


def read_rows(rows, owner, fits_owner, fields):
    """→ (쓸 줄, 버린 수). 값은 뽑을 때와 같은 검사를 다시 거친다."""
    kept, rows = [], rows if isinstance(rows, list) else []
    for r in rows[:MANY]:
        name = r.get("field") if isinstance(r, dict) else None
        if (
            not isinstance(name, str)
            or name not in fields
            or not fits_owner(r.get(owner))
            or not one_line(r.get("value"), VALUE_LENGTH)
        ):
            continue
        clean = {owner: r[owner], "field": name, "value": normalize(name, r["value"])}
        if clean["value"] and clean not in kept:
            kept.append(clean)
    return kept, len(rows) - len(kept)


def read_state(raw, catalog):
    """받은 상태(사전이나 JSON 글, 없으면 None) → (쓸 상태, 버린 것을 적은 글 목록). 어떤 값이 와도 멈추지 않는다."""
    state, lost = empty(), []
    if raw is None or raw == "" or raw == {}:
        return state, lost
    if isinstance(raw, (str, bytes)):
        try:
            raw = json.loads(raw) if len(raw) <= RAW_LIMIT else None
        except (ValueError, RecursionError):
            raw = None
    if (
        not isinstance(raw, dict)
        or raw.get("version") != VERSION
        or isinstance(raw["version"], bool)
    ):
        return state, ["앞의 상태를 읽을 수 없어 새 대화로 시작한다"]

    def whose(w):
        return isinstance(w, str) and w in WHOSE

    def number(n):
        return isinstance(n, int) and not isinstance(n, bool) and 1 <= n <= SHOW

    state["applicant"], bad = read_rows(raw.get("applicant"), "whose", whose, APPLICANT)
    state["search"], worse = read_rows(raw.get("search"), "notice", number, SEARCH)
    if bad + worse:
        lost.append(f"앞의 조건 {bad + worse}개는 읽을 수 없어 버린다")

    def known(name, allowed, most):
        return (
            list(
                dict.fromkeys(x for x in raw.get(name) or [] if isinstance(x, str) and x in allowed)
            )[:most]
            if isinstance(raw.get(name), list)
            else []
        )

    for name, most in (
        ("focus_doc_ids", SHOW),
        ("candidate_doc_ids", SHOW),
        ("recent_doc_ids", RECENT),
    ):
        state[name] = known(name, catalog.notices, most)
        if isinstance(raw.get(name), list) and len(state[name]) < len(raw[name]):
            lost.append("앞에서 본 공고 가운데 읽을 수 없는 것을 버린다")
    state["asked_fields"], state["asking"] = (
        known("asked_fields", ITEMS, len(ITEMS)),
        known("asking", ITEMS, len(ITEMS)),
    )
    count = raw.get("ask_count")
    state["ask_count"] = (
        min(max(count, 0), MAX_ASKS)
        if isinstance(count, int) and not isinstance(count, bool)
        else 0
    )
    q = raw.get("question")
    if isinstance(q, dict):

        def choice(name, allowed, other):
            return q[name] if isinstance(q.get(name), str) and q[name] in allowed else other

        state["question"] = {
            "text": one_line(q.get("text"), QUESTION_LENGTH),
            "intent": choice("intent", INTENTS, UNCLEAR),
            "asked": [t for t in TOPICS if isinstance(q.get("asked"), list) and t in q["asked"]],
            "who": choice("who", APPLIERS, "본인"),
        }
    state, forgotten = shrink(
        state
    )  # 우리가 만든 상태는 LIMIT을 넘지 않는다. 넘으면 밖에서 늘린 것이다
    return state, list(
        dict.fromkeys(lost + ["상태가 너무 커서 오래된 조건을 버린다"] * bool(forgotten))
    )


# ---- LLM에 넘길 글


def view(state, catalog):
    """→ 이어지는 말을 읽을 때 함께 줄 글. 사용자의 앞 말은 없다."""
    q, groups = state["question"], sorted({r["notice"] for r in state["search"]})

    def names(ids):
        return "; ".join(f"[{d}] {label(catalog, d)}" for d in ids) or "없음"

    def pairs(rows):
        return ", ".join(f"{r['field']}={r['value']}" for r in rows)

    lines = [f"- 지금 보는 공고: {names(state['focus_doc_ids'])}"]
    if state["candidate_doc_ids"]:
        lines.append(f"- 방금 차례대로 보인 공고: {names(state['candidate_doc_ids'])}")
    if state["recent_doc_ids"]:
        lines.append(f"- 그 앞에 본 공고: {names(state['recent_doc_ids'])}")
    lines.append(
        f"- 앞의 물음(조건을 뺀 것이라 군데군데 비어 있을 수 있다): {q['text'] or '없음'} (intent={q['intent']}, asked={', '.join(q['asked']) or '없음'}, who={q['who']})"
    )
    lines.append(f"- 방금 되물은 것: {', '.join(state['asking']) or '없음. 앞의 물음에는 답했다'}")
    lines += [
        f"- 찾는 공고의 조건{f' {n}번' if len(groups) > 1 else ''}: {pairs([r for r in state['search'] if r['notice'] == n])}"
        for n in groups
    ]
    people = [w for w in WHOSE if any(r["whose"] == w for r in state["applicant"])]
    lines.append(
        "- 사람의 조건: "
        + (
            "; ".join(
                f"{w} {pairs([r for r in state['applicant'] if r['whose'] == w])}" for w in people
            )
            or "없음"
        )
    )
    return "\n".join(lines)


def brief(question, rows=()):
    """말에서 물은 문장만 남기고, 조건을 말한 토막은 뺀다. 조건은 따로 기억하고, 나중에 고쳐 말하면 이 글이 틀리기 때문이다. 사용자의 말이 통째로 남지 않는 까닭이기도 하다."""
    asks = [s for s in re.split(r"(?<=[?!.])\s+|\n+", question.strip()) if "?" in s] or [
        question.strip()
    ]
    text = re.sub(
        r"\d{2,4}-\d{3,4}-\d{4}|\d{6,}\S*", " ", " ".join(asks)
    )  # 전화번호와 주민등록번호
    for part in sorted(
        {r["source_text"] for r in rows if r.get("source_text")}, key=len, reverse=True
    ):
        text = text.replace(part, " ")
    text = " ".join(re.sub(r"[^\w\s?!.,·ⅠⅡ㎡%~()-]", " ", text).split()).strip(" ,.")
    return (
        text if len(text) <= QUESTION_LENGTH else ""
    )  # 잘라 두면 사람의 이야기가 물음인 것처럼 남는다


def question_text(said, text, heard, intent, asked):
    """상태에 남길 물음. 사용자의 말이 그대로 들어 있으면 조건을 뺀 물음으로, 그래도 그대로면 무엇을 물었는지만 적는다."""

    def whole(t):
        return not bare(t) or bare(said) and bare(said) in bare(t)

    solved = PHONE.sub("", text)
    for kept in (
        "" if whole(text) else one_line(solved[:QUESTION_LENGTH], QUESTION_LENGTH),
        brief(said, heard["applicant"] + heard["search"]),
    ):
        if not whole(kept):
            return kept
    return (
        ""
        if intent == UNCLEAR
        else "물은 것: " + ", ".join(dict.fromkeys([*asked, *filter(None, [ABOUT.get(intent)])]))
    )


# ---- 사람의 조건 합치기


def key(row):
    """같은 값을 가리키는 칸. 혼인과 자녀는 본인과 가구 가운데 누구의 것으로 적혀도 같다."""
    who, name = row["whose"], row["field"]
    return (
        "본인"
        if name in ONE_PERSON and who == "가구"
        else "자녀"
        if name == "child_age" and who in PAIR
        else who
    ), name


def hides(new, old):
    """새 값이 앞의 자세한 값보다 덜 자세한지. `소득 있음`이 `월 300만 원`을 지우면 안 된다."""
    return new["value"] == "있음" and old["value"] not in ("있음", "없음")


def apart(new, old):
    """같은 칸이어도 함께 둘 수 있는 값인지. 아이가 하나 있고 하나는 배 속에 있을 수 있다."""
    return (
        new["field"] == "children"
        and new["value"] != "0명"
        and (new["value"] == "임신 중") != (old["value"] == "임신 중")
    )


def clash(new, old):
    """새로 말한 것과 함께 참일 수 없는 앞의 것인지"""

    def own(r):
        return (
            r["whose"] in PAIR or r["field"] == "child_age" and r["whose"] == "자녀"
        )  # 자녀의 나이는 누구의 것으로 적혀도 우리 집 이야기다

    same = new["whose"] == old["whose"] or own(new) and own(old)
    (name, value), (name2, value2) = (new["field"], new["value"]), (old["field"], old["value"])
    if not same:
        return False
    if name == name2 == "housing":
        home = {
            (new["whose"], value),
            (old["whose"], value2),
        }  # 식구가 모두 집이 없는데 본인이나 배우자에게 집이 있을 수는 없다
        return ("가구", "무주택") in home and bool(
            home & {("본인", "유주택"), ("배우자", "유주택")}
        )
    if name == "marital" and value in ("미혼", "예비부부", "이혼·사별"):  # 이제 부부가 아니다
        return (
            name2 == "married_for"
            or name2 == "group"
            and value2 == "신혼부부"
            or old["whose"] == "배우자"
            and value != "예비부부"
        )
    if name == "marital" and value == "기혼":
        return name2 == "group" and value2 == "예비신혼부부"
    if name == "married_for" or name == "group" and value == "신혼부부":
        return (
            name2 == "marital" and value2 != "기혼" or name2 == "group" and value2 == "예비신혼부부"
        )
    if name == "group" and value == "예비신혼부부":
        return name2 == "married_for" or name2 == "marital" and value2 == "기혼"
    return (
        name == "children"
        and value == "0명"
        and name2 == "child_age"
        or name == "child_age"
        and name2 == "children"
        and value2 == "0명"
    )


def merge_person(old, new, more=(), drop=()):
    """앞의 사람의 조건에 새로 말한 것을 합친다. 새 값은 뒤에 둔다. 상태가 넘치면 앞에서부터 잊는다.

    more는 앞의 값에 더하라고 한 (누구, 필드), drop은 거두라고 한 (누구, 필드)다.
    """

    def same_key(pairs):
        return {key({"whose": w, "field": f}) for w, f in pairs if w != NOTICE_PART}

    adds, gone = same_key(more), same_key(drop)

    def count(rows):
        return max(
            (
                int(r["value"][:-1])
                for r in rows
                if r["field"] == "children" and re.fullmatch(r"\d+명", r["value"])
            ),
            default=0,
        )

    if any(r["field"] == "child_age" for r in old) and count(new) > max(
        count(old), 1
    ):  # `둘째도 있어요, 8개월이에요`
        adds.add(("자녀", "child_age"))
    kept = [r for r in old if key(r) not in gone]
    clean = [{k: r[k] for k in ("whose", "field", "value")} for r in new]
    clean = [n for n in clean if not any(key(o) == key(n) and hides(n, o) for o in kept)]
    kept = [
        o
        for o in kept
        if o not in clean
        and not any(
            clash(n, o) or key(o) == key(n) and key(n) not in adds and not apart(n, o)
            for n in clean
        )
    ]
    return kept + clean


# ---- 공고의 조건 합치기


def groups_of(rows):
    """→ {몇 번째 공고: [줄]}"""
    found = {}
    for r in rows:
        found.setdefault(r["notice"], []).append({k: r[k] for k in ("notice", "field", "value")})
    return found


def fits(catalog, rows, places=("complex",)):
    """공고를 가리키는 조건에 모두 맞는 공고. 단지는(찾는 중이면 지역도) 그 이름을 찾은 공고만 센다."""
    here = {"complex": catalog.has_complex, "region": catalog.has_region}
    ids = catalog.choose([(r["field"], r["value"]) for r in rows if r["field"] in POINTERS]).doc_ids
    return [
        d
        for d in ids
        if all(
            any(here[f](d, r["value"]) for r in rows if r["field"] == f)
            for f in places
            if any(r["field"] == f for r in rows)
        )
    ]


def same_homes(groups):
    """단지마다 건 지역, 주택형, 금액의 한도가 모두 같은지. 다르면 한 묶음으로 모으지 않는다. 한 단지에만 건 `36형`이 다른 단지의 집까지 거르기 때문이다."""
    return (
        len(
            {
                frozenset((r["field"], r["value"]) for r in rows if r["field"] in BY_COMPLEX)
                for rows in groups
            }
        )
        == 1
    )


def dong_is_region(catalog, search):
    """`수유동`처럼 동의 이름을 단지로 뽑았으면 지역으로 고친다 → search. 단지로 두면 단지 이름에만 견줘 그 동의 집을 못 찾는다.

    주소에 그 동이 있을 때만 고친다. 공고 이름에 든 것(`번동3`)과 건물의 동(`가동`)은 그대로 둔다. 그 동을 품은 자치구를 함께 말했으면 더 좁은 동만 남긴다."""
    homes, out = [h for some in catalog.supply.values() for h in some], []
    dongs = {
        v
        for v in {r["value"] for r in search if r["field"] == "complex"}
        if re.fullmatch(r"(?![가나다라마바사아자차카타파하]동$)[가-힣]{1,4}\d?동", squeeze(v))
        and squeeze(v) not in GU_LIKE_DONG
        and not any(catalog.in_title(d, v) for d in catalog.notices)
        and any(in_region(h, v) for h in homes)
    }
    if not dongs:
        return search
    for r in search:
        mine = {
            d
            for d in dongs
            if any(
                o["notice"] == r["notice"] and o["field"] == "complex" and o["value"] == d
                for o in search
            )
        }
        if r["field"] == "region" and any(
            in_region(h, r["value"]) and in_region(h, d) for d in mine for h in homes
        ):
            continue
        out.append(
            {**r, "field": "region"} if r["field"] == "complex" and r["value"] in dongs else r
        )
    return out


def one_notice(catalog, heard):
    """`LH 서울공릉, 서울양원 행복주택`처럼 한 공고에 함께 든 단지들을 공고 여럿으로 뽑았으면 하나의 조건으로 모은다 → search

    모두 든 공고가 없으면 정말 여럿을 물은 것이다. 견주거나 찾아 달라는 말, 유형이나 회차처럼 공고를 가리키는 조건이 서로 다른 말은 그대로 둔다.
    `가좌 26형이랑 휘경 16형`처럼 집을 가리키는 조건이 단지마다 다르면 번호를 나눠 둔 채 모두 그 공고를 가리키게 한다. 집은 번호마다 따로 거른다.
    """
    rows, numbers = heard["search"], sorted({r["notice"] for r in heard["search"]})

    def said(n, name):
        return {r["value"] for r in rows if r["notice"] == n and r["field"] == name}

    if (
        len(numbers) < 2
        or heard["intent"] in (COMPARE, FIND)
        or COMPARING in heard["asked"]
        or not all(said(n, "complex") for n in numbers)
    ):
        return rows
    if any(
        len({frozenset(said(n, name)) for n in numbers if said(n, name)}) > 1
        for name in {r["field"] for r in rows} - OF_HOMES
    ):
        return rows
    whole = []
    for r in rows:
        if (r["field"], r["value"]) not in {(w["field"], w["value"]) for w in whole}:
            whole.append({**r, "notice": numbers[0]})
    names = [r["value"] for r in whole if r["field"] == "complex"]
    found, groups = (
        [d for d in fits(catalog, whole) if all(catalog.has_complex(d, name) for name in names)],
        {n: [r for r in rows if r["notice"] == n] for n in numbers},
    )
    if not found or same_homes(groups.values()):
        return whole if found else rows
    for (
        n,
        mine,
    ) in (
        groups.items()
    ):  # 한 번만 말한 기관과 유형, 회차는 나눠 갖는다. 단지 하나만으로는 어느 공고인지 갈릴 수 있다
        mine = mine + [r for r in whole if r["field"] not in OF_HOMES | {m["field"] for m in mine}]
        groups[n] = named(catalog, mine, found[0]) if len(found) == 1 else mine
    return [{**r, "notice": n} for n, mine in groups.items() for r in mine]


def full(catalog, rows, ids):
    """ids 가운데 이 조건들에 모두 맞는 공고"""
    return [d for d in fits(catalog, rows, PLACES) if d in ids]


def named(catalog, rows, doc_id):
    """이 공고 하나로 정해지게, 모자란 조건을 공고 목록에서 채운 줄. 고른 공고의 유형과 회차는 상태에 적혀 있지 않을 수 있다."""
    if fits(catalog, rows) == [doc_id]:
        return rows
    notice, said = catalog.notices[doc_id], {r["field"] for r in rows}
    facts = [("agency", notice.agency), ("category", notice.series[1]), ("round", notice.round)]
    more = [
        {"notice": 1, "field": f, "value": v}
        for f, v in facts
        if v and f not in said and normalize(f, v) == v
    ]
    if fits(catalog, rows + more) != [doc_id] and "announced" not in said:
        more.append({"notice": 1, "field": "announced", "value": notice.announced.isoformat()})
    return rows + more


def narrows(catalog, before, after):
    """유형을 더 좁혀 말한 것인지. `신혼·신생아 매입임대`를 보다가 `Ⅱ요`라고 하면 다른 공고로 간 것이 아니다."""
    some = [n for n in catalog.notices.values() if after in n.kinds]
    return bool(some) and all(before in n.kinds for n in some)


def moved(catalog, old, new, adds=()):
    """새로 말한 조건 가운데 앞과 다른 공고를 가리키는 필드. adds는 앞의 값에 더하라고 한 필드다."""

    def value(rows, name):
        return {r["value"] for r in rows if r["field"] == name}

    out = set()
    for name in POINTERS:
        before, after = value(old, name), value(new, name)
        if (
            before
            and after
            and not after <= before
            and not (
                name == "category" and all(narrows(catalog, b, a) for b in before for a in after)
            )
        ):
            out.add(name)
    return out - set(adds)


def carry(catalog, old, new, other=False, adds=(), seen=False, looking=False, said=""):
    """공고 하나의 앞 조건에 새로 말한 것을 합친다 → (줄, 다른 공고로 갔는지, 찾지 못해 놓은 단지)

    새로 말한 것은 꼭 지킨다. 앞의 것은 새 공고에도 맞을 때만 남긴다. other는 화제를 다른 공고로 바꾼 것이고, 아니면 고쳐 말하거나 골라 준 것이다.
    seen은 보던 공고가 있는지, looking은 공고를 찾는 중인지, said는 이번 말이다.
    """
    fields = {r["field"] for r in new}
    if (
        "region" in fields and "complex" not in fields
    ):  # `그럼 강동구 집은요?`. 앞에서 본 단지가 거기 없으면 놓는다
        regions = [r["value"] for r in new if r["field"] == "region"]

        def homes(name):
            return [h for d in fits(catalog, old) for h in catalog.supply[d] if at_complex(h, name)]

        old = [
            r
            for r in old
            if r["field"] != "complex"
            or not (some := homes(r["value"]))
            or any(in_region(h, region) for h in some for region in regions)
        ]
    kept = [
        r
        for r in old
        if r["field"] not in fields
        or r["field"] in adds
        and r["value"] not in {n["value"] for n in new if n["field"] == r["field"]}
    ]
    away = moved(catalog, old, new, adds)
    if (
        seen
        and not other
        and not away & {"category", "agency", "round", "announced"}
        and "complex" in fields
    ):
        return (
            [r for r in kept if r["field"] != "housing_type" or "complex" not in away] + new,
            False,
            [],
        )  # `거기 고덕강일도 있어요?`는 그 공고에 없다는 것이 답이다
    newest = any(r["field"] == "round" and r["value"] == "최근" for r in new)
    drop = set()  # 앞 공고만의 것이라 버릴 것
    if other and away & {"category", "agency"} or "category" in away and not FIXING.search(said):
        drop = set(WITH_SERIES)
    elif away & {"round", "announced"} or newest:
        drop = {"status", "announced"} if newest else {"status"}
    elif "complex" in away:
        drop = {"housing_type"}
    if looking and not fields & NAMES and seen:
        drop |= {"round", "announced", "complex", "housing_type"}  # `노원구에 다른 공고는 없어요?`
    drop -= (
        {"status"} if looking else set()
    )  # 접수 중인 것을 찾던 것이면 다른 유형에서도 접수 중인 것을 찾는다
    kept = [
        r
        for r in kept
        if r["field"] not in drop
        or r["field"] != "housing_type"
        and squeeze(r["value"]) in squeeze(said)
    ]  # `같은 4차에`처럼 다시 말한 것은 남긴다
    where = PLACES if looking else ("complex",)
    if fits(catalog, kept + new, where) or not fits(catalog, new, where):
        return kept + new, bool(away), []
    groups = (
        LOOSEN if fields & NAMES else LOOSEN[:4] + LOOSEN[5:] * bool(seen)
    )  # 지역만 바꿨으면 찾던 유형은 놓지 않는다. 기관은 보던 공고를 따라온 것일 때만 놓는다
    for count in range(1, len(groups) + 1):
        for some in combinations(groups, count):
            left = [r for r in kept if r["field"] not in {f for names in some for f in names}]
            if fits(catalog, left + new, where):
                return (
                    left + new,
                    True,
                    [r["value"] for r in kept if r["field"] == "complex" and r not in left],
                )
    return (new if fields & NAMES else kept + new), True, []


def trimmed(catalog, rows, said):
    """공고 목록에서 채운 줄 가운데 없어도 되는 것을 뺀다. 상태에는 되도록 사용자가 말한 것만 둔다."""
    for r in [r for r in rows if r["field"] in POINTERS and (r["field"], r["value"]) not in said]:
        left = [x for x in rows if x is not r]
        if fits(catalog, left, PLACES) == fits(catalog, rows, PLACES) and any(
            x["field"] in POINTERS for x in left
        ):
            rows = left
    return rows


def merge_search(catalog, state, heard, picked, said=""):
    """→ (공고의 조건, 그대로 볼 공고, 찾지 못해 놓은 단지)"""
    old_rows, seen, compare, find = (
        state["search"],
        state["focus_doc_ids"],
        heard["intent"] == COMPARE,
        heard["intent"] == FIND,
    )
    adds, gone = ({f for w, f in heard[name] if w == NOTICE_PART} for name in ("more", "drop"))
    old, other = (
        groups_of([r for r in old_rows if r["field"] not in gone]),
        heard["about"] == "other",
    )
    widen = find and adds & {"agency", "category"}  # `LH 것도 찾아줘요`
    looking = find and (
        other
        or bool(widen)
        or state["question"]["intent"] == FIND
        or any(r["field"] == "status" for r in heard["search"])
    )
    new = groups_of(
        [
            r
            for r in heard["search"]
            if not (r["field"] == "status" and seen and not other and not find)
        ]
    )  # `이거 접수 중이에요?`는 고르는 조건이 아니라 묻는 것이다

    def rows_of(groups):
        return [
            {"notice": n, "field": f, "value": v}
            for n, rows in enumerate(groups, 1)
            for f, v in dict.fromkeys((r["field"], r["value"]) for r in rows)
        ]

    if (
        compare and picked and not new and (len(picked) > 1 or len(seen) == 1 and picked != seen)
    ):  # `아까 그거랑 견주면요?`
        ids, mine = (
            (picked if len(picked) > 1 else [*seen, *picked])[:SHOW],
            old[min(old)] if old else [],
        )
        rest = [r for r in mine if r["field"] not in POINTERS]
        apart_already = (
            fits(catalog, mine) and [d for d in ids if d in fits(catalog, mine)] == ids[:1]
        )  # 앞에서 말한 것만으로 첫 공고가 갈리면 그대로 둔다
        return (
            rows_of(
                [mine if d == ids[0] and apart_already else named(catalog, rest, d) for d in ids]
            ),
            ids,
            [],
        )
    if (
        picked
        and new
        and not compare
        and not {r["field"] for rows in new.values() for r in rows} & (NAMES - {"complex"})
    ):  # `아까 그 공고에서 강남구 집은요?`. 먼저 그 공고로 옮긴다
        rows, focus, _ = merge_search(catalog, state, {**heard, "search": []}, picked, said)
        return merge_search(
            catalog,
            {**state, "search": rows, "focus_doc_ids": focus},
            {**heard, "about": "same", "drop": []},
            [],
            said,
        )
    if picked and not new:
        match = {
            n: full(catalog, rows, picked) or [d for d in picked if d in fits(catalog, rows)]
            for n, rows in old.items()
        }
        whole = [n for n in match if len(match[n]) == len(picked)]
        if (
            whole and len(old) > 1
        ):  # 견주던 공고 가운데 하나를 골랐다. 둘 다 그 공고의 단지였으면 둘 다 남긴다
            together = [r for n in whole for r in old[n] if n == whole[0] or r["field"] in OF_HOMES]
            if set(picked) <= set(fits(catalog, together)):
                return (
                    rows_of(
                        [together] if same_homes(old[n] for n in whole) else [old[n] for n in whole]
                    ),
                    picked,
                    [],
                )
            return rows_of([old[whole[0]]]), picked, []
        if whole or not old:
            return rows_of(old.values()), picked, []
        return (
            rows_of([[r for r in old[min(old)] if r["field"] not in (*POINTERS, "housing_type")]]),
            picked,
            [],
        )  # 앞에서 본 다른 공고로 돌아갔다
    if not new:
        if other and find:  # `다른 공고는 없어요?`
            return (
                rows_of(
                    [
                        [r for r in rows if r["field"] not in WITH_SERIES or r["field"] == "status"]
                        for rows in old.values()
                    ]
                ),
                [],
                [],
            )
        rest = list(old.values())
        stay = (
            not gone & {*POINTERS, *PLACES}
            or not find
            and (
                not gone & {*POINTERS} or [d for rows in rest for d in fits(catalog, rows)] == seen
            )
        )  # 지역을 거두어도 정해진 공고는 그대로다
        return rows_of(rest), seen if stay else [], []

    known = {(r["field"], r["value"]) for r in old_rows + heard["search"]}
    first = [r for r in (old[min(old)] if old else []) if not (widen and r["field"] in WITH_SERIES)]
    if (
        not widen
        and len(old) < 2
        and len(seen) == 1
        and any(r["field"] in POINTERS for rows in new.values() for r in rows)
        and (other or compare or adds & set(POINTERS))
    ):
        first = named(catalog, first, seen[0])  # 번호로 고른 공고면 무엇인지 채워 놓고 바꾼다
        first = [r for r in first if r["field"] not in gone]
        old = old or {1: first}
    extra = {(r["field"], r["value"]): r for rows in new.values() for r in rows}
    if len(old) > 1 and not any(
        f in POINTERS for f, _ in extra
    ):  # 견주던 공고 모두에 거는 조건이다
        return (
            rows_of(
                [carry(catalog, rows, list(extra.values()), seen=True)[0] for rows in old.values()]
            ),
            seen,
            [],
        )
    more = dict(adds=adds, looking=looking, said=said)
    if len(new) > 1:  # 견줄 공고를 새로 다 말했다
        parts = [
            carry(catalog, old.get(n, first), rows, True, said=said) for n, rows in new.items()
        ]
        merged, lost = [p[0] for p in parts], [x for p in parts for x in p[2]]
    else:
        ((number, rows),) = new.items()
        swapped = [
            n
            for n, some in old.items()
            if len(old) > 1
            and any(
                re.search(re.escape(r["value"]) + r"\S{0,2}\s*(?:대신|말고|빼)", said)
                for r in some
                if r["field"] in POINTERS
            )
        ]
        if len(swapped) == 1:  # `3차 대신 1차랑 견줘 주세요`
            number = swapped[0]
        if (
            compare
            and old
            or adds & {"round", "category", "announced", "complex"}
            and not find
            and old
        ):  # `1차랑 견주면요?`, `2차도 같이 알려 주세요`
            part, away, lost = carry(
                catalog, first if len(old) < 2 else old.get(number, first), rows, True, said=said
            )
            part = trimmed(catalog, part, known)
            stay = [
                some
                for n, some in old.items()
                if n != number
                or adds
                and not swapped
                or MORE_TOO.search(said)
                or len(old) == 1
                and away
            ]
            merged = (
                [*stay, part]
                if away or number not in old
                else [part if n == number else some for n, some in old.items()]
            )
        else:

            def same(some):
                return sum(
                    (r["field"], r["value"]) in {(o["field"], o["value"]) for o in some}
                    for r in rows
                )

            base = max(old.values(), key=same) if len(old) > 1 else first
            part, away, lost = carry(
                catalog,
                base,
                rows,
                other,
                seen=bool(seen) and state["question"]["intent"] != FIND,
                **more,
            )
            merged = [part]
            moving = (
                away
                or gone & {*POINTERS, *PLACES}
                or {r["field"] for r in rows} & set(PLACES)
                and (other or looking)
                or looking
                and any(r["field"] in POINTERS for r in rows)
            )
            keep = [] if moving else seen if len(old) < 2 else full(catalog, part, seen)
            return rows_of([trimmed(catalog, part, known)]), keep, lost
    return (
        rows_of(merged),
        [d for d in seen if any(d in fits(catalog, rows) for rows in merged)],
        lost,
    )


def named_kind(catalog, state, heard, said):
    """`전세형`처럼 공고 이름에만 있는 말이 유형 하나를 가리키면 그 유형을 말한 것으로 본다.

    `기숙사에 살아요`, `전세형으로도 돼요?`는 공고를 부른 것이 아니다. 다른 공고로 넘어가거나, 어느 공고인지 되물은 뒤이거나, 그 말뿐일 때만 본다.
    """
    if (
        any(r["field"] == "category" for r in heard["search"])
        or set(state["asking"]) & {*PERSONAL, *MORE}
        and NOTICE not in state["asking"]
    ):
        return []
    for word, spoken_as in NAME_WORDS.items():
        alone = re.fullmatch(
            rf"(?:아|네|음|그|그럼|저기)?\s*(?:{spoken_as})\S{{0,3}}\s*[.?!]*", said.strip()
        )
        if not (heard["about"] == "other" or NOTICE in state["asking"] or alone):
            continue
        kinds = {n.series[1] for n in catalog.notices.values() if word in squeeze(n.title)}
        if (
            len(kinds) == 1
            and re.search(f"(?:{spoken_as}){NOT_THIS}", said)
            and (kind := kinds.pop())
            and normalize("category", kind) == kind
        ):
            if {r["value"] for r in state["search"] if r["field"] == "category"} != {kind}:
                return [
                    {
                        "notice": min((r["notice"] for r in heard["search"]), default=1),
                        "field": "category",
                        "value": kind,
                        "source_text": word,
                    }
                ]
    return []


# ---- 한 차례


@dataclass
class Memory:
    """새 말까지 합친 것. conditions와 text는 decide()에 그대로 넘긴다."""

    conditions: dict
    text: str  # 이번에 답할 물음의 글. 상태에는 남기지 않는다
    question: dict  # 상태에 남길 물음
    focus: list  # 앞에서 정해졌고 이번에도 그대로인 공고
    asked_fields: list
    ask_count: int
    notes: list = field(default_factory=list)
    idle: bool = False  # 답할 것이 없는 말(인사). 앞의 상태를 그대로 둔다
    told_earners: bool = False  # 이번 말로 맞벌이인지 답했는지


def first_turn(heard, question):
    """첫 말. 합칠 것이 없다."""
    conditions = {k: heard[k] for k in ("intent", "asked", "search", "applicant")}
    kept = question_text(question, "", heard, heard["intent"], heard["asked"])
    return Memory(
        conditions,
        question,
        {"text": kept, "intent": heard["intent"], "asked": heard["asked"], "who": None},
        [],
        [],
        0,
    )


def answered_for(who, asking, rows, said):
    """부모나 자녀가 신청할 때, 되물은 것에 임자 없이 답한 값을 신청하는 사람의 것으로 옮긴다. 묻는 사람의 이야기라고 했으면 그대로 둔다.

    순위와 계층은 되묻지 않았어도 신청하는 사람의 것이다(`3순위로 넣으면 딸 소득은 기준 안에 들어요?`).
    """
    if (
        who not in PAIR
        and not SELF.search(said)
        and not any(r["whose"] == who and r["field"] in ("group", "rank") for r in rows)
    ):
        rows = [
            {**r, "whose": who} if r["whose"] == "본인" and r["field"] in ("group", "rank") else r
            for r in rows
        ]
    if (
        who in PAIR
        or not {*asking} & {*PERSONAL}
        or SELF.search(said)
        or any(r["whose"] not in PAIR | {who} for r in rows)
    ):
        return rows
    unnamed = not any(
        r["whose"] == who for r in rows
    )  # 신청하는 사람의 것을 따로 적었으면 본인의 것은 본인의 것이다
    return [
        {**r, "whose": who}
        if r["whose"] == "본인"
        and unnamed
        or r["whose"] == "가구"
        and HOUSING in asking
        and r["field"] == "housing"
        else r
        for r in rows
    ]


def remember(state, heard, question, catalog):
    """앞의 상태 + 새 말에서 뽑은 것 → Memory. heard는 understand(…, memory=view(state))의 결과다."""
    before, intent, asked, text = (
        state["question"],
        heard["intent"],
        heard["asked"],
        heard["question"],
    )
    picked = [
        d
        for d in dict.fromkeys(heard["picked"])
        if d in state["candidate_doc_ids"] + state["focus_doc_ids"] + state["recent_doc_ids"]
    ]
    if intent == COMPARE and not picked and not heard["search"] and AMONG.search(question):
        picked = state["candidate_doc_ids"]  # `이 중에 제일 싼 게 뭐예요?`
    if (
        picked
        and not heard["search"]
        and HERE.search(question)
        and not BACK.search(question)
        and all(
            d in state["recent_doc_ids"] and d not in state["candidate_doc_ids"] for d in picked
        )
        and intent != COMPARE
    ):
        picked, heard, text = (
            [],
            {**heard, "about": "same"},
            question,
        )  # `거기에도 있어요?`의 거기는 지금 보는 공고다. LLM이 쓴 물음은 다른 공고의 이름을 담고 있어 쓰지 않는다
    heard = {**heard, "search": heard["search"] + named_kind(catalog, state, heard, question)}
    if intent == UNCLEAR:
        if not (
            heard["search"]
            or heard["applicant"]
            or heard["drop"]
            or picked
            or state["asking"]
            and text
        ):
            return Memory(
                {"intent": UNCLEAR, "asked": [], "search": [], "applicant": []},
                question,
                before,
                state["focus_doc_ids"],
                state["asked_fields"],
                state["ask_count"],
                idle=True,
            )
        if before["intent"] != UNCLEAR:  # 조건만 말했으면 앞의 물음을 다시 답한다
            intent, asked, text = before["intent"], before["asked"], before["text"]
    search, focus, lost = merge_search(
        catalog, state, {**heard, "intent": intent}, picked, question
    )
    if picked and heard["search"] and (some := [d for d in picked if d in fits(catalog, search)]):
        focus = some  # 공고를 고르면서 조건도 말했다

    who, text = heard["who"] or before["who"], text or question
    applicant = merge_person(
        state["applicant"],
        answered_for(who, state["asking"], heard["applicant"], question),
        heard["more"],
        heard["drop"],
    )
    question_now = {
        "text": question_text(question, text, heard, intent, asked),
        "intent": intent,
        "asked": asked,
        "who": who,
    }
    asked_fields = (
        state["asked_fields"]
        if who == before["who"]
        else [f for f in state["asked_fields"] if f not in (*PERSONAL, *MORE, EARNERS)]
    )  # 신청하는 사람이 바뀌면 다시 물어야 한다
    if (NOTICE_PART, "region") in {
        tuple(p) for p in heard["drop"]
    }:  # 상관없다고 한 지역을 다시 묻지 않는다
        asked_fields = list(dict.fromkeys([*asked_fields, REGION]))
    notes = (
        [f"앞에서 말씀하신 단지({', '.join(lost)})는 이 공고에서 찾지 못해 빼고 봅니다"]
        if lost
        else []
    )
    return Memory(
        {"intent": intent, "asked": asked, "search": search, "applicant": applicant},
        text,
        question_now,
        focus,
        asked_fields,
        state["ask_count"] if state["asking"] else 0,
        notes,
        told_earners=EARNERS in state["asking"] and bool(BOTH_EARN.search(question)),
    )  # 답할 때까지는 물은 횟수를 이어 센다. 물음이 조금 바뀌었다고 새로 세면 끝없이 묻는다


def next_state(state, memory, decision, asking=()):
    """이번 차례가 끝난 상태 → (상태, 자리가 모자라 잊은 줄). asking은 답을 쓰다가 되물은 것이다."""
    if memory.idle:
        return state, []
    asking = list(decision.ask) or [a for a in asking if a in ITEMS]
    found, search = decision.intent == FIND, memory.conditions["search"]
    focus = (
        decision.focus if not found or len(decision.focus) == 1 else []
    )  # 찾아 준 공고가 여럿이면 아직 하나를 고른 것이 아니다
    if (
        decision.action == "no_notice" and not found and state["focus_doc_ids"]
    ):  # 없는 공고를 물었다. 보던 공고로 돌아온다
        focus, search = state["focus_doc_ids"], state["search"]
    recent = [
        d
        for d in dict.fromkeys([*state["focus_doc_ids"], *state["recent_doc_ids"]])
        if d not in focus
    ][:RECENT]

    def keep(rows, *names):
        return [{n: r[n] for n in names} for r in rows]

    new = {
        "version": VERSION,
        "applicant": keep(memory.conditions["applicant"], "whose", "field", "value"),
        "search": keep(search, "notice", "field", "value"),
        "focus_doc_ids": focus[:SHOW],
        "candidate_doc_ids": list(dict.fromkeys(decision.shown))[:SHOW],
        "recent_doc_ids": recent,
        "asked_fields": list(dict.fromkeys([*decision.asked_fields, *asking])),
        "ask_count": min(decision.ask_count or (memory.ask_count + 1 if asking else 0), MAX_ASKS),
        "asking": asking,
        "question": {**memory.question, "intent": decision.intent, "who": decision.who},
    }
    for name in ("applicant", "search"):  # 너무 긴 말은 다음에 읽을 때 버려지므로 지금 뺀다
        new[name] = [r for r in new[name] if len(r["value"]) <= VALUE_LENGTH]
    if memory.told_earners:  # 맞벌이인지는 상태에 담을 칸이 없다. 다음에 다른 공고의 소득을 물으면 모르는 채로 답하지 않고 다시 묻는다
        new["asked_fields"] = [f for f in new["asked_fields"] if f != EARNERS]
    return shrink(new)


def shrink(state):
    """LIMIT을 넘으면 오래된 것부터 잊는다. 신청하는 사람의 것은 가장 나중에 잊는다."""
    forgotten = []
    for name in ("recent_doc_ids", "candidate_doc_ids"):
        if size(state) > LIMIT:
            state = {**state, name: []}
    while size(state) > LIMIT and state["applicant"]:
        mine = {state["question"]["who"], "가구"}
        row = next((r for r in state["applicant"] if r["whose"] not in mine), state["applicant"][0])
        forgotten.append(row)
        state = {**state, "applicant": [r for r in state["applicant"] if r is not row]}
    while size(state) > LIMIT and state["search"]:
        forgotten.append(state["search"][0])
        state = {**state, "search": state["search"][1:]}
    return state, forgotten
