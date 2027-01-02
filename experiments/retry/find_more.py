"""LLM에 넘기는 근거가 얼마나 갖춰지는지 LLM 없이 센다.

    python experiments/retry/find_more.py dev [--detail]          # 개발 문항 130개. 방법을 고르는 데 쓴다
    python experiments/retry/find_more.py dev --ways              # 넘기는 수를 바꿔 가며 견준다
    python experiments/retry/find_more.py final [--detail]        # 최종 50문항. 다 고른 뒤 확인하는 데만 쓴다
    python experiments/retry/find_more.py fresh [--detail]        # 첫째 새 40문항 측정의 새 40문항. 이것을 보고 고쳤다
    python experiments/retry/find_more.py unseen [--detail]       # 근거 찾기만 재는 40문항. 코드를 굳힌 뒤 한 번 잰다

저장해 둔 조건으로 실제 take_turn을 돌리다가 근거를 모으는 자리에서 멈춘다. 답은 받지 않으므로 맞게 답하는지는 모른다. 기준은 rules.md의 9절이다.
"""
import argparse
import importlib.util
import json
import os
import re
import statistics
import sys
from datetime import date
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "eval")]
if {"final", "fresh", "unseen"} & set(sys.argv[1:2]):
    os.environ["NOTICE_RAG_OPEN_HELD_OUT"] = "1"          # 최종 문항은 떼어 둔 공고를 연다. 최종 평가는 끝났다
from notice_rag import conversation  # noqa: E402
from notice_rag.held import held_out  # noqa: E402
from notice_rag.notices import Catalog  # noqa: E402
from notice_rag.understand import keep_first, read_again, tidy  # noqa: E402
from notice_rag.values import items as values_in  # noqa: E402
from score_search import norm  # noqa: E402

AS_OF = date(2027, 1, 1)
# 견줄 것: (이름, 글만 넘길 때 처음 글, 표가 있을 때 처음 글, 바꾼 질의로 더할 글, 이어지는 글, 낱말로 찾은 앞의 글). 이어지는 글은 (글만, 표가 있을 때)다
WAYS = (("고치기 전의 글", 10, 5, 0, (0, 0), 0), ("처음 글만 늘림", 15, 10, 0, (0, 0), 0), ("바꾼 질의만", 10, 7, 4, (0, 0), 0), ("이어지는 글만", 10, 7, 0, (4, 3), 0),
        ("둘 다, 2개씩", 10, 7, 2, (2, 1), 0), ("낱말로 찾은 1위까지 (고른 것)", 10, 7, 2, (2, 1), 1), ("둘 다, 이어지는 글을 더", 10, 7, 2, (4, 1), 0), ("둘 다, 많이", 10, 7, 4, (4, 3), 0))
BIG = re.compile(r"(?<![\d.])\d{1,3}(?:,\d{3})+(?![\d.])|(?<![\d.,])\d{4,}(?![\d.,])")
read = lambda path: [json.loads(line) for line in open(ROOT / path, encoding="utf-8") if line.strip()]


def module(name, path):
    spec = importlib.util.spec_from_file_location(name, ROOT / path)
    found = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(found)
    return found


class Caught(Exception):
    """근거를 모으는 자리에 닿았다. args는 gather가 받은 것이다."""


