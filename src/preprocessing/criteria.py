"""공고 하나의 소득·자산 기준 표를 대상, 가구원 수, 자녀 수, 비율마다의 행으로 바꾼다.

표의 꼴은 넷이다.
- 가구원 수가 열: `소득 기준 | 2인 가구 | 3인 가구 | …`
- 가구원 수가 줄: `가구원수 | 월평균소득금액 | 기준`, `가구원 수 | 출생자녀 수 | 적용 소득기준 | 총자산가액 | 자동차가액`
- 자녀 수가 열: `구분 | 없음 (기준) | 1인 (+10%p) | 2인 이상 (+20%p)`
- 칸 안의 글: `총자산가액 : 34,500만원 이하 … ※ … 자녀가 1명인 경우, 37,900만원 이하`
"""

import re

from .columns import header_rows, paths, squeeze, tidy
from .supply import parse_table

CRITERIA = "doc_id page table_id target_group purpose rank kind household_size children dual_income ratio_pct value unit condition_raw raw status check_reason".split()
USED, REPEAT, CHECK = "행으로 옮김", "바로 앞 표를 되풀이함", "값을 견줌"
SIZE = re.compile(r"^(\d)인(?:가구)?(이상)?(?:\(\+\d+(?:%p|p%)\))?$")
RATIO = re.compile(r"(\d{2,3})\s*(?:%|퍼센트)(?!\s*p)")
AMOUNT = re.compile(
    r"(?<![\d,])(?:(\d+)\s*억\s*)?(\d[\d,]*)\s*만\s*원|(?<![\d,])(\d{1,3}(?:,\d{3}){2,})\s*원?"
)
LATE, OLD = "1명", "1명 + 이전 출생 자녀"
APPLY, QUOTA, SCORE, RENT, BY_RATIO = "신청자격", "우선배정", "가점", "임대조건", "가산 적용 금액표"
SEGMENT = re.compile(
    r"(?=[※□▶○•■]|(?<![,·①②③④] )(?<![,·①②③④])[①②③④⑤]|\[단|\[?단,)"
)  # `④ ①, ②, ③에 해당하지 않는 경우`는 가르지 않는다


def children_of(text):
    """2023. 3. 28. 이후 출생한 자녀 수. `①에 해당`처럼 번호로만 적은 것은 공고의 뜻(① 1명, ② 2명 이상, ③ 1명과 이전 출생 자녀)대로 읽는다."""
    s = squeeze(text)
    if re.search(r"해당하지않는", s):
        return ""
    if re.fullmatch(r"없음(?:\(.*\))?|0인", s):
        return "0명"
    marks = "해당" in s
    two = re.search(r"2[명인]이상", s) or marks and "②" in s
    old = re.search(r"이전출생", s) or marks and "③" in s
    one = re.search(r"(?<!\d)1[명인]", s) or marks and "①" in s
    return " 또는 ".join(filter(None, ["2명 이상" if two else "", OLD if old else ""])) or (
        LATE if one else ""
    )


def dual_of(text):
    s = squeeze(text)
    if s in ("X", "×", "x"):
        return "맞벌이 아님"
    return (
        "맞벌이"
        if s in ("○", "O", "◯") or re.search(r"맞벌이|배우자소득있는|모두소득이있는", s)
        else "맞벌이 아님"
        if re.match(r"일반(?:신혼부부|산단근로자)?", s)
        else ""
    )


def target_of(block, fallback):
    """절 제목에 적힌 대상. `3-1. 대학생 계층`, `■ 신혼부부Ⅰ`"""
    for h in reversed(block["section_path"]):
        s = tidy(re.sub(r"^(?:\d+-\d+\.?|[■○▶])\s*(?:\(예비\) ?(?=신혼))?", "", h))
        if (
            re.fullmatch(r"(?:대학생|청년|신혼부부|고령자|산업단지|주거급여|한부모)[^:]{0,25}", s)
            and len(s) < 30
            and not re.search(r"기준|요건|자격", s)
        ):
            return s
    return fallback


def amount(text):
    """칸 하나의 금액(원). `4,576,036원 이하`, `66,200만원`, `3억 6,200만원`"""
    m = AMOUNT.search(text)

    def whole(x):
        return int(x.replace(",", "")) if x else 0

    return (whole(m[3]) or whole(m[1]) * 10**8 + whole(m[2]) * 10**4) if m else None


