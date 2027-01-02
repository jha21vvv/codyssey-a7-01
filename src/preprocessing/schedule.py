"""공고 하나의 일정 표를 단계, 대상, 시작, 끝의 행으로 바꾼다.

일정 표는 두 꼴이다. 단계가 열로 놓인 것(`청약접수 | 서류심사 대상자 발표 | …`)과 줄로 놓인 것(`공급단계 | 일정 | 내용`).
한 공고에 같은 일정이 요약표와 상세표로 두세 번 나오므로, 날짜가 가장 많은 표에서 행을 내고 나머지는 빠진 단계를 채우거나 값을 견주는 데 쓴다.
"""

import re
from datetime import date

from .columns import squeeze, tidy

SCHEDULE = "doc_id page table_id event event_raw target_group method start end start_time end_time raw status check_reason".split()
USED, FILL, CHECK = "행으로 옮김", "빠진 단계를 채움", "값을 견줌"

# 위에서부터 처음 맞는 것. 빈칸을 뺀 글에 견준다
EVENTS = [
    (name, re.compile(pattern))
    for name, pattern in (
        ("입주자 모집공고", r"모집공고"),
        ("당첨자 발표", r"(?:당첨자|최종입주자|최종대상자|순번|최종).*발표"),
        ("서류제출 대상자 발표", r"대상자.*발표"),
        ("서류제출", r"서류제출|서류접수"),
        ("자격검증·소명", r"검증|소명"),
        ("주택공개", r"주택공개|사전점검|개방"),
        ("신청접수", r"접수|신청"),
        ("계약체결", r"계약"),
        ("입주", r"^입주(?!자)"),
    )
]
METHODS = (
    ("인터넷", r"인터넷|온라인|모바일"),
    ("현장", r"현장|방문|대면"),
    ("등기우편", r"우편"),
    ("전자계약", r"전자계약"),
)

# `27.1.18.(월)`처럼 따옴표가 없는 두 자리는 뒤에 월과 일이 이어질 때만 연도로 읽는다
YEAR = r"(?:(?P<y{0}>20\d\d|[‘’'`]\s?\d\d|[23]\d(?=\.\s?\d{{1,2}}\.\s?\d{{1,2}}\s?[.(]))\s*(?:\.\s*|\s)+)?"
DAY = (
    YEAR
    + r"(?P<m{0}>\d{{1,2}})\s*(?:\.|월)\s*(?P<d{0}>\d{{1,2}})\s*일?\s*\.?\s*(?:\(\s*(?P<w{0}>[월화수목금토일])\s*\))?"
)
MONTH = YEAR + r"(?P<m{0}>\d{{1,2}})\s*(?:월|\.)"
TIME = r"(?P<t{0}>\d{{1,2}}\s*:\s*\d\d)"


def point(k):
    return DAY.format(k) + r"(?:\s*(?:접수시간|\()?\s*" + TIME.format(k) + ")?"


SPAN = re.compile(
    r"(?<![\d.:-])"
    + point("1")
    + r"(?:\s*~\s*(?:"
    + point("2")
    + "|"
    + TIME.format("3")
    + r"))?(?:\s*~\s*"
    + TIME.format("4")
    + ")?"
)
MONTHS = re.compile(
    r"(?<![\d.:-])" + MONTH.format("1") + r"\s*~\s*" + MONTH.format("2") + r"(?!\s*\d)"
)


def event_of(name):
    return next((event for event, pattern in EVENTS if pattern.search(squeeze(name))), "")


