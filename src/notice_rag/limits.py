"""소득·자산·자동차의 기준을 정규화한 표(criteria.csv)에서 찾기. LLM을 부르지 않는다 (D-009).

묻는 말과 신청하는 사람의 조건으로 줄을 거르고, 같은 기준은 가구원 수를 한 줄에 모아 원문의 값과 쪽을 붙인다.
기준에 맞는지는 판단하지 않는다. 넓이, 순위, 자녀, 맞벌이에 따라 줄이 여럿이면 모두 보여 답을 쓰는 쪽이 나눠 적게 한다.
"""

import re
from collections import Counter, defaultdict

from notice_rag.lookup import GROUP_WORDS, Section, usable
from notice_rag.notices import squeeze

TOPIC = "소득·자산 기준"
SHOW = (
    40  # 공고 하나에서 보일 줄의 수. 떼어 두지 않은 공고에서 계층 하나로 거르면 거의 모두 이 안이다
)
KIND_WORDS = (
    ("총자산", r"자산|재산|예금|(?<!청약)(?<!청약 )(?<!종합)저축|모은\s*돈"),
    (
        "자동차",
        r"자동차|차량|자가용|(?:수입|외제|중고)차|(?<![가-힣0-9])(?<!\d )(?<!몇 )(?<!다음 )(?<!지난 )(?<!이번 )차(?:가|를|는|도|값|\s*(?:있|없|한\s*대|두\s*대))",
    ),
    (
        "소득",
        r"소득|월급|(?<!주거)(?<!주거 )급여|연봉|벌어|벌고|버는|버세|법니|수입(?!차)|세전|세후",
    ),
)
FIELD_KINDS = {"income": "소득", "assets": "총자산", "car": "자동차"}
ORDER = ("신청자격", "우선배정", "가점", "임대조건", "가산 적용 금액표")
MEANING = {
    "우선배정": "우선배정의 기준",
    "가점": "가점을 주는 기준",
    "임대조건": "임대조건을 가르는 기준",
    "가산 적용 금액표": "비율마다의 금액표",
}
GROUPS = {w for words in GROUP_WORDS.values() for w in words}
SPAN = re.compile(r"(\d+)\s*㎡\s*(이하|초과|이상|미만)")


def number(text):
    return int(m[0]) if (m := re.search(r"\d+", text or "")) else None


def kinds_asked(question, applicant, judge=False):
    """물은 기준의 종류. 묻는 말에 없으면 말한 조건으로 정한다. 되는지를 물었으면(judge) 말한 조건의 것도 모두 본다. 둘 다 없으면 빈 집합"""
    found, told = (
        {kind for kind, words in KIND_WORDS if re.search(words, question)},
        {FIELD_KINDS[r["field"]] for r in applicant if r["field"] in FIELD_KINDS},
    )
    return found | told if judge or not found else found


def ranks_in(question):
    """`2·3순위` → {2, 3}, `1~3순위` → {1, 2, 3}"""
    found = set()
    for first, last in re.findall(r"(\d)(?:\s*[~∼]\s*(\d))?(?=[\s·,\d~∼]*순위)", question):
        found |= {str(n) for n in range(int(first), int(last or first) + 1)}
    for first, last in re.findall(r"(\d)\s*순위\s*(?:부터|에서|[~∼])\s*(\d)\s*순위", question):
        found |= {str(n) for n in range(int(first), int(last) + 1)}
    return found


def spread(same, show):
    """줄이 많으면 대상마다 고르게 남긴다. 앞에서부터 자르면 뒤의 계층이 통째로 빠진다. → (남긴 묶음, 다 싣지 못한 대상)"""
    kept, seen = set(), Counter()
    by_group = defaultdict(list)
    for key in same:
        by_group[key[0]].append(key)
    while len(kept) < min(show, len(same)):
        for group, keys in by_group.items():
            if seen[group] < len(keys) and len(kept) < show:
                kept.add(keys[seen[group]])
                seen[group] += 1
    return [same[key] for key in same if key in kept], [
        g or "공통" for g, keys in by_group.items() if seen[g] < len(keys)
    ]


def fits_group(row, groups):
    """다른 계층의 줄만 뺀다. `장기전세`, `공통`처럼 계층을 가르지 않는 줄은 남긴다."""
    named = {w for w in GROUPS if w in row["target_group"]}
    return (
        not groups
        or not named
        or any(w in row["target_group"] for g in groups for w in GROUP_WORDS.get(g, ()))
    )


def fits_area(row, areas):
    """`60㎡ 이하`, `60㎡ 초과`로 갈린 줄에서 말한 넓이에 맞는 것만 남긴다. 넓이가 적히지 않은 줄은 남긴다."""
    limits = SPAN.findall(row["condition_raw"])

    def meets(area):
        return all(
            area <= int(n)
            if word in ("이하", "미만")
            else area > int(n) or word == "이상" and area == int(n)
            for n, word in limits
        )

    return not areas or not limits or any(map(meets, areas))