def kind_of(text):
    s = squeeze(text)
    return "자동차" if s.startswith("자동차") else "총자산" if re.match(r"총?자산", s) else ""


def grid_rows(names, rows, condition):
    """가구원 수나 자녀 수가 열이나 줄인 표 → [(줄 번호, 행)]. names는 열 이름(위아래로 이은 것)이다."""
    last = [squeeze(n.split(">")[-1]) for n in names]
    sizes = {c: SIZE.match(n) for c, n in enumerate(last) if SIZE.match(n)}
    out = []
    if len(sizes) >= 1 and not any("자녀" in n for n in names):  # 가구원 수가 열
        for i, r in rows:
            if any(amount(c) is None and c.strip(" -\n") and k in sizes for k, c in enumerate(r)):
                continue
            label = " / ".join(
                dict.fromkeys(tidy(c) for k, c in enumerate(r) if k not in sizes and c.strip())
            )
            ratio = RATIO.search(label)
            for c, m in sizes.items():
                if (value := amount(r[c])) and ratio:
                    who = re.search(
                        r"((?:대학생|청년|신혼부부|고령자)[가-힣·]*) ?계층",
                        label.split(" / ")[-1].split("(")[0],
                    )
                    out.append(
                        (
                            i,
                            {
                                "kind": "소득",
                                "household_size": f"{m[1]}인" + (" 이상" if m[2] else ""),
                                "ratio_pct": int(ratio[1]),
                                "value": value,
                                "raw": tidy(r[c]),
                                "dual_income": dual_of(label),
                                "children": children_of(re.sub(r"\d인 ?가구", "", label)),
                                "target": f"{who[1]} 계층"
                                if who
                                else "공통"
                                if re.search(r"/ 공통", label)
                                else "",
                                "condition_raw": label,
                            },
                        )
                    )
        return out

    def find(pattern):
        return next((c for c, n in enumerate(last) if re.search(pattern, n)), None)

    size, kids, dual = find(r"^가구원수$"), find(r"자녀수"), find(r"맞벌이여부")
    if size is not None:  # 가구원 수가 줄
        who = find(r"^구분$|신청자$")
        for i, r in rows:
            m = re.match(r"(\d)인(이상)?$", squeeze(r[size]))
            if not m:
                continue
            base = {
                "household_size": f"{m[1]}인" + (" 이상" if m[2] else ""),
                "children": children_of(r[kids]) if kids is not None else "",
                "dual_income": dual_of(r[dual]) if dual is not None else "",
                "target": tidy(r[who]) if who is not None else "",
            }
            for c, cell in enumerate(r):
                if c in (size, kids, dual, who):
                    continue
                pair = r[c + 1] if c + 1 < len(r) and last[c + 1] == "기준" else ""
                ratio, value = RATIO.search(pair or last[c]), amount(cell)
                row = base | {
                    "dual_income": base["dual_income"] or dual_of(names[c].split(">")[0]),
                    "raw": tidy(cell),
                    "condition_raw": tidy(names[c].replace(">", " > ")),
                }
                if value and (kind := kind_of(last[c])):
                    out.append((i, row | {"kind": kind, "value": value, "ratio_pct": ""}))
                elif value and ratio:
                    out.append(
                        (i, row | {"kind": "소득", "value": value, "ratio_pct": int(ratio[1])})
                    )
                elif "적용소득기준" in last[c] and (own := RATIO.search(cell)):
                    out.append(
                        (
                            i,
                            row
                            | {"kind": "소득 비율", "value": int(own[1]), "ratio_pct": int(own[1])},
                        )
                    )
        return out
    for i, r in rows:  # 자녀 수가 열
        if not (kind := kind_of(r[0])):
            continue
        for c in range(1, len(r)):
            name, value = names[c].split(">")[-1], amount(r[c])
            if (
                value
                and len(tidy(r[c])) < 25
                and re.search(r"자녀|없음|해당|기 ?본|\d인", names[c])
            ):
                out.append(
                    (
                        i,
                        {
                            "kind": kind,
                            "value": value,
                            "raw": tidy(r[c]),
                            "children": children_of(name),
                            "condition_raw": tidy(name),
                        },
                    )
                )
            elif (
                value and "출생한 자녀" in tidy(r[c]) and len(tidy(r[c])) < 110
            ):  # 추출하며 열 이름과 값이 한 칸에 붙은 표
                out.append(
                    (
                        i,
                        {
                            "kind": kind,
                            "value": value,
                            "raw": tidy(r[c])[-20:],
                            "children": children_of(r[c]),
                            "condition_raw": tidy(r[c]),
                        },
                    )
                )
    return out