def moments(text, announced=""):
    """글에 적힌 때 → [{start, end, start_time, end_time, raw, at, problem}]. 연도가 없으면 앞에 적힌 연도, 그것도 없으면 공고일 뒤에 처음 오는 해로 읽는다."""
    out, year = [], None
    text = re.sub(r"(?<=[‘’']\d\d)\.\.", ".", text)
    found = [(m, False) for m in SPAN.finditer(text)]
    taken = [m.span() for m, _ in found if m["y1"] or m["w1"]]
    found = [
        (m, False) for m, _ in found if m["y1"] or m["w1"]
    ]  # `7. 6.`만으로는 날짜인지 알 수 없어 연도나 요일이 있을 때만 읽는다
    found += [
        (m, True)
        for m in MONTHS.finditer(text)
        if m["y1"] and not any(a < m.end() and m.start() < b for a, b in taken)
    ]
    for m, monthly in sorted(found, key=lambda x: x[0].start()):
        if re.match(r"[^\d~]{0,20}소인", text[m.end() :]):  # 우편 소인의 마감일을 되풀이한 글
            continue
        problem, ends = "", []
        for k in "12":
            if not m[f"m{k}"]:
                continue
            if m[f"y{k}"]:
                year = 2000 + int(m[f"y{k}"][-2:])
            month, day = int(m[f"m{k}"]), 1 if monthly else int(m[f"d{k}"])
            try:
                when = date(year or int((announced or "2026")[:4]), month, day)
            except ValueError:
                problem = f"달력에 없는 날짜 {tidy(m[0])}"
                continue
            if not m[f"y{k}"] and when.isoformat() < (
                ends[0] if ends and not monthly else "" if year else announced
            ):
                when = when.replace(year=when.year + 1)
            year = when.year
            week = None if monthly else m[f"w{k}"]
            if week and "월화수목금토일"[when.weekday()] != week:
                problem = f"{when.isoformat()}은 {'월화수목금토일'[when.weekday()]}요일인데 원문은 ({week})"
            ends.append(when.isoformat()[: 7 if monthly else 10])
        if not ends:
            continue

        def clock(*names):
            return next((squeeze(m[n]).zfill(5) for n in names if not monthly and m[n]), "")

        start_time, end_time = clock("t1"), clock("t2", "t3", "t4")
        if (
            not monthly and m["t4"] and m["t2"]
        ):  # `6. 17.(목) ~ 6. 18.(금) 10:00~17:00`은 날마다의 시간이다
            start_time, end_time = start_time or clock("t2"), clock("t4")
        if ends[-1] < ends[0]:
            problem = problem or f"끝({ends[-1]})이 시작({ends[0]})보다 빠름"
        after = re.match(
            r"\s*(?:이후|예정|이전)?\s*\)?"
            if m[0].count("(") > m[0].count(")")
            else r"\s*(?:이후|예정|이전)",
            text[m.end() :],
        )
        out.append(
            {
                "start": ends[0],
                "end": ends[-1],
                "start_time": start_time,
                "end_time": end_time,
                "raw": tidy(m[0] + (after[0] if after else "")),
                "at": m.span(),
                "problem": problem,
            }
        )
    return out


def method_in(text):
    """글에 마지막으로 나온 방법"""
    hits = [(m.start(), name) for name, pattern in METHODS for m in re.finditer(pattern, text)]
    return max(hits)[1] if hits else ""


def cell_rows(name, text, announced, method=""):
    """칸 하나 → 행들. 한 칸에 인터넷과 현장의 때가 함께 적혀 있으면 나눈다."""
    text = tidy(text)
    event = event_of(name)
    heads = {m for m, pattern in METHODS if re.search(pattern, name)}
    out, last = [], 0
    for m in moments(text, announced):
        between, rest = text[last : m["at"][0]], text[m["at"][1] :]
        after = re.match(r"\s*\[([^\]]+)\]|\s*※ ?(인터넷)", rest)
        how = (
            method_in(between)
            or (method_in(after[1] or after[2]) if after else "")
            or method
            or (next(iter(heads)) if len(heads) == 1 else "")
        )
        if event == "계약체결" and how in ("현장", "인터넷"):
            how = "방문계약" if how == "현장" else "전자계약"
        rank = re.findall(r"\d(?:[・·,]\s?\d)*순위", between) if event == "신청접수" else []
        out.append(
            {
                "event": event,
                "event_raw": tidy(name),
                "method": how,
                "target_group": rank[-1] if rank else "",
            }
            | {k: m[k] for k in ("start", "end", "start_time", "end_time", "raw")}
            | ({"reasons": [("날짜", m["problem"])]} if m["problem"] else {})
        )
        last = m["at"][1]
        if (
            event == "입주자 모집공고"
        ):  # 공고일은 하나다. 같은 칸에 덧붙인 다른 행사의 날짜는 이 단계가 아니다
            break
    if not out and text and text != "-":
        out.append(
            {
                "event": event,
                "event_raw": tidy(name),
                "method": "",
                "target_group": "",
                "start": "",
                "end": "",
                "start_time": "",
                "end_time": "",
                "raw": text,
            }
        )
    # 같은 때를 방법 없이 한 번, 방법과 시간을 붙여 한 번 적은 칸은 자세한 것만 남긴다
    return [
        r
        for r in out
        if r["method"]
        or not any(
            o is not r and o["method"] and (o["start"], o["end"]) == (r["start"], r["end"])
            for o in out
        )
    ]


