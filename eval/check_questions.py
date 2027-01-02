"""문항 파일을 검사한다: 형식, 인용문이 그 쪽에 있는지, 꼭 들어갈 값이 인용문에 있는지.

python eval/check_questions.py eval/dev_questions.jsonl [다른 문항 파일 ...]

표에서 뽑은 문항(table이 있음, HWP 비교)은 답이 되는 값이 모두 인용문에 있는지, 인용문과 줄·열 이름이 그 쪽에 있는지도 본다.
이어지는 대화(turns가 있음)는 차례마다 단일 문항처럼 보고, 기억해야 할 조건이 그때까지 말한 것에서만 나왔는지도 본다.
문항의 형식은 README.md와 question_rules.md에 있다.
"""

import json
import re
import sys
from collections import Counter
from pathlib import Path

import pymupdf

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "eval")]
from checked import checked_line  # noqa: E402

from notice_rag.understand import APPLICANT, ONE_OF, SEARCH, WHOSE  # noqa: E402
from notice_rag.values import dates, unsupported  # noqa: E402
from preprocessing.housing_list import list_path, read_list  # noqa: E402

sys.stdout.reconfigure(encoding="utf-8")
KEYS = [
    "id",
    "group",
    "topic",
    "question",
    "given",
    "missing",
    "answer",
    "must_include",
    "evidence",
    "absent_terms",
    "author",
    "checked_by",
    "checked_on",
]
MORE_KEYS = ["split", "candidates", "calc", "table"]  # 있을 때만 적는 것. 이 순서로 뒤에 붙는다
TABLE_KEYS = ["id", "kind", "group", "pages", "names", "spare"]
TOPICS = [
    "공급 위치",
    "유형과 대상",
    "신청 자격과 예외",
    "소득·자산 기준과 계산",
    "보증금과 임대료",
    "공급 호수",
    "일정",
    "제출 서류",
    "신청 방법",
    "공고 사이의 비교",
    "단지와 시설",
]
DIALOGUE_KEYS = ["id", "covers", "turns", "author", "checked_by", "checked_on"]
TURN_KEYS = [
    "user",
    "expect",
    "said",
    "state",
    "doc_ids",
    "missing",
    "answer",
    "must_include",
    "evidence",
    "absent_terms",
]
COVERS = [
    "앞에 말한 지역을 뒤에서 씀",
    "중간에 조건을 바꿈",
    "되물음에 답함",
    "다른 공고로 화제를 바꿈",
    "가족의 값을 말함",
]
GROUP_OF = {
    "answered": "A",
    "need_info": "C",
    "not_found": "D",
}  # 차례를 단일 문항처럼 볼 때의 묶음


def squeeze(text):
    """빈칸과 보이지 않는 문자를 뺀다. PDF마다 낱말 사이의 문자가 다르다."""
    return re.sub(r"[\s\x00-\x1f\xad\u200b-\u200d]", "", text)


def lost_values(must_include, quote):
    """꼭 들어갈 것 가운데 인용문에 없는 값. `5월 1일`은 원문의 `5.1(금)`, `별 3개(★★★)`는 별의 수로 견준다."""
    squeezed, lost = squeeze(quote), []
    for must in must_include:
        date, stars = re.search(r"(\d{1,2})월 (\d{1,2})일", must), re.search(r"★+", must)
        numbers = re.findall(r"\d[\d,.]*(?=\s*(?:천?원|%|호|대|년|~|lux))", must)
        if date:
            found = re.search(rf"(?<![\d.]){date[1]}\.{date[2]}\(", squeezed)
        elif stars:
            found = stars[0] in re.findall(r"★+", quote)
        elif numbers:
            found = all(re.search(rf"(?<![\d,]){re.escape(n)}(?![\d,])", quote) for n in numbers)
        else:
            found = squeeze(re.sub(r"^MyMy서비스 이용 ", "", must)) in squeezed
        if not found:
            lost.append(must)
    return lost


def check_table(item, text_of, note):
    table, [evidence] = item["table"], item["evidence"]
    if list(table) != TABLE_KEYS or item["group"] != "A":
        note("table의 항목이나 묶음이 다름")
    if evidence["page"] not in table["pages"] or (
        table["kind"] == "crossing" and evidence["page"] == table["pages"][0]
    ):
        note("값이 찍힌 쪽이 표의 쪽이 아니거나, 쪽을 넘는 표인데 첫 쪽임")
    for must in lost_values(item["must_include"], evidence["quote"]):
        note(f"답이 인용문에 없음: {must}")
    for part in [evidence, *table["names"]]:
        times = text_of(evidence["doc_id"], part["page"]).count(squeeze(part["quote"]))
        if times != 1:
            note(
                f"{part['page']}쪽에 {times}번 나옴(한 번이어야 자리가 정해짐): {part['quote'][:40]}"
            )


