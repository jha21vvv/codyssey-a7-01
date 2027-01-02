"""공고의 공급, 일정, 자격 기준 표 → data/processed/tables의 CSV 세 개.

    PYTHONPATH=src python -m preprocessing.normalize

입력은 data/processed/blocks와 data/raw/housing_lists다. 걸린 행은 `확인 필요`로 두고 까닭을 적는다(규칙: experiments/normalization/check_rules.md).
떼어 둔 공고 13개도 넣지만 내용은 화면에 내지 않고 수만 센다.
"""

import csv
import json
import re
from collections import Counter, defaultdict
from pathlib import Path
from statistics import median

from .columns import squeeze
from .criteria import CRITERIA, criteria_rows
from .housing_list import PLANNED, list_record, list_rows
from .notice_supply import UNREAD, supply_rows
from .schedule import SCHEDULE, schedule_rows
from .supply import IN_ATTACHMENT, KRW, LUMP, MEAN, RAW, SHARE, SUPPLY, count_units

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "data/processed/tables"
FINAL = json.loads((ROOT / "eval/final_notices.json").read_text(encoding="utf-8"))
HELD_OUT = {*FINAL["final"].values(), *FINAL["held_out_with_them"]}
OK, HOLD = "ok", "확인 필요"
SOURCES = "doc_id page_start page_end table_id file use detail rows".split()
CONFIRMED = (
    ROOT / "data/confirmed_tables.csv"
)  # 원문을 열어 확인한 것. 사람이 쓴 파일이고 코드가 고치지 않는다
IN_FAILURES = "failures.csv의 쪽"


def read_jsonl(path):
    return [json.loads(line) for line in Path(path).read_text(encoding="utf-8").splitlines()]