def fits_size(row, people):
    """가구원 수가 맞는 줄. 세대원인 청년은 본인만 보아 1인의 기준을 쓰므로 1인의 줄은 늘 남긴다."""
    n = number(row["household_size"])
    return (
        people is None
        or n is None
        or n in (1, people)
        or "이상" in row["household_size"]
        and people >= n
    )


def fits_rank(row, ranks):
    return not ranks or not row["rank"] or bool(ranks & set(re.findall(r"\d", row["rank"])))


def line_of(rows):
    """같은 기준의 줄들 → `청년 계층 · 소득 100% · …: 1인 4,576,036원, 2인 …`"""
    first = rows[0]
    parts = [
        first["target_group"],
        MEANING.get(first["purpose"], ""),
        first["rank"],
        first["kind"]
        + (f" {first['ratio_pct']}%" if first["ratio_pct"] and first["kind"] == "소득" else ""),
        f"자녀 {first['children']}" if first["children"] else "",
        first["dual_income"],
        " ".join(first["condition_raw"].split())[:90],
    ]
    amounts = [f"{r['household_size']} {r['raw']}".strip() for r in rows]
    pages = ", ".join(sorted({r["page"] for r in rows}, key=int))
    return f"{' · '.join(filter(None, parts))}: {', '.join(dict.fromkeys(amounts))} [{pages}쪽]"


def limit_section(notice, rows, question, applicant, groups=(), areas=(), judge=False):
    """공고 하나의 소득·자산 기준 → Section. applicant는 신청하는 사람의 것만 준다. 무엇의 기준인지 말하지 않았으면(`자격검증은 어떻게 해요?`) None"""
    section, kinds = (
        Section(notice.doc_id, notice.name, TOPIC),
        kinds_asked(question, applicant, judge),
    )
    if not kinds:
        return None
    if not rows:
        section.why = "정규화한 소득·자산 표에 줄이 없다. 표를 읽지 못한 것이고, 공고에 기준이 없다는 뜻은 아니다"
        return section
    rows, unsure = usable(rows)
    if unsure:
        section.notes.append(f"`확인 필요`인 줄 {unsure}개는 쓰지 않았다")
    rows = [r for r in rows if r["kind"].split()[0] in kinds]
    ranks = ranks_in(question) | {r["value"][:1] for r in applicant if r["field"] == "rank"}
    for fits in (
        lambda r: fits_group(r, groups),
        lambda r: fits_area(r, areas),
        lambda r: fits_rank(r, ranks),
    ):
        rows = [
            r for r in rows if fits(r)
        ] or rows  # 하나도 맞지 않으면 거르지 않는다. 맞는 것이 없다고 말할 근거가 못 된다
    people = next((number(r["value"]) for r in applicant if r["field"] == "household_size"), None)
    kept_rows = []
    for kind in dict.fromkeys(
        r["kind"] for r in rows
    ):  # `소득 비율`의 `3인 이상`이 금액 줄의 빈자리를 가리지 않게 종류마다 본다
        some = [r for r in rows if r["kind"] == kind]
        sizes = {r["household_size"] for r in some if r["household_size"]}
        if (
            people
            and sizes
            and not any(number(s) == people or "이상" in s and people >= number(s) for s in sizes)
        ):
            section.notes.append(
                f"{kind}의 표에 {people}인 가구의 줄이 없다. 표에 있는 것은 {', '.join(sorted(sizes))}이다"
            )
        else:
            some = [r for r in some if fits_size(r, people)]
        kept_rows += some
    rows = kept_rows
    if not rows:
        section.why = f"표에 {', '.join(sorted(kinds))}의 줄이 없다"
        return section
    same = {}
    for r in sorted(
        rows, key=lambda r: ORDER.index(r["purpose"]) if r["purpose"] in ORDER else len(ORDER)
    ):
        same.setdefault(
            tuple(
                r[k]
                for k in (
                    "target_group",
                    "purpose",
                    "rank",
                    "kind",
                    "ratio_pct",
                    "children",
                    "dual_income",
                    "condition_raw",
                )
            ),
            [],
        ).append(r)
    kept, short = spread(same, SHOW)
    if short:
        section.notes.append(
            f"줄이 {len(same)}개라 대상마다 고르게 {SHOW}개만 적는다. 다 싣지 못한 대상: {', '.join(short)}"
        )
    section.rows, section.lines = (
        [r for some in kept for r in some],
        [line_of(some) for some in kept],
    )
    return section


def areas_of(search, homes=()):
    """말한 주택형에서 넓이를 읽는다. `59㎡`, `84A형` → [59], [84]. 집 목록에서 그 형의 전용면적을 찾으면 그것을 쓴다."""
    out = set()
    for value in (r["value"] for r in search if r["field"] == "housing_type"):
        exact = {
            float(h["area_m2"])
            for h in homes
            if h.get("area_m2") and squeeze(h["housing_type"]) == squeeze(value).removesuffix("형")
        }
        out |= exact or ({float(n)} if (n := number(value)) else set())
    return sorted(out)