def quote_text(evidence):
    """값을 견줄 때 쓰는 인용문. 주택목록의 금액은 `600000`처럼 쉼표와 단위가 없어 `600,000원`으로 바꾼다."""
    if "file" not in evidence:
        return evidence["quote"]
    return re.sub(r"(?<![\d.,])\d{4,}(?![\d.,])", lambda m: f"{int(m[0]):,}원", evidence["quote"])


def counts_and_times(text):
    """금액·날짜·비율 말고 답이 되는 값: `29호`, `7년`, `17시`. → [(견줄 값, 적힌 글)]. 날짜의 연·월·일은 뺀다."""
    for _, raw in dates(text):
        text = text.replace(raw, " ")
    text = re.sub(r"(?:19|20)\d{2}\s*년(?!\s*(?:동안|이내|이상))|\d+\s*년\s*\d+\s*차", " ", text)
    out = [
        ((int(h), int(m or 0)), raw)
        for raw, h, m in re.findall(r"((?<!\d)(\d{1,2})\s*시(?:\s*(\d{1,2})\s*분)?)", text)
    ]
    return out + [
        (n.replace(",", ""), raw)
        for raw, n in re.findall(
            r"((?<![\d,.])(\d[\d,]*)\s*(?:호(?!선)|세대|가구(?!원)|실|명|대|점|회|통|부|개월|개|년|일|층))",
            text,
        )
    ]


def lost_facts(must_include, sources):
    """꼭 들어갈 것의 값 가운데 sources(인용문이나 읽은 답)에 없는 것 → [적힌 글]. 표기가 달라도 같은 값이면 있는 것으로 본다."""
    text = "\n".join(sources)
    times = {
        (int(h), int(m)) for h, m in re.findall(r"(?<!\d)(\d{1,2})\s*:\s*(\d{2})(?!\d)", text)
    } | {v for v, _ in counts_and_times(text) if isinstance(v, tuple)}
    numbers = {n.replace(",", "") for n in re.findall(r"(?<![\d,])\d[\d,]*(?![\d])", text)}
    return [
        raw
        for must in must_include
        for raw in unsupported(must, sources)
        + [
            raw
            for v, raw in counts_and_times(must)
            if v not in (times if isinstance(v, tuple) else numbers)
        ]
    ]


class Sources:
    """근거가 있는 곳의 글. 한 번 연 쪽은 다시 읽지 않는다."""

    def __init__(self):
        self.files = {
            m["doc_id"]: m["file"]
            for m in map(
                json.loads, (ROOT / "data/metadata.jsonl").read_text(encoding="utf-8").splitlines()
            )
        }
        self.seen = {}

    def __call__(self, doc_id, page):
        key = doc_id, page
        if key not in self.seen:
            found = ROOT / "data" / self.files[doc_id]
            with pymupdf.open(found) as doc:
                self.seen[key] = squeeze(doc[page - 1].get_text()) if 1 <= page <= len(doc) else ""
        return self.seen[key]

    def row(self, file, number):
        """주택목록에서 순번이 number인 줄의 칸을 이은 글"""
        if file not in self.seen:
            path = list_path(Path(file).name)
            self.seen[file] = (
                {
                    no: " ".join(" ".join(text.split()) for _, text in sorted(cells.items()))
                    for no, cells, _ in read_list(path)[2]
                }
                if path
                else {}
            )
        return self.seen[file].get(number, "")


def check_item(item, sources, note):
    """묶음과 칸이 맞는지, 인용문이 제자리에 있는지, 값이 인용문에 있는지. 단일 문항과 대화의 차례가 함께 쓴다."""
    if item["group"] not in "ABCD" or bool(item["missing"]) != (item["group"] == "C"):
        note("묶음과 빠진 조건이 맞지 않음")
    if bool(item["absent_terms"]) != (item["group"] == "D"):
        note("공고에 없는지 찾아볼 낱말(absent_terms)은 D에만 적음")
    if not item["must_include"]:
        note("꼭 들어갈 것이 없음")
    for e in item["evidence"]:
        if "file" in e:
            if list(e) != ["doc_id", "file", "row", "quote"] or not e["file"].startswith(
                e["doc_id"] + "_"
            ):
                note("주택목록 근거의 항목이 다르거나 다른 공고의 파일임")
            elif not e["quote"].strip() or squeeze(e["quote"]) not in squeeze(
                sources.row(e["file"], e["row"])
            ):
                note(f"인용문이 {e['file']} 순번 {e['row']}에 없음: {e['quote'][:40]}")
        elif not e["quote"].strip() or squeeze(e["quote"]) not in sources(e["doc_id"], e["page"]):
            note(f"인용문이 {e['doc_id']}번 {e['page']}쪽에 없음: {e['quote'][:40]}")
    quotes = [quote_text(e) for e in item["evidence"]]
    if item["group"] in "AB" and "table" not in item:
        for value in re.findall(r"\d{1,3}(?:,\d{3})+", " ".join(item["must_include"])):
            if value not in squeeze(" ".join(quotes)) and "calc" not in item:
                note(f"값이 인용문에 없음: {value}")
    if "calc" in item:  # 셈에 쓴 값은 원문에 있어야 한다. 등호 뒤의 결과는 없어도 된다
        known = " ".join(quotes + [item["question"]])
        for value in re.findall(
            r"(?<![\d,.])\d[\d,.]*\d|(?<![\d,.])\d", re.sub(r"=\s*[\d,.]+", "=", item["calc"])
        ):
            if not re.search(rf"(?<![\d,.]){re.escape(value)}(?![\d,])", known):
                note(f"셈에 쓴 값이 인용문과 질문에 없음: {value}")