def read_csv(path):
    with open(path, encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def write_csv(path, fields, rows):
    with open(path, "w", encoding="utf-8-sig", newline="") as f:
        out = csv.DictWriter(f, fields, extrasaction="ignore", restval="", lineterminator="\n")
        out.writeheader()
        out.writerows(rows)


def flag(row, check, why):
    if (check, why) not in row.setdefault("reasons", []):
        row["reasons"] = row["reasons"] + [(check, why)]


# ---- 공고 하나를 읽는다


def read_notice(meta, root=ROOT):
    """→ {supply, schedule, criteria, checks, uses, unknown, missed}. uses는 [(블록 또는 파일, 표, 쓰임, 까닭)]"""
    doc_id = meta["doc_id"]
    blocks = read_jsonl(root / f"data/processed/blocks/{doc_id}.jsonl")
    group = (re.search(r"\((.+)\)", meta["type"]) or [0, meta["type"]])[1]
    supply, uses, checks, unknown, parsed = supply_rows(blocks, doc_id, meta["title"])
    uses = [(b, "supply", use, why) for b, use, why in uses]
    if record := list_record(doc_id, root):
        book = root / "data" / record["file"]
        listed, strange = list_rows(book, doc_id, group, planned=not record["is_final"])
        for r in supply:
            r["note"] = r["note"].replace(IN_ATTACHMENT, f"호별 금액은 첨부 주택목록({book.name})")
        supply += listed
        unknown += [(None, name) for name in strange]
        uses.append((book, "supply", "행으로 옮김", "첨부 주택목록"))
    blank = dict.fromkeys(SUPPLY, "") | {
        k: None for k in ("area_m2", "units", "units_incl_waitlist", "units_built", *KRW.values())
    }
    supply = [blank | r for r in supply]
    for lot, who in only_for(blocks):
        for r in supply:
            if lot in squeeze(r["address"]):
                r["target_group"] = who
    names = notice_incomes(supply)
    for r in supply:
        if r["level"] == "주택별":
            r["income_group"] = names.get(r["income_group"], r["income_group"])
    schedule, used, again = schedule_rows(blocks, doc_id, meta["announce_date"] or "")
    uses += [(b, "schedule", use, why) for b, use, why in used]
    criteria, used, _, missed = criteria_rows(blocks, doc_id, group)
    uses += [(b, "criteria", use, why) for b, use, why in used] + [
        (b, "criteria", UNREAD, "기준을 적은 듯한데 읽지 못함") for b in missed
    ]
    return {
        "meta": meta,
        "blocks": blocks,
        "supply": supply,
        "schedule": schedule,
        "criteria": criteria,
        "checks": checks,
        "schedule_checks": again,
        "uses": uses,
        "unknown": unknown,
        "missed": missed,
        "totals": {
            p["block"]["block_id"]: [count_units(t["by"]) for t in p["totals"]]
            for p in parsed
            if p["totals"]
        },
    }


def only_for(blocks):
    """한 신청유형만 받는 집 → [(지번, 신청유형)]. 23번은 단지 칸에 `… 성산동 3-20) *‘이공계 인재’ 신청유형만 신청가능`이라고 적었다. 목록에는 이 말이 없다."""
    found = {}
    for b in blocks:
        for cell in (c for row in (b.get("table") or {}).get("rows", []) for c in row):
            text = " ".join(cell.split())
            who = re.search(r"[‘']([^’']+)[’'] ?신청유형만 신청 ?가능", text)
            lot = re.search(r"[가-힣]+동\d*가? ?\d+(?:-\d+)?", text)
            if who and lot:
                found[squeeze(lot[0])] = who[1]
    return list(found.items())


def notice_incomes(supply):
    """목록의 소득 구간 → 공고문의 이름. 공고문의 평균 금액이 목록의 평균과 모두 맞는 구간이 하나뿐일 때만 잇는다.

    41번의 목록은 머리글에 소득 50%와 70%라고 적었지만 금액은 공고문의 80%와 130% 구간이다(다른 공고의 머리글이 남은 것). 목록의 글은 condition_raw에 남는다."""

    def groups(rows):
        out = defaultdict(list)
        for r in rows:
            home = squeeze(r["complex_name"]), r["housing_type"], r["income_group"]
            out[home].append(r)
        return out

    told = {
        home: rows[0]
        for home, rows in groups(r for r in supply if r["rent_option"] == MEAN).items()
        if len(rows) == 1
    }
    seen = defaultdict(list)
    for (name, kind, income), rows in groups(r for r in supply if r["source_file"]).items():
        mean = sum(r["deposit_krw"] or 0 for r in rows) / len(rows)
        for (name2, kind2, income2), r in told.items():
            if (name, kind) == (name2, kind2) and r["units"] == len(rows):
                seen[income, income2].append(abs(mean - r["deposit_krw"]) < 1000)
    good = [pair for pair, same in seen.items() if all(same)]
    once = Counter(mine for mine, _ in good)
    return {mine: theirs for mine, theirs in good if once[mine] == 1}


# ---- 검사. 걸린 행에 (검사, 까닭)을 단다


def check_required(n):
    for r in n["supply"]:
        lacks = [
            name
            for name, empty in (
                ("단지 이름", not (r["complex_name"] or r["address"])),
                ("주택형과 넓이", not r["housing_type"] and not r["area_raw"]),
                (
                    "금액",
                    r.get("deposit_krw") is None
                    and IN_ATTACHMENT not in r["note"]
                    and "호별 금액은" not in r["note"],
                ),
                (
                    "월 임대료",
                    r.get("deposit_krw") is not None
                    and r.get("monthly_rent_krw") is None
                    and r["rent_option"] != LUMP,
                ),
                (
                    "호수",
                    PLANNED not in r["note"]
                    and all(
                        r.get(k) is None for k in ("units", "units_incl_waitlist", "units_built")
                    ),
                ),
            )
            if empty
        ]
        if lacks:
            flag(r, "필수 속성", f"{', '.join(lacks)}이(가) 빔")
    for r in n["schedule"]:
        if not r["event"] or not r["start"] and not r["raw"]:
            flag(r, "필수 속성", "단계나 날짜가 빔")
    for r in n["criteria"]:
        if not r["target_group"] or not r["kind"] or r["value"] is None:
            flag(r, "필수 속성", "대상, 종류, 값 가운데 빈 것이 있음")


def check_money(n):
    groups, homes = defaultdict(list), defaultdict(list)
    for r in n["supply"]:
        whole, first, rest = (r.get(KRW[k]) for k in ("deposit", "down_payment", "balance"))
        if None not in (whole, first, rest) and first + rest != whole:
            flag(r, "금액의 합", f"계약금 {first:,} + 잔금 {rest:,} ≠ 보증금 {whole:,}")
        for k in ("deposit_krw", "monthly_rent_krw"):
            if r.get(k):
                who = r["target_group"] if r["level"] == "주택별" else ""
                groups[k, r["level"], who, r["income_group"], r["rent_option"]].append(r)
        homes[
            tuple(
                squeeze(str(r.get(k, "")))
                for k in (
                    "level",
                    "supply_type",
                    "complex_name",
                    "address",
                    "unit_no",
                    "housing_type",
                    "area_raw",
                    "target_group",
                    "income_group",
                    "rent_option",
                    "condition_raw",
                )
            )
        ].append(r)
    for (k, *_), rows in groups.items():
        middle = median(r[k] for r in rows)
        for r in rows:
            if not middle / 10 <= r[k] <= middle * 10:
                flag(
                    r,
                    "동떨어진 금액",
                    f"{'보증금' if k == 'deposit_krw' else '월 임대료'} {r[k]:,}원이 같은 조건의 가운데 값 {middle:,.0f}원과 10배 넘게 다름",
                )
    for rows in homes.values():
        if len({(r.get("deposit_krw"), r.get("monthly_rent_krw")) for r in rows}) > 1:
            for r in rows:
                flag(r, "겹친 행", "단지, 주택형, 대상, 조건이 같은데 금액이 다름")


def unit_sum(rows, key):
    return sum({r["units_group"]: r[key] for r in rows if r.get(key) is not None}.values())


def check_units(n):
    """합계 줄, 절 제목의 총 호수, 메타데이터의 모집 호수. 주택형별 표가 있으면 그것으로, 없으면 주택목록으로 센다."""
    meta, rows = n["meta"], n["supply"]
    level = "주택형별" if any(r["level"] == "주택형별" for r in rows) else "주택별"
    main = [r for r in rows if r["level"] == level]
    # 메타데이터의 units는 신규의 호수와 재공급의 예비자까지 합친 수를 더한 것이다. 셰어형 사전모집은 넣지 않는다
    wanted = [
        r
        | {
            "wanted": r["units_incl_waitlist"]
            if r["units_incl_waitlist"] is not None
            else r["units"]
        }
        for r in main
        if r["supply_type"] != SHARE
    ]
    found = {
        "units": unit_sum(wanted, "wanted"),
        "recruit_incl_waitlist": unit_sum(main, "units_incl_waitlist"),
    }
    n["unit_sums"] = {"level": level} | found
    for key, name in (("units", "모집 호수"), ("recruit_incl_waitlist", "예비자까지의 모집 수")):
        if (
            meta.get(key)
            and found[key]
            and meta[key] != found[key]
            and not (key == "units" and meta.get("recruit_incl_waitlist") and level == "주택형별")
        ):
            for r in main:
                flag(
                    r,
                    "호수의 합",
                    f"{name}의 합 {found[key]:,}이 메타데이터의 {meta[key]:,}과 다름",
                )
    of_table = defaultdict(list)
    for r in main:
        of_table[r["table_id"]].append(r)
    for table_id, lines in n["totals"].items():
        rows_ = of_table.get(table_id, [])
        for i, key in enumerate(("units", "units_incl_waitlist", "units_built")):
            told, got = [t[i] for t in lines if t[i]], unit_sum(rows_, key)
            if (
                told and got and got not in (*told, sum(told))
            ):  # 묶음마다 합계 줄이 따로 있는 표는 그 합과 견준다
                for r in rows_:
                    flag(r, "호수의 합", f"합계 줄의 {told}과 표의 합 {got:,}이 다름({key})")
    titles = defaultdict(list)
    for b, table, _, _ in n["uses"]:
        if table == "supply" and isinstance(b, dict) and b["block_id"] in of_table:
            for h in reversed(b["section_path"]):
                if m := re.search(r"(?:공급|세대|모집)[^\d]{0,12}(\d[\d,]*) ?(?:호|세대|실)", h):
                    titles[h, int(m[1].replace(",", ""))] += [
                        r for r in of_table[b["block_id"]] if r["supply_type"] != SHARE
                    ]
                    break
    for (_, told), rows_ in titles.items():
        got = {
            unit_sum(rows_, "units"),
            unit_sum(rows_, "units_incl_waitlist"),
            unit_sum(rows_, "units_built"),
        }
        if rows_ and told not in got:
            for r in rows_:
                flag(r, "호수의 합", f"절 제목의 {told:,}과 표의 합이 다름")


def check_twice(n):
    """같은 집의 기본 금액이 두 표에 있으면 견준다. 범위로 적은 표는 그 안에 드는지 본다."""

    def key(r):
        return (
            squeeze(r["complex_name"]),
            squeeze(r["housing_type"]),
            squeeze(r["target_group"]),
        )

    own = defaultdict(list)
    for r in n["supply"]:
        if r.get("deposit_krw") is not None:
            own[key(r)].append(r)
    n["twice"] = Counter()
    for role, rows in n["checks"]:
        for r in rows:
            if r.get("deposit_krw") is None or role in ("범위", "예시"):
                continue
            mine = [x for x in own.get(key(r), []) if x["rent_option"] == r["rent_option"]]
            if mine:
                same = any(
                    (x["deposit_krw"], x["monthly_rent_krw"])
                    == (r["deposit_krw"], r["monthly_rent_krw"])
                    for x in mine
                )
                n["twice"][role, same] += 1
                if not same:
                    for x in mine:
                        flag(
                            x,
                            "두 표의 값",
                            f"{r['table_id']}에는 보증금 {r['deposit_krw']:,}, 임대료 {r['monthly_rent_krw'] or 0:,}",
                        )


def check_dates(n):
    """메타데이터의 공고일, 접수 기간, 발표일과 견준다."""
    meta = n["meta"]

    def of(event):
        return [r for r in n["schedule"] if r["event"] == event and len(r["start"]) == 10]

    n["dates"] = {}
    for event, told, got in (
        ("입주자 모집공고", meta.get("announce_date"), lambda rows: min(r["start"] for r in rows)),
        ("신청접수", meta.get("apply_start"), lambda rows: min(r["start"] for r in rows)),
        ("신청접수", meta.get("apply_end"), lambda rows: max(r["end"] for r in rows)),
        (
            "당첨자 발표",
            meta.get("result_date"),
            lambda rows: told if told in {r["start"] for r in rows} else rows[-1]["start"],
        ),
    ):
        rows = of(event)
        if told and rows and got(rows) != told:
            for r in rows:
                flag(r, "날짜", f"표의 {got(rows)}이(가) 메타데이터의 {told}과(와) 다름")
        n["dates"][event, told] = bool(rows)


def check_text(n, pages):
    """옮긴 원문 값이 그 쪽의 PDF 글에 있는가. pages(쪽) → 빈칸을 뺀 글"""
    for r in n["supply"]:
        if r.get("source_file"):
            continue
        raws = [
            re.sub(r"\((?:원|천원|만원|단위모름)\)$", "", squeeze(r.get(RAW[k]) or "")) for k in RAW
        ]
        lost = [x for x in raws if x and x != "-" and x not in pages(r["page"])]
        if lost:
            flag(r, "원문에 있는 값", f"{', '.join(lost)}이(가) {r['page']}쪽의 글에 없음")
        if r["area_page"] and any(
            x not in pages(r["area_page"]) for x in re.findall(r"\d[\d.]*", r["area_raw"])
        ):
            flag(r, "원문에 있는 값", f"넓이 {r['area_raw']}이(가) {r['area_page']}쪽의 글에 없음")
    for r in (
        n["schedule"] + n["criteria"]
    ):  # 칸 안에서 줄이 바뀌면 글의 순서가 달라져 조각마다 찾는다
        near = pages(r["page"]) + pages(r["page"] + 1)
        if any(dots(part) not in near for part in r["raw"].split()):
            flag(r, "원문에 있는 값", f"원문 값이 {r['page']}쪽의 글에 없음")


def failure_pages(rows):
    """failures.csv에 적힌 (공고, 쪽). `5~10쪽`, `25쪽과 28쪽`처럼 글에 적힌 쪽도 센다. 다른 공고를 가리킨 `45번 15쪽`은 뺀다."""
    out = {}
    for r in rows:
        text = re.sub(r"\d+번 \d+쪽", "", f"{r['missing_field']} {r['reason']}")
        found = {int(r["page"])} if r["page"] else set()
        for part in re.findall(r"([\d~·]+)쪽", text):
            for a, b in re.findall(r"(\d+)(?:~(\d+))?", part):
                found |= set(range(int(a), int(b or a) + 1))
        for page in found - {8} if "등 8쪽에" in text else found:
            out.setdefault((r["doc_id"], page), []).append(r["missing_field"])
    return out


def settle(notices, failures, confirmed):
    """까닭이 달린 행의 상태를 정한다. 원문을 열어 확인한 것(confirmed)만 `ok`로 둔다. only가 있으면 까닭에 그 값이 든 행에만 쓴다."""
    seen = defaultdict(list)
    for c in confirmed:
        seen[c["table_id"], c["check"]].append(c)
    for n in notices:
        for table in ("supply", "schedule", "criteria"):
            for r in n[table]:
                if (r["doc_id"], r.get("page")) in failures:
                    flag(r, IN_FAILURES, "추출이 잘못 읽은 적이 있는 쪽이라 원문과 맞춰 봐야 함")
                left, notes = [], []
                for check, why in r.get("reasons", []):
                    c = next(
                        (
                            c
                            for c in seen[r["table_id"], check]
                            if not c["only"]
                            or any(
                                re.search(rf"(?<![\d,]){re.escape(part)}", why)
                                for part in c["only"].split("|")
                            )
                        ),
                        None,
                    )
                    if c:
                        notes.append(f"원문 확인({check}): {c['note']}")
                    else:
                        left.append(f"{check}: {why}")
                r["status"] = HOLD if left else OK
                r["check_reason"] = " / ".join(dict.fromkeys(left + notes))


def dots(text):
    return re.sub(r"\.\.+", ".", text)


def page_reader(path):
    import pymupdf

    book, seen = pymupdf.open(path), {}

    def text(page):
        if page not in seen:
            seen[page] = (
                dots(re.sub(r"[\s\x00-\x1f]", "", book[page - 1].get_text()))
                if 0 < page <= len(book)
                else ""
            )
        return seen[page]

    return text


def run(root=ROOT, only=None):
    notices = []
    for meta in read_jsonl(root / "data/metadata.jsonl"):
        if only and meta["doc_id"] not in only:
            continue
        try:
            n = read_notice(meta, root)
            for check in (check_required, check_money, check_units, check_twice, check_dates):
                check(n)
            check_text(n, page_reader(root / "data" / meta["file"]))
        except Exception as e:
            if (
                meta["doc_id"] in HELD_OUT
            ):  # 오류 글에 공고의 내용이 섞일 수 있어 종류와 자리만 남긴다
                at = e.__traceback__
                while at.tb_next:
                    at = at.tb_next
                raise SystemExit(
                    f"{meta['doc_id']}: {type(e).__name__} ({Path(at.tb_frame.f_code.co_filename).name}:{at.tb_lineno})"
                ) from None
            raise
        notices.append(n)
    settle(
        notices,
        failure_pages(read_csv(root / "data/processed/failures.csv")),
        read_csv(CONFIRMED) if CONFIRMED.exists() else [],
    )
    return notices


def source_rows(n):
    """표마다 어디에 썼는지. 떼어 둔 공고의 표도 번호와 쪽만 적으므로 내용은 나오지 않는다."""
    count = Counter(r["table_id"] for t in ("supply", "schedule", "criteria") for r in n[t])
    for b, table, use, why in n["uses"]:
        if isinstance(b, dict):
            yield {
                "doc_id": n["meta"]["doc_id"],
                "page_start": b["page_start"],
                "page_end": b["page_end"],
                "table_id": b["block_id"],
                "file": table,
                "use": use,
                "detail": why,
                "rows": count[b["block_id"]],
            }
        else:
            yield {
                "doc_id": n["meta"]["doc_id"],
                "table_id": b.stem,
                "file": table,
                "use": use,
                "detail": why,
                "rows": count[b.stem],
            }


def main():
    notices = run()
    OUT.mkdir(parents=True, exist_ok=True)
    for name, fields in (("supply", SUPPLY), ("schedule", SCHEDULE), ("criteria", CRITERIA)):
        rows = [r for n in notices for r in n[name]]
        write_csv(OUT / f"{name}.csv", fields, rows)
        held = [r for r in rows if r["doc_id"] in HELD_OUT]
        print(
            f"{name}.csv {len(rows)}행(떼어 둔 공고 {len(held)}) / 확인 필요 {sum(r['status'] == HOLD for r in rows)}(떼어 둔 공고 {sum(r['status'] == HOLD for r in held)})"
        )
    write_csv(OUT / "sources.csv", SOURCES, [r for n in notices for r in source_rows(n)])


if __name__ == "__main__":
    main()