def text_rows(cell, label, rank=""):
    """칸 안의 글에 적힌 총자산과 자동차 기준. 금액마다 앞의 기호(※, ①, □, [단)부터의 글을 조건으로 본다."""
    out, base = [], kind_of(label)
    for part in SEGMENT.split(tidy(cell)):
        for m in AMOUNT.finditer(part):
            named = re.findall(r"총 ?자산|자동차", part[max(0, m.start() - 25) : m.start()])
            kind = ("자동차" if named[-1] == "자동차" else "총자산") if named else base
            if not kind or "평균금액" in part[max(0, m.start() - 12) : m.start()]:
                continue
            ranks = re.findall(r"(\d(?:[·,]\d)*) ?순위(?!에 해당하지)", part[: m.start()])
            out.append(
                {
                    "kind": kind,
                    "value": amount(m[0]),
                    "raw": tidy(m[0]),
                    "children": children_of(part[: m.start()])
                    if re.search(r"출[생산]", part[: m.start()])
                    else "",
                    "rank": f"{ranks[-1]}순위" if ranks else rank,
                    "condition_raw": part[: m.end()].strip()[-160:],
                }
            )
    return out


def melted_rows(cell):
    """칸 안의 소득 표가 열 순서의 글로 풀린 것(50번): `소득 기준 80%이하 130%이하 200%이하 … 2인 가구 (+10p%) 5,279,643 8,212,778 12,319,167 3인 가구 …`"""
    text = tidy(cell)
    head = re.search(r"소득 기준((?: \d+% ?이하)+)", text)
    ratios = [int(x) for x in re.findall(r"(\d+)%", head[1])] if head else []
    out = []
    for m in (
        re.finditer(r"(\d)인 가구(?: \(\+10p%\))?((?: \d{1,3}(?:,\d{3}){2})+)", text)
        if ratios
        else ()
    ):
        values = m[2].split()
        if len(values) == len(ratios):
            dual = re.search(r"맞벌이[^()\d]{0,8}(\d+)% ?이하", text)
            out += [
                {
                    "kind": "소득",
                    "household_size": f"{m[1]}인",
                    "ratio_pct": p,
                    "value": amount(v),
                    "raw": v,
                    "dual_income": "맞벌이" if dual and int(dual[1]) == p else "",
                    "condition_raw": f"소득 기준 {p}%이하",
                }
                for p, v in zip(ratios, values, strict=False)
            ]
    return out