def check_conditions(rows, where, note):
    """조건의 정답을 적는 법(experiments/understanding/rules.md의 2절)에 맞는지"""
    for part, fields, owners in (("search", SEARCH, None), ("applicant", APPLICANT, WHOSE)):
        for row in rows[part]:
            if (
                len(row) != 3
                or row[1] not in fields
                or (row[0] not in owners if owners else not isinstance(row[0], int))
            ):
                note(f"{where}의 조건이 규칙과 다름: {row}")
            elif row[1] in ONE_OF and row[2] not in ONE_OF[row[1]]:
                note(f"{where}의 값이 정한 말이 아님: {row}")


def check_dialogue(item, sources, note):
    if list(item) != DIALOGUE_KEYS or not 3 <= len(item["turns"]) <= 5:
        note("항목 이름이나 순서가 다르거나 차례가 3~5번이 아님")
    if not item["covers"] or not set(item["covers"]) <= set(COVERS):
        note("covers가 정한 다섯 가지가 아님")
    heard = {"search": [], "applicant": []}
    for number, turn in enumerate(item["turns"], 1):

        def at(text):
            return note(f"{number}번째 말: {text}")

        if [k for k in turn if k != "calc"] != TURN_KEYS or turn["expect"] not in GROUP_OF:
            at("항목 이름이나 순서가 다르거나 expect가 정한 말이 아님")
            continue
        asked = turn["user"] + " " + " ".join(t["user"] for t in item["turns"][:number])
        check_item({**turn, "group": GROUP_OF[turn["expect"]], "question": asked}, sources, at)
        if turn["expect"] == "answered" and "calc" not in turn:
            for value in lost_facts(
                turn["must_include"], [quote_text(e) for e in turn["evidence"]]
            ):
                at(f"값이 인용문에 없음: {value}")
        for name in ("said", "state"):
            check_conditions(turn[name], name, at)
        for part, rows in heard.items():
            rows += turn["said"][part]
            for row in turn["state"][part]:
                if row not in rows:
                    at(f"말한 적이 없는 조건을 기억함: {row}")
            for row in turn["said"][part]:
                if row not in turn["state"][part]:
                    at(f"이번에 말한 조건을 기억하지 않음: {row}")
            single = [
                (row[0], row[1])
                for row in turn["state"][part]
                if row[1]
                not in ("complex", "region", "child_age", "category", "group", "housing_type")
            ]
            if len(single) != len(set(single)):
                at("한 필드에 값이 둘 남아 있음. 새 값이 앞의 값을 바꾸지 않았음")


def main(paths):
    sources, problems = Sources(), []
    for path in map(Path, paths):
        items, before = (
            [
                json.loads(line)
                for line in path.read_text(encoding="utf-8").splitlines()
                if line.strip()
            ],
            len(problems),
        )
        for item in items:

            def note(text):
                return problems.append(f"{item['id']} {text}")

            if "turns" in item:
                check_dialogue(item, sources, note)
                continue
            more = [k for k in MORE_KEYS if k in item]
            if list(item) != KEYS + more or item["topic"] not in TOPICS:
                note("항목 이름이나 순서가 다르거나 정한 항목(topic)이 아님")
            if item.get("split", "tune") not in ("tune", "check"):
                note("split은 tune이나 check")
            if "candidates" in item and (
                item["group"] != "C"
                or len(set(item["candidates"])) < 2
                or not set(item["candidates"]) <= set(sources.files)
            ):
                note("후보 공고(candidates)는 C에만, 둘 이상의 공고 번호로 적음")
            check_item(item, sources, note)
            if "table" in item:
                check_table(item, sources, note)
            elif item["group"] in "AB" and "calc" not in item:
                for value in lost_facts(
                    item["must_include"], [quote_text(e) for e in item["evidence"]]
                ):
                    note(f"값이 인용문에 없음: {value}")
        if len({i["id"] for i in items}) != len(items):
            problems.append(f"{path.name} 번호가 겹침")
        shape = (
            f"대화 {len(items)}개, 말 {sum(len(i['turns']) for i in items)}번"
            if items and "turns" in items[0]
            else f"문항 {len(items)}개 {dict(sorted(Counter(i['group'] for i in items).items()))}"
        )
        print(f"{path.name}: {shape}. {checked_line(items)}. 문제 {len(problems) - before}개")
    print("\n".join(problems) or "문제 없음")
    return bool(problems)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
