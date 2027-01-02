"""처음에 넘기는 10개를 다르게 고르면 근거가 더 갖춰지는지 LLM 없이 잰다.

    python experiments/retry/first_mix.py          # first_mix.txt

넘기는 글의 수는 10개로 두고 고르는 법만 바꾼다. 문항은 search_only.py의 88개와, 저장해 둔 대화(experiments/memory)에서 앞말을 이어 물은 차례다.
끝에는 에이전트의 대화(experiments/agent)에서 근거를 못 넘긴 차례가 지금의 코드로는 어떤지 본다. 모두 보며 고친 문항이라 성능이 아니다.
"""
import importlib.util
import json
import sys

import search_only as base
from notice_rag.asking import decide
from notice_rag.conversation import FIRST, gather
from notice_rag.held import held_out
from notice_rag.notices import Catalog
from notice_rag.retry import HEADINGS, plain_query
from notice_rag.search import DEPTH, Searcher, fuse
from score_search import holds

ELIGIBILITY = "신청 자격과 예외"
AGENT = (("ag-03", 3, {41}), ("ag-04", 3, {14}), ("ag-04", 4, {17, 18}))          # 차례와 근거가 있는 쪽

spec = importlib.util.spec_from_file_location("memory_measure", base.ROOT / "experiments/memory/measure.py")
memory = importlib.util.module_from_spec(spec)
spec.loader.exec_module(memory)


def load_items(catalog, chunks):
    """→ [(묶음, 문항, 질의, 물은 항목, 공고, 근거)]"""
    asking, conditions, out = base.asking, base.asking.load_conditions(), []
    known = lambda gold: [e for e in gold if "file" not in e and any(holds(c, e) for c in chunks)]
    for name, rows in (("있는 70", asking.read(asking.EVAL / "dev_questions.jsonl") + asking.read(asking.EVAL / "table_questions.jsonl")), ("tune", asking.tune_items())):
        for q in rows:
            decision = decide(q["question"], conditions[q["id"]], catalog)
            if decision.action == "answer" and q["evidence"] and len(gold := known(q["evidence"])) == len(q["evidence"]):
                ids = list(dict.fromkeys(d for some in decision.doc_ids.values() for d in some))
                out.append((name, q["id"], q["question"], conditions[q["id"]]["asked"], ids, gold))
    dialogues = {d["id"]: d["turns"] for d in memory.read(memory.DIALOGUES)}
    for r in memory.read(memory.HERE / "turns_fixed.jsonl"):
        if r["turn"] > 1 and r.get("action") in ("answer", "not_found"):
            gold, ids = known(dialogues[r["id"]][r["turn"] - 1].get("evidence", [])), [d for d in r["doc_ids"] if d not in catalog.hidden]
            if gold and ids:
                out.append(("이어 물음", f"{r['id']} {r['turn']}", r["question"], r["asked"], ids, gold))
    return out


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    catalog, searcher, memo = Catalog(as_of=base.asking.AS_OF), Searcher.load(), {}

    def find(query, doc_id):
        if (query, doc_id) not in memo:
            memo[query, doc_id] = [c for _, c in searcher.search(query, DEPTH, [doc_id])]
        return memo[query, doc_id]

    def tail(query, more, ids, n):
        """앞은 그대로 두고 뒤의 n자리를 다른 질의로 찾은 것으로 바꾼다."""
        first = base.alternate([find(query, d) for d in ids], FIRST)
        if not more:
            return first
        kept = first[:FIRST - n]
        return kept + [c for c in base.alternate([find(more, d) for d in ids], DEPTH) if c not in kept][:n]

    both = lambda query, more, ids: base.alternate([[c for _, c in fuse([[(0, c) for c in find(q, d)] for q in (query, more) if q], DEPTH)] for d in ids], FIRST)
    heading = lambda asked: " ".join(filter(None, (HEADINGS.get(a) for a in asked)))
    ways = {"지금": lambda q, asked, ids: tail(q, "", ids, 0)}
    for n in (1, 2, 3):
        ways |= {f"뒤 {n}자리를 바꾼 질의로": lambda q, asked, ids, n=n: tail(q, plain_query(q, asked), ids, n), f"뒤 {n}자리를 절의 제목으로": lambda q, asked, ids, n=n: tail(q, heading(asked), ids, n),
                 f"자격을 물었을 때만 뒤 {n}자리를 절의 제목으로": lambda q, asked, ids, n=n: tail(q, heading(asked) if ELIGIBILITY in asked else "", ids, n)}
    ways |= {"바꾼 질의와 합침": lambda q, asked, ids: both(q, plain_query(q, asked), ids), "절의 제목과 합침": lambda q, asked, ids: both(q, heading(asked), ids)}

    items = load_items(catalog, searcher.bm25.chunks)
    sets = list(dict.fromkeys(i[0] for i in items))
    print(f"근거가 모두 넘어간 문항. 넘기는 글은 모두 {FIRST}개다.\n\n| 고르는 법 | " + " | ".join(f"{s} ({sum(i[0] == s for i in items)})" for s in sets) + f" | 합 ({len(items)}) | 얻음 | 잃음 |\n|---|" + "---:|" * (len(sets) + 1) + "---|---|")
    now = {}
    for name, way in ways.items():
        ok = {i[:2]: all(any(holds(c, e) for c in found) for e in i[5]) for i in items for found in [way(*i[2:5])]}
        now = now or ok
        print(f"| {name} | " + " | ".join(str(sum(ok[k] for k in ok if k[0] == s)) for s in sets) + f" | {sum(ok.values())} | {', '.join(k[1] for k in ok if ok[k] > now[k])} | {', '.join(k[1] for k in ok if ok[k] < now[k])} |")

    print("\n에이전트의 대화에서 근거를 못 넘긴 차례를 그때의 상태로 다시 찾은 것\n\n| 차례 | 근거가 있는 쪽 | 표에서 | 글에서(몇 번째) |\n|---|---|---|---|")
    with open(base.ROOT / "experiments/agent/runs/first.jsonl", encoding="utf-8") as f:
        runs = {r["id"]: r["turns"] for r in map(json.loads, f)}
    for dialogue, turn, pages in AGENT:
        text = runs[dialogue][turn - 1]["user"]
        state = [s["result"]["state"] for s in runs[dialogue][turn - 1]["steps"] if isinstance(s.get("result"), dict) and "state" in s["result"]][-1]
        question, conditions = state["question"], {"intent": state["question"]["intent"], "asked": state["question"]["asked"], "search": state["search"], "applicant": state["applicant"]}
        decision = decide(f"{question['text']}\n{text}", conditions, catalog, state["asked_fields"], 2, question["who"], state["focus_doc_ids"])
        found = gather(text, question["text"], conditions, decision, catalog, searcher, held_out())
        texts = [e for e in found if not e["table"]]
        print(f"| {dialogue} {turn} | {', '.join(map(str, sorted(pages)))} | {', '.join(e['table'] for e in found if e['table'] and pages & set(e['pages'])) or '-'} | {', '.join(str(n) for n, e in enumerate(texts, 1) if pages & set(e['pages'])) or '-'} |")


if __name__ == "__main__":
    main()
