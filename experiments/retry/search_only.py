"""처음에 몇 개를 넘길지, 다시 찾을 때 질의를 어떻게 바꿀지 LLM 없이 잰다. 기준은 rules.md의 2절이다.

    python experiments/retry/search_only.py [--detail]

문항은 tune 40개와 있는 70개 가운데 decide가 답으로 보내고 공고문에 근거가 있는 것이다. 공고는 decide가 고른 것에서 찾는다. check 문항은 읽지 않는다. LLM을 부르지 않는다.
"""
import argparse
import importlib.util
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "eval")]
from notice_rag.asking import decide  # noqa: E402
from preprocessing.chunking import passage, token_counter  # noqa: E402
from notice_rag.notices import Catalog  # noqa: E402
from notice_rag.retry import plain_query, search_again  # noqa: E402
from notice_rag.search import Searcher  # noqa: E402
from score_search import holds  # noqa: E402

spec = importlib.util.spec_from_file_location("asking_measure", ROOT / "experiments/asking/measure.py")
asking = importlib.util.module_from_spec(spec)
spec.loader.exec_module(asking)
DEEP, MORE = 30, 10


def alternate(lists, k):
    """공고마다 찾은 것을 번갈아 담는다. conversation.text_evidence와 같다."""
    found = {}
    for rank in range(max(map(len, lists), default=0)):
        for one in lists:
            if rank < len(one):
                found.setdefault(one[rank]["chunk_id"], one[rank])
    return list(found.values())[:k]


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--detail", action="store_true")
    args = parser.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    catalog, searcher, conditions = Catalog(as_of=asking.AS_OF), Searcher.load(), asking.load_conditions()
    chunks, count = searcher.bm25.chunks, token_counter()
    size = lambda some: sum(count(passage(c)) for c in some)
    items = [(name, q) for name, rows in (("있는 70", asking.read(asking.EVAL / "dev_questions.jsonl") + asking.read(asking.EVAL / "table_questions.jsonl")), ("tune", asking.tune_items())) for q in rows]
    rows, left_out = [], {"되묻거나 공고가 없음": [], "근거가 공고문에 없음": [], "이어지지 않는 인용문": []}
    for name, q in items:
        decision = decide(q["question"], conditions[q["id"]], catalog)
        gold = [e for e in q["evidence"] if "file" not in e]
        ids = list(dict.fromkeys(d for some in decision.doc_ids.values() for d in some))
        if decision.action != "answer":
            left_out["되묻거나 공고가 없음"].append(q["id"])
        elif not gold or len(gold) < len(q["evidence"]):
            left_out["근거가 공고문에 없음"].append(q["id"])
        elif not all(any(holds(c, e) for c in chunks) for e in gold):
            left_out["이어지지 않는 인용문"].append(q["id"])
        else:
            find = lambda query, method="hybrid": alternate([[c for _, c in searcher.search(query, DEEP, [d], method)] for d in ids], DEEP * len(ids))
            first = find(q["question"])
            rank = lambda found: [next((n for n, c in enumerate(found, 1) if holds(c, e)), None) for e in gold]
            tries = {}
            for k in (5, 8, 10):
                shown = {c["chunk_id"] for c in first[:k]}
                left = [e for e in gold if not any(holds(c, e) for c in first[:k])]
                fresh = lambda found: [c for c in found if c["chunk_id"] not in shown][:MORE]
                query = plain_query(q["question"], conditions[q["id"]]["asked"])
                for label, found in (("같은 질의의 다음 10개", fresh(first)), ("BM25만", fresh(find(q["question"], "bm25"))), ("공고문의 말로 바꾼 질의", fresh(find(query))),
                                     ("바꾼 질의와 처음 질의를 합침", [c for _, c in search_again(searcher, q["question"], query, ids, shown, MORE)])):
                    tries[k, label] = all(any(holds(c, e) for c in found) for e in left)
            rows.append({"id": q["id"], "set": name, "group": q["group"], "topic": q.get("topic"), "ranks": rank(first), "tries": tries, "tokens": [size(first[:k]) for k in (5, 8, 10)], "query": plain_query(q["question"], conditions[q["id"]]["asked"])})
    print(f"문항 {len(items)}개 가운데 {len(rows)}개를 잰다.")
    for why, ids in left_out.items():
        print(f"- 뺀 것 {len(ids)}개, {why}: {', '.join(ids)}")
    whole = lambda r, k: all(x and x <= k for x in r["ranks"])
    sets = ("있는 70", "tune")
    print("\n| 처음에 넘기는 수 | " + " | ".join(f"{s} ({sum(r['set'] == s for r in rows)})" for s in sets) + f" | 합 ({len(rows)}) | 토큰(중앙값) |\n|---|---:|---:|---:|---:|")
    for n, k in enumerate((5, 8, 10)):
        cells = [sum(whole(r, k) for r in rows if r["set"] == s) for s in sets]
        print(f"| {k} | {cells[0]} | {cells[1]} | {sum(cells)} | {sorted(r['tokens'][n] for r in rows)[len(rows) // 2]:,} |")
    print("\n처음에 다 못 찾은 문항에서, 새 청크 10개를 더 보면 근거가 모두 갖춰지는 수\n\n| 다시 찾는 법 | " + " | ".join(f"처음 {k}개 뒤 (못 찾은 {sum(not whole(r, k) for r in rows)})" for k in (5, 8, 10)) + " |\n|---|---:|---:|---:|")
    for label in dict.fromkeys(label for _, label in rows[0]["tries"]):
        print(f"| {label} | " + " | ".join(str(sum(r["tries"][k, label] for r in rows if not whole(r, k))) for k in (5, 8, 10)) + " |")
    if args.detail:
        print("\n| 문항 | 묶음 | 근거의 순위 | 바꾼 질의 | 처음 10개 뒤에 찾은 법 |\n|---|---|---|---|---|")
        for r in rows:
            if not whole(r, 5):
                print(f"| {r['id']} | {r['group']} {r['topic']} | {', '.join(str(x or '-') for x in r['ranks'])} | {r['query'][:90]} | {', '.join(label for (k, label), ok in r['tries'].items() if k == 10 and ok) if not whole(r, 10) else '처음 10개에 있음'} |")


if __name__ == "__main__":
    main()
