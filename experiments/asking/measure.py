"""되묻기를 재고 문항마다 남긴다. LLM을 부르지 않고, 뽑아 둔 조건을 쓴다.

    python experiments/asking/measure.py                         # 있는 70문항, 조건 40문항, tune 40문항(있으면)
    python experiments/asking/measure.py --show dev-12 cond-01   # 되묻는 말을 본다
    python experiments/asking/measure.py --out 다른_파일.jsonl

세는 법은 rules.md에 있다. check 문항은 읽지 않는다.
"""
import argparse
import json
import re
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
from notice_rag.asking import OPEN, decide  # noqa: E402
from notice_rag.notices import Catalog  # noqa: E402
from notice_rag.understand import tidy  # noqa: E402

HERE, EVAL = Path(__file__).parent, ROOT / "eval"
AS_OF = date(2027, 1, 1)
SAVED = [ROOT / "experiments/understanding/conditions.jsonl", ROOT / "experiments/understanding/check.jsonl", ROOT / "experiments/notices_50/conditions.jsonl",
         HERE / "conditions_tune.jsonl"]
TUNE = EVAL / "dev_questions_2.jsonl"
MIXED = ("dev-02", "dev-03", "dev-04", "dev-05", "dev-06", "dev-08", "dev-11", "dev-12", "dev-18")          # 50개 색인에서 섞이던 문항
# 문항의 missing → 되묻는 항목. 그 가운데 하나를 물으면 된다 (rules.md의 5절)
WORDS = {"공고 또는 단지": ("공고",), "나이 또는 신청유형": ("나이",), "혼인 여부": ("혼인 여부", "혼인신고일"), "나이(30세 미만인지)": ("나이",), "Ⅰ인지 Ⅱ(전세형)인지": ("공고",)}
word = lambda m: WORDS.get(m) or (("공고",) if re.match(r"공고(?:한 해)?\(|(?:.*의 )?어느 공고인지", m) else (m,))
# 문항에 적힌, 이미 말한 것 → 되묻는 항목. 코드가 읽은 조건이 아니라 정답으로 `또 물음`을 센다
GIVEN = {"나이": "나이", "계층": "계층", "신청유형": "계층", "무주택 여부": "무주택 여부", "주택 소유": "무주택 여부", "거주지": "거주지", "거주": "거주지", "혼인 여부": "혼인 여부", "혼인": "혼인 여부", "혼인 기간": "혼인신고일", "혼인신고일": "혼인신고일",
         "자녀": "자녀", "출생자녀": "자녀", "출산자녀": "자녀", "소득": "소득", "월평균소득": "소득", "본인 월소득": "소득", "청약통장": "청약통장"}
FIELDS = {"age": "나이", "group": "계층", "housing": "무주택 여부", "residence": "거주지", "marital": "혼인 여부", "married_for": "혼인신고일", "children": "자녀", "child_age": "자녀",
          "income": "소득", "savings": "청약통장"}
