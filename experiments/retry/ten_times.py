"""값 검사(src/notice_rag/values.py)를 고치기 전과 뒤로 견준다. LLM을 부르지 않는다.

저장한 답을 그 답을 받은 때의 코드로 다시 돌려 (답, 넘긴 근거, 사용자의 말)을 모으고, 두 검사가 막는 값을 견준다. 답의 맞는 금액을 10배, 1/10 따위로 바꿔 얼마나 지나가는지도 센다.

    # 1. 옛 코드를 저장소 밖에 풀고 data/processed의 chunks와 vectors를 그 안에 복사한다
    git archive 8f0eb73 | tar -x -C 옛_폴더          # final, turns, simple. tune은 384c377, choice는 6efe720, seen과 check는 지금 코드
    python experiments/retry/ten_times.py collect 옛_폴더 final 나갈_폴더/final.json
    # 2. 고치기 전의 검사를 꺼내 견준다
    git show 1fc819e:src/notice_rag/values.py > 나갈_폴더/old_values.py
    python experiments/retry/ten_times.py compare 나갈_폴더/old_values.py 나갈_폴더/*.json
"""
import importlib.util
import json
import os
import re
import sys
from collections import Counter
from datetime import date
from pathlib import Path
from types import SimpleNamespace as Row

REPO = Path(__file__).resolve().parents[2]
read = lambda path: [json.loads(line) for line in open(path, encoding="utf-8") if line.strip()]


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class Saved:
    """저장한 답만 돌려주는 client. 없으면 멈춘다. blank이면 근거를 만들게 하려고 빈 답을 준다"""

    def __init__(self, rows, key_of, blank):
        self.messages, self.rows, self.key_of, self.blank, self.calls, self.waited = self, rows, key_of, blank, [], 0

    def create(self, model, messages, **settings):
        row = self.rows.get(self.key_of(model, settings, messages))
        if not row and not self.blank:
            raise LookupError("저장한 답이 없다")
        text = row["text"] if row else json.dumps({"check": "", "answer": "자리", "used": [1], "status": "answered", "need": []})
        return Row(stop_reason="end_turn", content=[Row(type="text", text=text)], model=model, usage=Row(input_tokens=1, output_tokens=1))


def collect(folder, what, out):
    os.environ["NOTICE_RAG_OPEN_HELD_OUT"] = "1"          # 최종 문항은 떼어 둔 공고를 연다
    os.chdir(folder)
    sys.path[:0] = [str(folder / "src"), str(folder / "experiments" / ("llm_choice" if what == "choice" else "final"))]
    from notice_rag import answering, conversation
    assert folder in Path(conversation.__file__).resolve().parents, "다른 폴더의 코드를 불러왔다"
    kept, now, real = [], [""], getattr(conversation, "drop_unsupported", None)
    keep = lambda answer, sources, said=(): kept.append({"id": now[0], "answer": answer, "sources": list(sources), "said": list(said)})
    conversation.drop_unsupported = lambda answer, sources, said=(): keep(answer, sources, said) or real(answer, sources, said)
    if what == "choice":
        import score
        given = score.full_prompts()
        for r in read(score.CALLS):
            if r.get("kind") == "답" and "result" in r and r["id"] in given:
                now[0] = f"{r['id']}/{r['model']}"
                keep(r["result"]["answer"], [given[r["id"]]["prompt"]])
    elif what in ("tune", "check"):
        measure = load("retry_measure", folder / "experiments/retry/measure.py")
        from notice_rag.search import Searcher
        searcher = Searcher.load()
        client, tools = measure.Client(None, measure.CAP, 1), {"catalog": measure.Catalog(as_of=date(2027, 1, 1)), "searcher": searcher}
        for q in read(measure.QUESTIONS):
            if q["split"] == what:
                now[0] = q["id"]
                measure.run_one(q, client, tools, {c["chunk_id"]: c for c in searcher.bm25.chunks})
    else:
        import run
        from notice_rag.notices import Catalog
        client = Saved({r["key"]: r for r in read("experiments/final/calls.jsonl")}, run.key_of, what == "seen")
        tools = {"catalog": Catalog(as_of=run.AS_OF, hide=()), "searcher": run.load_searcher(), "hide": ()}
        if what == "turns":
            for d in read("eval/final_dialogues.jsonl"):
                state = None
                for n, turn in enumerate(d["turns"], 1):
                    now[0] = f"{d['id']}/{n}"
                    state = conversation.take_turn(turn["user"], state, client=client, **tools).state
        elif what == "simple":
            searcher, titles, write = run.load_searcher(run.SIMPLE["strategy"]), answering.load_titles(), answering.write_answer

            def watched(one, prompt, *rest, **more):
                result = write(one, prompt, *rest, **more)
                keep(result["answer"], [prompt])
                return result
            answering.write_answer = watched
            for q in read("eval/final_questions.jsonl"):
                now[0] = f"{q['id']}/단순한 RAG"
                try:
                    run.take_simple(q, client, searcher, titles, ())
                except AttributeError:          # 시간을 세는 곳에서만 쓰는 칸이 client에 없다. 답은 이미 모았다
                    pass
        else:
            if what == "seen":                  # 이미 본 문항의 답을 다시 받은 것. 근거는 지금 코드로 만들고 저장한 글과 짝짓는다
                mend = load("after_fix", folder / "experiments/final/after_fix.py").mend
                heard = {a["question"]: mend(a["question"], a["heard"]) for a in read("experiments/final/answers_ours.jsonl")}
                conversation.understand = lambda _, text, memory=None: {**heard[text], "seconds": 0}
            for q in read("eval/final_questions.jsonl"):
                now[0] = q["id"]
                conversation.take_turn(q["question"], None, client=client, **tools)
            if what == "seen":
                texts = {r["id"]: r["text"] for r in read("experiments/final/seen_again.jsonl")}
                kept = [{**k, "id": f"{k['id']}/다시", "answer": texts[k["id"]]} for k in kept if k["id"] in texts]
    rows = list({json.dumps(k, ensure_ascii=False): k for k in kept}.values())
    out.write_text(json.dumps(rows, ensure_ascii=False), encoding="utf-8")
    print(f"{what}: 답 {len(rows)}개")