def table_shape(block):
    """→ 줄(단계가 줄로 놓임), 열(단계가 열로 놓임), 접수(대상·방법마다의 접수 일정), 하나(한 단계의 기간) 또는 빈 글"""
    t = block["table"]
    head = [squeeze(c) for c in t["rows"][max(t["n_head"], 1) - 1]]
    if "공급단계" in head and "일정" in head:
        return "줄"
    if any(re.fullmatch(r"접수일정", h) for h in head):
        return "접수"
    dates = sum(len(moments(tidy(c), "2026-01-01")) for r in t["rows"] for c in r)
    if len({event_of(SPAN.split(h)[0]) for h in head} - {""}) >= 4 and dates >= 3:
        return "열"
    if (
        re.fullmatch(r"(?:입주지정|입주)?기간", head[0])
        and re.search(r"입주(?!자|대상)", " ".join(block["section_path"][-1:]) + head[0])
        and dates
    ):
        return "하나"
    return ""


def stacked_steps(name, cell, dated_head):
    """요약표의 한 칸에 두 단계가 위아래로 든 것을 나눈다(`9. 7.(월) | 심사서류 제출 | 9.8. ~ 9.14.`). → [(단계, 글)]"""
    out, title = [[name, []]], []
    for line in cell.split("\n"):
        if moments(line) or re.search(r"\d", line) or re.match(r"\s*[(※\-\[]", line):
            title = []
            out[-1][1].append(line)
            continue
        title.append(line)
        out[-1][1].append(line)
        event = event_of("".join(title))
        started = any(re.search(r"\d\s*\.", x) for x in out[-1][1])
        if (
            event
            and event not in ("신청접수", event_of(out[-1][0]))
            and (started or dated_head and len(out) == 1)
        ):
            del out[-1][1][-len(title) :]
            out.append([" ".join(title), []])
    return [
        (step, "\n".join(lines)) for step, lines in out if "".join(lines).strip() or len(out) == 1
    ]


def table_rows(block, shape, announced):
    t = block["table"]
    n = max(t["n_head"], 1)
    head, out = [tidy(c) for c in t["rows"][n - 1]], []

    def add(rows, i):
        return out.extend(
            r
            | {"doc_id": block["doc_id"], "page": t["row_pages"][i], "table_id": block["block_id"]}
            for r in rows
        )

    if shape == "하나":
        add(
            [
                r | {"event": "입주"}
                for r in cell_rows("입주", " ".join(t["rows"][0][1:]), announced)
            ],
            0,
        )
        return out
    if shape == "줄":
        step, when = (
            [squeeze(h) for h in head].index("공급단계"),
            [squeeze(h) for h in head].index("일정"),
        )
        for i, r in enumerate(t["rows"][n:], n):
            add(cell_rows(r[step], r[when], announced), i)
        return out
    names = [re.split(r"(?=[‘’'`]\d\d\.|20\d\d\.)", h)[0] for h in head]
    who = next(
        (c for c, h in enumerate(head) if re.search(r"대상자?$", squeeze(h)) and not event_of(h)),
        None,
    )
    how = next((c for c, h in enumerate(head) if re.fullmatch(r"신청방법|구분", squeeze(h))), None)
    for c, h in enumerate(head):  # 머리글에 날짜가 함께 적힌 표
        if event_of(names[c]) and moments(h, announced):
            add(cell_rows(names[c], h, announced), n - 1)
    for i, r in enumerate(t["rows"][n:], n):
        for c, name in enumerate(names):
            if (
                c in (who, how)
                or not event_of(name)
                or not r[c].strip()
                or squeeze(r[c]) == squeeze(head[c])
            ):
                continue
            steps = stacked_steps(name, r[c], name != head[c]) if shape == "열" else [(name, r[c])]
            rows = [
                x
                for step, text in steps
                for x in cell_rows(
                    step,
                    text,
                    announced,
                    method_in(r[how]) if how is not None and event_of(step) == "신청접수" else "",
                )
            ]
            if shape == "접수" and not any(
                x["start"] for x in rows
            ):  # 쪽이 넘어가며 갈린 시간 조각
                continue
            if who is not None:
                rows = [
                    x
                    | {
                        "target_group": x["target_group"]
                        or re.sub(r"\s*□\s*", "; ", tidy(r[who])).strip("; ")
                    }
                    for x in rows
                ]
            add(rows, i)
    return out