def saved_conditions(which):
    """→ [(묶음, 문항, 조건)]"""
    if which == "unseen":                                            # 조건은 정답을 보지 않은 AI가 뽑기 규칙대로 읽었다
        heard = {r["id"]: r for r in read("experiments/retry/find_conditions.jsonl")}
        return [("처음 본 40", q, {**heard[q["id"]], **tidy(q["question"], heard[q["id"]])[0]}) for q in read("eval/find_questions.jsonl")]
    if which == "fresh":
        out, heard = [], {a["id"]: a["heard"] for a in read("experiments/fresh/answers_now.jsonl")}
        for q in read("eval/fresh_questions.jsonl"):
            h = heard[q["id"]]
            clean = tidy(q["question"], h["first"])[0]                # LLM이 읽은 것을 지금 코드로 다시 거른다
            if h.get("second"):
                clean = keep_first(clean, {"intent": h["intent"], "asked": h["asked"], "search": read_again(q["question"], [dict(r) for r in h["search"]]), "applicant": h["applicant"]})
            out.append(("새 40", q, {**h, **clean}))
        return out
    if which == "final":
        mend = module("after_fix", "experiments/final/after_fix.py").mend
        heard = {a["id"]: a for a in read("experiments/final/answers_ours.jsonl")}
        return [("최종", q, mend(heard[q["id"]]["question"], heard[q["id"]]["heard"])) for q in read("eval/final_questions.jsonl")]
    old = module("asking_measure", "experiments/asking/measure.py").load_conditions()
    calls, rows = {r["key"]: r for r in read("experiments/retry/calls.jsonl")}, {r["id"]: r for r in read("experiments/retry/turns_check.jsonl")}
    for q in read("eval/dev_questions_2.jsonl"):
        if q["split"] == "check":                                     # 다시 시킨 것이 있으면 마지막 것을 쓴다
            raw = [json.loads(calls[c["key"]]["text"]) for c in rows[q["id"]]["calls"] if c["kind"] == "뽑기"][-1]
            old[q["id"]] = tidy(q["question"], raw)[0]
    fix = lambda q: {**old[q["id"]], "search": read_again(q["question"], [dict(r) for r in old[q["id"]]["search"]])}
    return [(name, q, fix(q)) for name, path in (("있는 70", "eval/dev_questions.jsonl"), ("있는 70", "eval/table_questions.jsonl"), ("새 60", "eval/dev_questions_2.jsonl")) for q in read(path)]


def turns(which, catalog, searcher):
    """→ [(묶음, 문항, gather의 인자)]와 {뺀 까닭: [번호]}"""
    original, rows, out = (conversation.understand, conversation.gather), [], {}

    def stop(*args):
        raise Caught(args)
    conversation.gather = stop
    try:
        for name, q, heard in saved_conditions(which):
            conversation.understand = lambda *_, **__: {**heard, "seconds": 0}
            try:
                why = conversation.take_turn(q["question"], client=None, catalog=catalog, searcher=searcher, hide=held_out()).action
            except Caught as caught:
                why = "" if q["evidence"] else "정답 근거가 적혀 있지 않음"
                args = caught.args[0]
            if why:
                out.setdefault({"ask": "되물음", "answer": "코드가 표만으로 답함"}.get(why, why), []).append(q["id"])
            else:
                rows.append((name, q, args))
    finally:
        conversation.understand, conversation.gather = original
    return rows, out


def numbers(text):
    """천 이상의 숫자와 날짜. 천원 표의 값과 원으로 적은 값이 같게 보이도록 뒤의 000을 뗀다."""
    found = {("수", re.sub(r"(?:000)+$", "", n.replace(",", ""))) for n in BIG.findall(text)}
    for item in values_in(text):
        kind, value = item[0], item[1]
        found.add(("수", re.sub(r"(?:000)+$", "", str(int(value))))) if kind == "금액" and float(value) >= 1000 else found.add((kind, str(value))) if kind == "날짜" else None
    return found


def covered(evidence, given, neighbors, must="", strict=""):
    """정답 근거 하나가 넘긴 것에 있는지. 인용문이 넘긴 글에 그대로 있거나(이어진 두 청크를 모두 넘겼으면 이어서 본다), 인용문의 숫자와 날짜가 그 공고의 글과 표에 모두 있으면 된다.
    꼭 들어야 하는 값(must)이 인용문에 있으면 그것만 본다. 표의 줄에는 묻지 않은 계약금과 잔금도 적혀 있다.
    strict가 `숫자`면 must를 보지 않고 인용문의 숫자를 모두 찾고, `글`이면 인용문이 그대로 있는 것만 센다."""
    mine, quote = [e for e in given if e["doc_id"] == evidence["doc_id"]], norm(evidence["quote"])
    ids = {e["chunk_id"] for e in mine if e.get("chunk_id")}
    if "file" not in evidence and any(quote in text for pair, text in neighbors.get(evidence["doc_id"], ()) if set(pair) <= ids):
        return True
    if strict == "글":
        return False
    wanted = numbers(evidence["quote"])
    wanted = not strict and wanted & numbers(must) or wanted
    return bool(wanted) and wanted <= set().union(*(numbers(e["text"]) for e in mine), set())