def written(won):
    """금액을 답에 쓸 만한 꼴로 적는다"""
    return f"{won // 10**4:,}만원" if won % 10**4 == 0 else f"{won / 10**4:,.1f}만원" if won % 1000 == 0 and won > 10**4 else f"{won:,}원"


def compare(before, paths):
    old, new = load("old_values", before), load("new_values", REPO / "src/notice_rag/values.py")
    tried, passed, sizes = Counter(), Counter(), Counter()
    for path in paths:
        for r in json.loads(path.read_text(encoding="utf-8")):
            sizes[path.stem] += 1
            a, b = (m.unexplained(r["answer"], r["sources"], r["said"]) for m in (old, new))
            if a != b:
                print(f"{path.stem} {r['id']}: 새로 막음 {[x for x in b if x not in a]}, 이제 막지 않음 {[x for x in a if x not in b]}")
            for m in old.AMOUNT.finditer(r["answer"]):
                won = old.amounts(m[0])[0][0]
                if old.unsupported(m[0], r["sources"]):          # 근거에 있는 값만 바꾼다
                    continue
                for name, times in (("10배", 10), ("1/10", 0.1), ("100배", 100), ("1/1000", 0.001)):
                    other = round(won * times)
                    if other < 1000 or abs(other - won * times) > 1e-6:
                        continue
                    text = written(other)
                    answer, tried[name] = r["answer"][:m.start()] + text + r["answer"][m.end():], tried[name] + 1
                    for side, module in (("앞", old), ("뒤", new)):
                        passed[name, side] += text not in module.unexplained(answer, r["sources"], r["said"])
    print(f"\n견준 답 {sum(sizes.values())}개 {dict(sizes)}\n\n| 답의 맞는 금액을 바꾼 것 | 수 | 고치기 전에 지나간 것 | 고친 뒤 |\n|---|---:|---:|---:|")
    for name, n in tried.items():
        print(f"| {name} | {n} | {passed[name, '앞']} ({passed[name, '앞'] / n:.0%}) | {passed[name, '뒤']} ({passed[name, '뒤'] / n:.0%}) |")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    what, first, *rest = sys.argv[1:]
    if what == "collect":
        collect(Path(first).resolve(), rest[0], Path(rest[1]).resolve())
    else:
        compare(Path(first), [Path(p) for p in rest])