def shape_of(uses, row):
    return next(shape for b, _, shape in uses if b["block_id"] == row["table_id"])


def schedule_rows(blocks, doc_id, announced):
    """→ (행, 표마다의 쓰임 [(블록, 쓰임, 꼴)], 견줄 행)"""
    tables = [(b, shape) for b in blocks if b["kind"] == "table" and (shape := table_shape(b))]
    made = {b["block_id"]: table_rows(b, shape, announced) for b, shape in tables}
    # 줄로 놓인 표 > 날짜가 가장 많은 열 표. 추출에서 버린 표는 남긴 표가 없을 때만 쓴다
    ranked = sorted(
        (x for x in tables if x[1] in "줄열"),
        key=lambda x: (
            x[0]["keep"],
            x[1] == "줄",
            sum(bool(r["start"]) for r in made[x[0]["block_id"]]),
        ),
        reverse=True,
    )
    rows, uses, checks = [], [], []
    if ranked:
        rows += made[ranked[0][0]["block_id"]]
        uses.append((ranked[0][0], USED, ranked[0][1]))
    detail = [b for b, shape in tables if shape == "접수" and b["keep"]]
    if detail and any(
        r["start"] for b in detail for r in made[b["block_id"]]
    ):  # 접수는 대상과 방법을 나눠 적은 표가 더 자세하다
        checks += [r for r in rows if r["event"] == "신청접수"]
        rows = [r for r in rows if r["event"] != "신청접수"] + [
            r for b in detail for r in made[b["block_id"]]
        ]
        uses += [(b, USED, "접수") for b in detail]
    for b, shape in ranked[1:] + [(b, s) for b, s in tables if s == "하나"]:
        have = {r["event"] for r in rows if r["start"]}
        named = {r["event"] for r in rows}
        new = (
            [
                r
                for r in made[b["block_id"]]
                if r["event"] not in have and (r["start"] or r["event"] not in named)
            ]
            if b["keep"]
            else []
        )
        rows += new
        checks += [r for r in made[b["block_id"]] if r not in new]
        uses.append((b, FILL if new else CHECK, shape))
    dated = {(r["event"], r["table_id"]) for r in rows if r["start"]}
    rows = [
        r
        for r in rows
        if r["start"]
        or shape_of(uses, r) != "열"
        or (r["event"], r["table_id"]) not in dated
        or len(r["raw"]) > 12
    ]  # 요약표의 둘째 줄(`인터넷`)
    out = {}
    for r in rows:  # 합친 칸은 줄마다 되풀이된다
        key = (
            r["event"],
            r["target_group"] if r["event"] == "신청접수" else "",
            r["method"],
            r["start"],
            r["end"],
            r["raw"] if not r["start"] else "",
        )
        if key not in out or not out[key]["start_time"] and r["start_time"]:
            out[key] = r
    return list(out.values()), uses, checks