def table_criteria(block, near, fallback):
    """표 하나 → 행들. 읽을 것이 없으면 빈 목록"""
    t = block["table"]
    n = header_rows(t)
    names, rows, made = paths(t["rows"][:n], tidy), list(enumerate(t["rows"]))[n:], []
    caption = re.match(r"\[(.+)\]\n", block["text"])
    spot = next(
        (
            tidy(x).strip("-* ")
            for x in reversed(near)
            if re.search(r"주택 신청 시$|가산적용 상세", tidy(x))
        ),
        "",
    )
    condition = " / ".join(
        dict.fromkeys(
            filter(
                None,
                [
                    tidy(caption[1])
                    if caption and squeeze(caption[1]) not in ("소득", "자산", "총자산", "자동차")
                    else "",
                    spot,
                ],
            )
        )
    )
    inner = next(
        (
            k
            for k, (_, r) in enumerate(rows)
            if sum(bool(re.match(r"\d인가구", squeeze(c))) for c in r) >= 2
        ),
        None,
    )
    if inner is not None:  # 칸 안에 든 표의 머리글이 본문 줄에 있다
        made += grid_rows([tidy(c) for c in rows[inner][1]], rows[inner + 1 :], condition)
    else:
        made += grid_rows(names, rows, condition)
    if not made or inner is not None:
        head = [squeeze(x) for x in names]
        ranks = {}  # `1순위 | 2순위 | 3순위`를 머리글로 쓴 열
        for _, r in rows:
            for c, cell in enumerate(r):
                if len(cell) < 8 and re.fullmatch(r"\d순위", squeeze(cell)):
                    ranks.setdefault(c, squeeze(cell))
        for i, r in rows:
            first = tidy(r[0])
            rank = re.fullmatch(r"(\d(?:[·,]\d)*) ?순위", first)
            for c, cell in enumerate(r[1:], 1):
                if c > 1 and cell == r[c - 1]:
                    continue
                if not re.search(r"\d\s*만?\s*원|소득", cell):
                    continue
                column = ranks.get(c, "")
                made += [
                    (i, x)
                    for x in text_rows(cell, first, first if rank else column)
                    + (melted_rows(cell) if first == "소득" else [])
                ]
                if "소득" in tidy(cell) and (rank or "소득기준" in head):
                    for m in re.finditer(r"\((\d)인\) ?([\d,]+)원", tidy(cell)):
                        ratio = RATIO.search(tidy(cell))
                        made.append(
                            (
                                i,
                                {
                                    "kind": "소득",
                                    "household_size": f"{m[1]}인",
                                    "value": int(m[2].replace(",", "")),
                                    "ratio_pct": int(ratio[1]) if ratio else "",
                                    "raw": m[0],
                                    "rank": first,
                                    "condition_raw": tidy(cell)[:80],
                                },
                            )
                        )
                    if (
                        "소득기준" in head
                        and head.index("소득기준") == c
                        and (
                            m := re.search(
                                r"소득의 (\d+)% 이하(?: ?\([^()]*경우 (\d+)% 이하\))?", tidy(cell)
                            )
                        )
                        and "(1인)" not in tidy(cell)
                    ):
                        made += [
                            (
                                i,
                                {
                                    "kind": "소득 비율",
                                    "value": int(v),
                                    "ratio_pct": int(v),
                                    "dual_income": d,
                                    "rank": first,
                                    "raw": f"{v}% 이하",
                                    "condition_raw": tidy(cell)[:120],
                                },
                            )
                            for v, d in ((m[1], ""), (m[2], "맞벌이"))
                            if v
                        ]
    out, section = [], target_of(block, fallback)
    for i, x in made:
        who = x.pop("target", "")
        row = (
            {"household_size": "", "children": "", "dual_income": "", "ratio_pct": "", "rank": ""}
            | x
            | {
                "doc_id": block["doc_id"],
                "page": t["row_pages"][i],
                "table_id": block["block_id"],
                "unit": "%" if x["kind"] == "소득 비율" else "원",
                "target_group": section
                if not who or squeeze(who) == squeeze(re.sub(r" ?계층$", "", section))
                else who
                if section == fallback
                else f"{section} - {who}",
                "condition_raw": " / ".join(filter(None, [condition, x["condition_raw"]])),
            }
        )
        if row not in out:
            out.append(row)
    return out


