"""최종 평가 뒤에 고친 코드(D-034)를 저장한 조건에 입혀 본다. LLM을 부르지 않는다.

    python experiments/final/after_fix.py

**이미 본 문항이고 이 문항들을 보며 고쳤으므로 성능이 아니다.** 답의 글은 다시 받지 않는다. 묻거나 답하는 것과 고른 공고, 대화에서 앞의 조건을 쓴 것만 센다.
대화는 뒤 차례의 조건을 옛 상태에서 뽑은 것이라 어림이다.
"""
import json
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "experiments/memory")]
import measure  # noqa: E402
from notice_rag import conversation, understand as reader  # noqa: E402
from notice_rag.asking import decide  # noqa: E402
from notice_rag.notices import Catalog  # noqa: E402

read = lambda path: [json.loads(line) for line in open(ROOT / path, encoding="utf-8")]


def mend(question, heard):
    """고치기 전의 코드로 정리해 둔 조건 → 고친 코드로 정리한 조건"""
    again = {**heard, "search": [dict(r) for r in heard["search"]], "applicant": [dict(r) for r in heard["applicant"]]}
    fill = lambda rows: reader.read_again(question, rows, heard.get("question"))
    again["search"] = fill(again["search"])
    if heard.get("retried") and heard.get("first"):          # 다시 시킨 답이 처음에 바르게 뽑은 것을 빠뜨렸으면 되살린다
        again = reader.keep_first(reader.tidy(question, heard["first"])[0], again)
        again["search"] = fill(again["search"])
    return again


def questions(catalog):
    gold, rows = {q["id"]: q for q in read("eval/final_questions.jsonl")}, []
    for a in sorted(read("experiments/final/answers_ours.jsonl"), key=lambda a: a["id"]):
        q = gold[a["id"]]
        want = ("ask" if q["group"] == "C" else "answer", {e["doc_id"] for e in q["evidence"]} | set(q.get("candidates") or []))
        now = decide(a["question"], mend(a["question"], a["heard"]), catalog)
        rows.append((a["id"], (a["action"], set(a["doc_ids"])) == want, (now.action, {d for some in now.doc_ids.values() for d in some}) == want))
    return rows


def carried(catalog, dialogues, saved, fix):
    """앞의 조건을 쓴 것 → (맞음, 모두)"""
    heard, right, whole = {(r["id"], r["turn"]): r["heard"] for r in read(saved) if r.get("heard")}, 0, 0
    for d in read(dialogues):
        state = None
        for n, turn in enumerate(d["turns"], 1):
            if (d["id"], n) not in heard:
                break
            one = heard[d["id"], n]
            conversation.understand = lambda *_, **__: {**(mend(turn["user"], one) if fix else one), "seconds": 0}
            state = conversation.take_turn(turn["user"], state, client=None, catalog=catalog, searcher=None, hide=(), write=False).state
            got = measure.grade_state(turn, measure.parts_of(d)[n - 1], state)["carried"]
            right, whole = right + got[0], whole + got[1]
    return f"{right}/{whole}"


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    catalog = Catalog(as_of=date(2027, 1, 1), hide=())
    rows = questions(catalog)
    print("이미 본 문항이다. 성능이 아니다.\n")
    print(f"최종 {len(rows)}문항에서 묻거나 답하는 것과 공고가 모두 맞음: 고치기 전 {sum(r[1] for r in rows)} → 고친 뒤 {sum(r[2] for r in rows)}")
    print(f"나빠진 것 {[r[0] for r in rows if r[1] and not r[2]]}, 아직 어긋나는 것 {[r[0] for r in rows if not r[2]]}")
    for name, dialogues, saved in (("최종 대화 5개", "eval/final_dialogues.jsonl", "experiments/final/turns.jsonl"), ("개발 대화 10개", "eval/dev_dialogues.jsonl", "experiments/memory/turns_fixed.jsonl"),
                                   ("새 대화 5개", "eval/new_dialogues.jsonl", "experiments/memory/turns_new_first.jsonl")):
        print(f"{name}에서 앞의 조건을 씀: 고치기 전 {carried(catalog, dialogues, saved, False)} → 고친 뒤 {carried(catalog, dialogues, saved, True)}")


if __name__ == "__main__":
    main()