APPLIES = {"cond-08": "부모", "cond-12": "자녀"}          # 가족이 신청하는 조건 문항. 그 가족이 말한 것을 말한 것으로 센다
read = lambda path: [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def tune_items():
    """개발 문항 가운데 tune만. check는 글도 정답도 넘기지 않는다."""
    rows = read(TUNE) if TUNE.exists() else []
    if any("split" not in q and "set" not in q for q in rows):
        raise SystemExit(f"{TUNE.name}에 tune과 check를 가르는 칸이 없다")
    return [q for q in rows if q.get("split", q.get("set")) == "tune"]


def load_conditions():
    """→ {문항: 조건}. 저장해 둔 LLM의 첫 답을 지금의 코드로 다시 거른다. 첫 답에 버릴 것이 있으면 다시 시켜 받은 것을 쓴다."""
    texts = {q["id"]: q["question"] for name in ("dev_questions.jsonl", "table_questions.jsonl", "condition_questions.jsonl") for q in read(EVAL / name)}
    found = {}
    for path in SAVED:
        for r in read(path) if path.exists() else []:
            clean, dropped = tidy(r.get("question") or texts[r["id"]], r["first"])
            found[r["id"]] = clean if not dropped else {k: r[k] for k in ("intent", "asked", "search", "applicant")}
    return found


def load_items():
    """→ [{id, set, group, question, missing, docs}]. missing은 [(되묻는 항목, …)]"""
    items = []
    for name, rows in (("있는 70", read(EVAL / "dev_questions.jsonl")), ("있는 70", read(EVAL / "table_questions.jsonl")), ("tune", tune_items())):
        for q in rows:
            items.append({"id": q["id"], "set": name, "group": q["group"], "question": q["question"],
                          "missing": [word(m) for m in q.get("missing") or []], "docs": sorted(q.get("candidates") or {e["doc_id"] for e in q["evidence"]}) or None,
                          "said": sorted({GIVEN[k] for k in q["given"] if k in GIVEN})})
    gold = {q["id"]: q for q in read(EVAL / "condition_questions.jsonl")}
    for r in read(EVAL / "asking_labels.jsonl"):
        items.append({"id": r["id"], "set": "조건 40", "group": "물음" if r["ask"] else "안 물음", "question": gold[r["id"]]["question"],
                      "missing": [word(m) for m in r["missing"]], "one_is_missing": [] in r["docs"], "docs": None if r["docs"] == [["많음"]] else sorted({d for ids in r["docs"] for d in ids}),
                      "said": sorted({FIELDS[f] for whose, f, _ in gold[r["id"]]["applicant"] if whose in ((APPLIES[r["id"]],) if r["id"] in APPLIES else ("본인", "가구")) and f in FIELDS})})
    return items


def grade(item, decision):
    """→ (이름, 더 물은 것, 또 물은 것)"""
    asked = set(decision.ask)
    wanted = {name for some in item["missing"] for name in some}
    repeat = sorted(asked & set(item["said"]) - wanted)
    more = sorted(asked - wanted)
    if not item["missing"]:
        return ("쓸데없이 되물음" if decision.action == "ask" else "바르게 답으로 감"), more, repeat
    if decision.action != "ask":
        return "안 물음", more, repeat
    whole = all(asked & set(some) for some in item["missing"])
    return ("바르게 되물음" if whole and not repeat else "또 물음" if whole else "모자라게 물음"), more, repeat


def run(item, conditions, catalog):
    decision = decide(item["question"], conditions, catalog)
    name, more, repeat = grade(item, decision)
    ids = sorted({d for some in decision.doc_ids.values() for d in some})
    told_none = decision.action == "no_notice" and not item.get("one_is_missing")          # 견줄 공고 하나가 없을 때는 나머지 하나가 맞는지 본다
    wrong = decision.action != "ask" and item["docs"] is not None and ([] if told_none or decision.action == "chat" else ids) != item["docs"]
    split = name == "안 물음" and ("공고",) in item["missing"] and len(item["docs"] or []) > 1 and set(item["docs"]) <= set(ids)          # 묻지 않고 후보마다 나눠 답함
    open_ids = [d for d in ids if catalog.progress(d) in OPEN]
    return {"id": item["id"], "set": item["set"], "group": item["group"], "result": name, "action": decision.action, "ask": decision.ask, "missing": [" / ".join(m) for m in item["missing"]],
            "more": more, "repeat": repeat, "said": item["said"], "docs": ids if len(ids) <= 10 else [f"{len(ids)}개"], "gold_docs": item["docs"], "wrong_notice": wrong, "split": split, "ambiguous": len(ids) > 1 and len(open_ids) != 1, "text": decision.text, "notes": decision.notes}


def report(rows):
    groups = list(dict.fromkeys((r["set"], r["group"]) for r in rows))
    print("| 문항 | 묶음 | 수 | 바르게 되물음 | 모자라게 | 또 물음 | 안 물음 | 쓸데없이 되물음 | 그중 공고가 둘 이상 | 잘못 정함 |\n|---|---|---:|---:|---:|---:|---:|---:|---:|---:|")
    for s, g in groups:
        some = [r for r in rows if (r["set"], r["group"]) == (s, g)]
        n = lambda name: sum(r["result"] == name for r in some)
        print(f"| {s} | {g} | {len(some)} | {n('바르게 되물음')} | {n('모자라게 물음')} | {n('또 물음')} | {n('안 물음')} | {n('쓸데없이 되물음')}"
              f" | {sum(r['result'] == '쓸데없이 되물음' and '공고' in r['ask'] and r['ambiguous'] for r in some)} | {sum(r['wrong_notice'] for r in some)} |")
    print(f"\n안 물음 {sum(r['result'] == '안 물음' for r in rows)}개 가운데 후보마다 나눠 답함: {', '.join(r['id'] for r in rows if r['split']) or '없음'}")
    for title, pick in (("바르게 가지 않은 문항", lambda r: r["result"] not in ("바르게 되물음", "바르게 답으로 감")), ("잘못 정한 문항", lambda r: r["wrong_notice"]),
                        ("더 물은 문항", lambda r: r["more"] and r["result"] == "바르게 되물음")):
        print(f"\n### {title}")
        for r in rows:
            if pick(r):
                print(f"- {r['id']} ({r['set']} {r['group']}) {r['result']}: 물은 것 {r['ask']} / 빠진 것 {r['missing']} / 더 물은 것 {r['more']} / 공고 {r['docs']} 정답 {r['gold_docs']}")
    print("\n### 섞이던 9문항")
    for r in rows:
        if r["id"] in MIXED:
            print(f"- {r['id']} ({r['group']}): {r['action']} {r['ask'] or ''} 공고 {r['docs']} 정답 {r['gold_docs']}")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", type=Path, default=HERE / "results.jsonl")
    parser.add_argument("--show", nargs="+", default=[], metavar="문항")
    args = parser.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    conditions, catalog = load_conditions(), Catalog(as_of=AS_OF)
    items = load_items()
    if lost := [i["id"] for i in items if i["id"] not in conditions]:
        print(f"조건을 뽑지 않은 문항 {len(lost)}개는 뺀다: {', '.join(lost)}\n")
    rows = [run(i, conditions[i["id"]], catalog) for i in items if i["id"] in conditions]
    if args.show:
        texts = {i["id"]: i["question"] for i in items}
        for r in rows:
            if r["id"] in args.show or args.show == ["모두"] and (r["text"] or r["notes"]):
                print(f"### {r['id']} {texts[r['id']]}\n[{r['action']}]\n{r['text'] or chr(10).join(r['notes'])}\n")
        return
    args.out.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8", newline="\n")
    report(rows)


if __name__ == "__main__":
    main()