def joined(chunks):
    """→ {공고: [((청크 번호, …), 글)]}. 청크 하나와 이어진 둘. 겹친 글은 한 번만 적는다."""
    docs, out = {}, {}
    for c in chunks:
        docs.setdefault(c["doc_id"], []).append(c)
    for d, some in docs.items():
        out[d] = [((c["chunk_id"],), norm(c["text_raw"])) for c in some]
        for a, b in zip(some, some[1:]):
            size = next((n for n in range(min(len(a["text_raw"]), len(b["text_raw"])), 0, -1) if a["text_raw"].endswith(b["text_raw"][:n])), 0)
            out[d].append(((a["chunk_id"], b["chunk_id"]), norm(a["text_raw"] + b["text_raw"][size:])))
    return out


def grade(rows, gather, neighbors):
    """→ [(묶음, 번호, [근거마다 넘어갔는지], 넘긴 글자 수, {더 엄하게 센 법: 모두 넘어갔는지})]"""
    out = []
    for name, q, args in rows:
        given = gather(*args)
        must = "\n".join(q["must_include"])
        out.append((name, q["id"], [covered(e, given, neighbors, must) for e in q["evidence"]], sum(len(e["text"]) for e in given),
                    {how: all(covered(e, given, neighbors, must, how) for e in q["evidence"]) for how in ("숫자", "글")}))
    return out


def summary(graded):
    whole = lambda some: f"{sum(all(r[2]) for r in some)}/{len(some)}"
    sets = list(dict.fromkeys(r[0] for r in graded))
    return [*(whole([r for r in graded if r[0] == s]) for s in sets), whole(graded), f"{sum(sum(r[2]) for r in graded)}/{sum(len(r[2]) for r in graded)}", f"{statistics.median(r[3] for r in graded):,.0f}", f"{max(r[3] for r in graded):,}"]


def compare(rows, neighbors):
    """넘기는 수를 바꿔 가며 센다. 표에서 찾는 것은 모두 지금 코드다."""
    print("\n| 글을 넘기는 법 | 근거가 모두 넘어간 문항 | 좋아짐 | 나빠짐 | 넘긴 글자(중앙값) | 최대 |\n|---|---:|---:|---:|---:|---:|")
    base = None
    for name, *numbers_of in WAYS:
        for key, value in zip(("FIRST", "WITH_TABLE", "REWORDED", "FOLLOWING", "BY_WORDS"), numbers_of):
            setattr(conversation, key, value)
        graded = grade(rows, conversation.gather, neighbors)
        whole, (*_, middle, most) = {r[1] for r in graded if all(r[2])}, summary(graded)
        base = whole if base is None else base
        print(f"| {name} | {len(whole)}/{len(graded)} | {len(whole - base)} | {len(base - whole)} | {middle} | {most} |")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("which", choices=("dev", "final", "fresh", "unseen"))
    parser.add_argument("--detail", action="store_true")
    parser.add_argument("--ways", action="store_true", help="넘기는 수를 바꿔 가며 견준다. 최종 문항에는 쓰지 않는다")
    args = parser.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    from notice_rag.search import Searcher
    catalog, searcher = Catalog(as_of=AS_OF, hide=held_out()), Searcher.load()
    rows, out = turns(args.which, catalog, searcher)
    neighbors = joined(searcher.bm25.chunks)
    graded = grade(rows, conversation.gather, neighbors)
    print("이미 본 문항이다. 답이 맞는지가 아니라 정답 근거가 LLM에 넘어가는지만 센다.\n")
    print(f"문항 {len(rows) + sum(map(len, out.values()))}개 가운데 {len(rows)}개를 잰다.")
    for why, ids in out.items():
        print(f"- 뺀 것 {len(ids)}개, {why}: {', '.join(ids)}")
    sets = list(dict.fromkeys(r[0] for r in graded))
    print(f"\n| {' | '.join(sets)} | 근거가 모두 넘어간 문항 | 넘어간 근거 | 넘긴 글자(중앙값) | 최대 |\n|{'---:|' * (len(sets) + 4)}\n| {' | '.join(summary(graded))} |")
    print(f"\n더 엄하게 세면: 인용문의 숫자와 날짜가 모두 있는 것 {sum(r[4]['숫자'] for r in graded)}/{len(graded)}, 인용문이 그대로 있는 것 {sum(r[4]['글'] for r in graded)}/{len(graded)}")
    if args.ways and args.which == "dev":
        compare(rows, neighbors)
    if args.detail:
        print("\n모두 넘어가지 않은 문항: " + ", ".join(f"{r[1]}({sum(r[2])}/{len(r[2])})" for r in graded if not all(r[2])))


if __name__ == "__main__":
    main()
