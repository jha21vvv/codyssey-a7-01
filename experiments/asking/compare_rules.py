"""되묻기를 고치기 전과 뒤의 코드로 정해 견준다. 저장해 둔 읽기를 쓰고 LLM을 부르지 않는다.

    git archive 고치기_전의_커밋 src data/metadata.jsonl data/processed/tables eval/final_notices.json | tar -x -C 저장소_밖의_폴더
    python experiments/asking/compare_rules.py 저장소_밖의_폴더          # compare_rules.txt. 둘째 되묻기 고침의 것은 뒤에 compare_rules_2.txt를 붙여 적었다

개발 110, 조건 40, 최종 50, 새 40문항 두 벌과 저장된 대화의 차례를 본다. **모두 이미 본 문항이라 성능이 아니다.** 나빠진 것이 없는지 보려고 잰다.
대화의 뒤 차례는 앞 상태가 달라져도 저장된 읽기를 그대로 쓰므로 어림이다.
"""
import json
import subprocess
import sys
from datetime import date
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
DAY = date(2027, 1, 1)
read = lambda path: [json.loads(line) for line in (REPO / path).read_text(encoding="utf-8").splitlines() if line.strip()]
QUESTIONS = ("eval/dev_questions.jsonl", "eval/table_questions.jsonl", "eval/dev_questions_2.jsonl", "eval/final_questions.jsonl", "eval/fresh_questions.jsonl", "eval/again_questions.jsonl")
SAVED = (("개발", "experiments/understanding/conditions.jsonl"), ("개발", "experiments/understanding/check.jsonl"), ("개발", "experiments/notices_50/conditions.jsonl"), ("개발", "experiments/asking/conditions_tune.jsonl"),
         ("최종", "experiments/final/answers_ours.jsonl"), ("새 40", "experiments/fresh/answers_now.jsonl"), ("새 40, Opus의 읽기", "experiments/fresh/answers_opus.jsonl"), ("두 번째 새 40", "experiments/again/answers_now.jsonl"))
TALKS = ("experiments/memory/turns_fixed.jsonl", "experiments/final/turns.jsonl")


def decided(folder):
    """이 폴더의 코드로 정한 것 → {묶음 번호: 정한 것}"""
    sys.path.insert(0, str(Path(folder) / "src"))
    from notice_rag import asking, conversation, understand
    from notice_rag.notices import Catalog
    import notice_rag.notices as notices
    assert Path(folder).resolve() in Path(asking.__file__).resolve().parents, asking.__file__          # 다른 폴더의 코드를 재지 않게 확인한다
    del notices
    catalog, texts = Catalog(as_of=DAY, hide=()), {q["id"]: q["question"] for name in (*QUESTIONS, "eval/condition_questions.jsonl") for q in read(name)}
    hidden, out = Catalog(as_of=DAY), {}          # 최종 평가 전의 것은 떼어 둔 공고의 표를 비우고 쟀다
    for name, path in SAVED:
        for r in read(path):
            heard = r.get("heard") or r
            if not heard.get("first"):
                continue
            question = r.get("question") or texts[r["id"]]
            clean, dropped = understand.tidy(question, heard["first"])
            if dropped:                                               # 첫 답에 버릴 것이 있으면 다시 시켜 받은 것을 쓴다
                clean = understand.keep_first(clean, {"intent": heard["intent"], "asked": heard["asked"], "search": understand.read_again(question, [dict(x) for x in heard["search"]]), "applicant": [dict(x) for x in heard["applicant"]]})
            cat = hidden if name == "개발" else catalog
            d = asking.decide(question, {**clean, "search": conversation.one_notice(cat, clean)}, cat)
            out[f"{name} {r['id']}"] = {"action": d.action, "ask": d.ask, "docs": sorted({x for some in d.doc_ids.values() for x in some}), "text": d.text, "notes": d.notes, "question": question}
    for path in TALKS:
        states = {}
        for r in read(path):
            heard, said = r.get("heard"), r.get("user") or r.get("said") or r.get("text") or ""
            if not heard or not said:
                continue
            conversation.understand = lambda *_, **__: {**heard, "seconds": 0}
            reply = conversation.take_turn(said, states.get(r["id"]), client=None, catalog=catalog, searcher=None, hide=(), write=False)
            states[r["id"]] = reply.state
            out[f"대화 {r['id']} {r['turn']}"] = {"action": reply.action, "ask": reply.ask, "docs": sorted(reply.doc_ids), "text": reply.text, "notes": reply.notes, "question": said}
    return out


def main(old, out="compare_rules.txt"):
    before, after = (json.loads(subprocess.run([sys.executable, __file__, "one", str(folder)], capture_output=True, check=True).stdout.decode("utf-8")) for folder in (old, REPO))
    gold = {q["id"]: q for name in QUESTIONS for q in read(name)}
    right = lambda row, q: (row["action"] == "ask") == (q["group"] == "C") and (q["group"] in "CD" or {e["doc_id"] for e in q["evidence"]} == set(row["docs"]))
    lines = ["모두 이미 본 문항이라 성능이 아니다.", "", "| 묶음 | 수 | 묻거나 답하는 것과 공고가 맞음, 앞 | 뒤 | 정한 것이 바뀜 | 묻는 말만 바뀜 |", "|---|---:|---:|---:|---:|---:|"]
    names = list(dict.fromkeys(k.rsplit(" ", 1)[0] if not k.startswith("대화") else "대화" for k in after))
    same = lambda k: all(before[k][f] == after[k][f] for f in ("action", "ask", "docs"))
    for name in names:
        keys = [k for k in after if k.startswith(name + " ") and (name == "대화" or k.rsplit(" ", 1)[0] == name)]
        known = [(k, gold[k.split()[-1]]) for k in keys if k.split()[-1] in gold]
        count = lambda rows: f"{sum(right(rows[k], q) for k, q in known)}/{len(known)}" if known else ""
        lines.append(f"| {name} | {len(keys)} | {count(before)} | {count(after)} | {sum(not same(k) for k in keys)} | {sum(same(k) and before[k]['text'] != after[k]['text'] for k in keys)} |")
    for k in after:
        if not same(k):
            q, short = gold.get(k.split()[-1]), lambda r: f"{r['action']} {r['ask'] or ''} 공고 {r['docs'] if len(r['docs']) < 8 else len(r['docs'])}"
            lines.append(f"\n- **{k}**{' ' + q['group'] if q else ''} {after[k]['question'][:110]}\n  - 앞: {short(before[k])}\n  - 뒤: {short(after[k])}" + (f"\n  - 정답에서 물을 것: {q['missing']}" if q and q.get("missing") else ""))
    (HERE / out).write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    print("\n".join(lines))


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    if sys.argv[1] == "one":
        print(json.dumps(decided(sys.argv[2]), ensure_ascii=False))
    else:
        main(Path(sys.argv[1]).resolve(), *sys.argv[2:])
