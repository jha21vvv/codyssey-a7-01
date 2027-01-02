"""앞서 만든 정답 175개(표 목록 작업, 공고 08·13·25·27·45)를 정규화한 CSV와 맞춰 본다.

    PYTHONPATH=src python experiments/normalization/check_answers.py

정답은 AI가 쪽 그림을 보고 적은 것이고 사람은 아직 확인하지 않았다. CSV에 옮기지 않는 것(배점, 난방 방식, 유의사항, 합계 줄 등)의 정답은 세지 않고 몇 개인지만 적는다.
같은 값이 두 표에 있으면 CSV에는 한 표의 행만 있다. 그 쪽에 행이 없고 같은 공고의 다른 쪽에 있으면 `다른 쪽`으로 센다.
"""
import re
import sys
import unicodedata
from collections import Counter
from pathlib import Path

from preprocessing.normalize import OUT, read_csv

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "pdf_tables/code"))
import checks  # noqa: E402
import checks_joined  # noqa: E402

same = lambda text: re.sub(r"[\s·]|이하$", "", unicodedata.normalize("NFKC", text or ""))
# 정답의 열 이름 → (CSV, 값을 적은 열)
MONEY = {"잔금": "balance_raw", "계약금": "down_payment_raw", "월임대료": "rent_raw", "임대보증금": "deposit_raw", "계": "deposit_raw"}
# 합계 줄(호수의 합 검사에만 쓴다)과 금액이 없는 글
NOT_ROWS = {("08-11", "45"), ("25-03", "228"), ("08-19", "~본인및부모의소득만해당")}


def place(heads, value):
    """정답 하나가 어느 CSV의 어느 열에 있어야 하는가. 옮기지 않는 열이면 None."""
    name, group = heads[0] if heads else "", heads[1] if len(heads) > 1 else ""
    if name in MONEY and (group or name != "계"):
        return "supply", MONEY[name], "최대전환" if "전환" in group else ""
    if name == "주택형":
        return "supply", "housing_type", ""
    if name in ("공급호수", "모집호수", "예비자수", "우선"):
        return "supply", "units_raw", ""
    if name == "입주시작":
        return "supply", "note", ""
    if re.fullmatch(r"\d인가구", name) or name in ("월평균소득금액", "기준", "소득기준", "총자산가액", "자동차가액", "자산기준") or group == "출산자녀수":
        return "criteria", "raw", ""
    if name == "일정":
        return "schedule", "raw", ""
    return None


def found(answer, tables):
    page, value, heads, words = answer
    where = place(heads, value)
    if not where or (page, value) in NOT_ROWS:
        return "옮기지 않는 것"
    table, column, option = where
    partly, value = value.startswith("~"), same(value.lstrip("~"))
    near = [h for h in heads if re.fullmatch(r"\d인가구", h)]
    if table == "criteria":          # 정답은 가구원과 자녀를 모두 `인`으로 적었고 CSV는 자녀를 `명`으로 적는다
        text_of = lambda r: f"{r['children'].replace('명', '인')} {r['household_size']}가구 {r['ratio_pct']}% {r['kind']}가액"
    else:
        text_of = lambda r: ""
    other = "못 찾음"
    for r in tables[table]:
        if r["doc_id"] != page[:2]:
            continue
        cell = same(re.sub(r"\((?:원|천원|만원)\)$", "", r[column]))
        whole = column in MONEY.values() or column == "housing_type"
        hit = value in cell if partly else cell == value if whole else re.search(rf"(?<![\d,.]){re.escape(value)}(?![\d,]|\.\d)", cell)
        text = same(" ".join(str(v) for k, v in r.items() if k not in ("check_reason", "table_id")) + text_of(r))
        if hit and (not option or r["rent_option"].startswith(option)) and all(same(w) in text for w in words + near):
            if r["page"] == str(int(page[3:])):
                return "찾음"
            other = "다른 쪽"
    return other


if __name__ == "__main__":
    tables = {name: read_csv(OUT / f"{name}.csv") for name in ("supply", "schedule", "criteria")}
    answers = checks.load() + checks.parse(checks_joined.RAW)
    results = [(a, found(a, tables)) for a in answers]
    print("정답", len(answers), dict(Counter(r for _, r in results)))
    for a, r in results:
        if r in ("못 찾음", "다른 쪽"):
            print(r, a)