def criteria_rows(blocks, doc_id, fallback):
    """→ (행, 표마다의 쓰임, 견줄 행, 기준을 적은 듯한데 못 읽은 표)"""
    from .notice_supply import before

    rows, uses, checks, missed, extra = [], [], [], [], []
    for i, b in enumerate(blocks):
        if b["kind"] != "table" or not b["keep"]:
            continue
        near = before(blocks, i, 6)
        if parse_table(b, " ".join(near[-4:])):
            continue
        made = table_criteria(b, near, fallback)
        about = bool(
            re.search(
                r"소득|자산",
                " ".join(
                    b["section_path"]
                    + [c for r in b["table"]["rows"][: b["table"]["n_head"]] for c in r]
                ),
            )
        )
        if not made:
            if about and len(AMOUNT.findall(b["text"])) >= 3:
                missed.append(b)
            continue
        values = {(r["kind"], r["household_size"], r["ratio_pct"], r["value"]) for r in made}
        last = {
            (r["kind"], r["household_size"], r["ratio_pct"], r["value"])
            for r in rows
            if uses and r["table_id"] == uses[-1][0]["block_id"]
        }
        if last and values <= last and b["page_start"] == uses[-1][0]["page_end"]:
            uses.append((b, REPEAT, "칸 안의 표"))
        elif any("요약" in h for h in b["section_path"]) and all(r["kind"] == "소득" for r in made):
            checks += made
            uses.append((b, CHECK, "요약"))
        elif (
            re.search(r"소득|자산", " ".join(b["section_path"]))
            or all(r["kind"].startswith("소득") for r in made)
            or any(r["household_size"] for r in made)
        ):
            rows += made
            uses.append((b, USED, "기준"))
        else:
            extra.append((b, made))
    for b, made in extra:  # 순위 표나 요약표의 글에만 적힌 자산 기준. 기준 표에 없는 것만 더한다
        have = {(r["kind"], r["rank"], r["value"]) for r in rows} | {
            (r["kind"], "", r["value"]) for r in rows
        }
        new = [
            r
            for r in made
            if (r["kind"], r["rank"], r["value"]) not in have
            and (r["kind"], "", r["value"]) not in have
        ]
        rows += new
        checks += [r for r in made if r not in new]
        uses.append((b, USED if new else CHECK, "글"))
    if not any(r["kind"] == "총자산" for r in rows):  # 자산 기준을 표 없이 글로만 적은 공고
        for b in blocks:
            if (
                b["kind"] == "text"
                and b["keep"]
                and re.search(
                    r"(?:총 ?자산|자동차)[^\d]{0,20}기준[^\d]{0,12}\d[\d,]*만 ?원", tidy(b["text"])
                )
            ):
                for x in text_rows(b["text"], ""):
                    who = re.findall(
                        r"대학생 계층|청년 계층|신혼부부 계층|고령자", tidy(b["text"])
                    ) or [target_of(b, fallback)]
                    rows.append(
                        {
                            "household_size": "",
                            "children": "",
                            "dual_income": "",
                            "ratio_pct": "",
                            "unit": "원",
                        }
                        | x
                        | {
                            "doc_id": doc_id,
                            "page": b["page_start"],
                            "table_id": b["block_id"],
                            "target_group": ", ".join(who),
                        }
                    )
                uses.append((b, USED, "문단"))
    # 표에는 비율만 적고, 그 비율이 맞벌이의 것이라는 말은 순위 표에 적은 공고
    dual = {
        r["ratio_pct"]
        for r in rows
        if r["dual_income"] == "맞벌이" and r["kind"] == "소득 비율" and r["rank"]
    }
    for r in rows:
        if r["kind"] == "소득" and not r["dual_income"] and r["ratio_pct"] in dual:
            r["dual_income"] = "맞벌이"
            r["condition_raw"] += " / 맞벌이인 경우의 비율"
    set_purpose(rows, blocks)
    return rows, uses, checks, missed


def set_purpose(rows, blocks):
    """그 기준을 어디에 쓰는가. 표에는 금액만 있고 쓰임은 절 제목이나 다른 표에 적혀 있어, 그대로 두면 모두 신청자격으로 읽힌다.

    한 표의 같은 사람에게 비율이 둘 이상이면 가장 높은 것이 신청자격이고, 낮은 것은 가점이나 임대조건을 가른다(01번의 청년 50%, 48번의 80%).
    """
    tables = {b["block_id"]: b for b in blocks}
    scored = {
        int(p)
        for b in blocks
        if b["kind"] == "table" and re.search(r"가점|배점", b["text"] + " ".join(b["section_path"]))
        for p in re.findall(r"소득 ?기준 ?(\d+) ?% ?이하", tidy(b["text"]))
    }
    rented = {
        int(p)
        for b in blocks
        for p in re.findall(r"시세의? ?\d+ ?%[^%]{0,60}소득 ?(\d+) ?%", tidy(b["text"]))
    }

    def same_person(r):
        return tuple(
            r[k]
            for k in (
                "table_id",
                "target_group",
                "rank",
                "kind",
                "household_size",
                "children",
                "dual_income",
            )
        )

    highest = {}
    for r in rows:
        if r["ratio_pct"]:
            highest[same_person(r)] = max(r["ratio_pct"], highest.get(same_person(r), 0))
    for r in rows:
        path, said = " ".join(tables[r["table_id"]]["section_path"]), r["condition_raw"]
        lower = r["ratio_pct"] and r["ratio_pct"] < highest[same_person(r)]
        r["purpose"] = (
            QUOTA
            if re.search(r"우선 ?(?:배정|공급)", path)
            else BY_RATIO
            if "가산적용 상세" in said
            else RENT
            if path
            and "임대조건" in tables[r["table_id"]]["section_path"][-1]
            or lower
            and "임대조건" in said
            else APPLY
            if not lower
            else SCORE
            if r["ratio_pct"] in scored
            else RENT
            if r["ratio_pct"] in rented
            else ""
        )
        if not r["purpose"]:
            r["reasons"] = [
                (
                    "필수 속성",
                    f"소득 비율이 둘 이상인데 {r['ratio_pct']}%를 어디에 쓰는지 찾지 못함",
                )
            ]
