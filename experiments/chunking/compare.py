"""청킹 방법을 같은 문항으로 나란히 견준다. 고르는 규칙은 comparison.md에 있다.

    python experiments/chunking/compare.py S0 S1            # 마지막 것을 바로 앞의 것과 견준다
    python experiments/chunking/compare.py S0 S1 S2 --base S1
    python experiments/chunking/compare.py S3 --misses      # 놓친 문항마다 근거의 순위와 대신 나온 청크
    python experiments/chunking/compare.py S3 S5b --title-only      # LLM에 되풀이한 열 이름을 넘기지 않으면

맞는 청크인지는 eval/score_search.py로, 표의 열 이름이 함께 있는지는 check_chunks.py로 본다. 여기서 새로 정한 자는 `같은 분량`뿐이다.
"""
import argparse
import json
import math
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "eval"), str(Path(__file__).parent)]
from check_chunks import check_quote, load  # noqa: E402
from notice_rag.bm25 import BM25Index  # noqa: E402
from preprocessing.chunking import passage, token_counter  # noqa: E402
from notice_rag.memory_index import MemoryIndex  # noqa: E402
from notice_rag.search import DEPTH, Searcher, question_encoder  # noqa: E402
from score_search import all_within, any_within, holds, measure, reciprocal, select  # noqa: E402

BUDGET = 1500          # `같은 분량`의 토큰. S0의 상위 5개가 평균 1,435개다
TOPICS = {"자격": "05 08 09 12 13 15 20", "금액": "01 03 04 06 07 11 19", "일정": "02 18", "그 밖": "10 14 16 17"}


def with_names(item, chunks, blocks):
    """문항의 근거가 모두 들었고, 표의 행이면 행과 열 이름까지 LLM에 넘길 글 하나에 함께 있는지. 표의 근거가 없으면 두 번째 값이 False다."""
    found = [check_quote(e["quote"], e["page"], [c for c in chunks if c["doc_id"] == e["doc_id"]], blocks[e["doc_id"]]) for e in item["evidence"]]
    return all(verdict == "온전함" and (row is None or row["열 이름"]) for verdict, row in found), any(row for _, row in found)


def sign_test(better, worse):
    """양측 부호검정의 p. 바뀐 문항만으로 셈한다."""
    n = better + worse
    return min(1.0, 2 * sum(math.comb(n, i) for i in range(min(better, worse) + 1)) / 2 ** n) if n else 1.0


def interval(hits, n, z=1.96):
    """비율의 95% 신뢰구간(윌슨)"""
    p, d = hits / n, 1 + z * z / n
    mid, half = (p + z * z / (2 * n)) / d, z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return f"{mid - half:.0%}~{mid + half:.0%}"


def run(strategy, items, blocks, encode, count_tokens, title_only=False):
    index = MemoryIndex.load(strategy)
    for c in index.chunks if title_only else []:
        c["context"] = " > ".join(c["section_path"]) if "context" in c else ""
    searcher = Searcher(index, BM25Index(index.chunks), encode)
    ranks = measure(items, searcher.search)
    size = lambda text: count_tokens(text) - count_tokens("")
    out = {"chunks": len(index.chunks), "ranks": ranks, "hit": {}, "tokens": [], "chars": [], "kept": {}, "named": {}, "in_table": set()}
    for scope in ("좁힘", "전체"):
        out["hit"][scope] = {i: all_within(r, 5) for i, r in ranks[scope, "hybrid"].items()}
    out["hit"]["같은 분량"] = {}
    section = {b["block_id"]: tuple(b["section_path"]) for bs in blocks.values() for b in bs}
    out["mixed"] = sum(len({section[i] for i in c["block_ids"]}) > 1 for c in index.chunks) / len(index.chunks)
    out["one_section"] = 0
    for item in items:
        doc_ids = sorted({e["doc_id"] for e in item["evidence"]})
        found = [c for _, c in searcher.search(item["question"], 2 * DEPTH, doc_ids)]
        out["one_section"] += len({(c["doc_id"], *c["section_path"]) for c in found[:5]}) == 1
        out["chars"].append(sum(len(passage(c)) for c in found[:5]))
        out["tokens"].append(sum(size(passage(c)) for c in found[:5]))
        out["named"][item["id"]] = with_names(item, found[:5], blocks)[0]
        whole, in_table = with_names(item, [c for c in index.chunks if c["doc_id"] in doc_ids], blocks)
        if in_table:
            out["in_table"].add(item["id"])
            out["kept"][item["id"]] = whole
        total, inside = 0, []
        for c in found:
            total += size(passage(c))
            if total > BUDGET:
                break
            inside.append(c)
        out["hit"]["같은 분량"][item["id"]] = all(any(holds(c, e) for c in inside) for e in item["evidence"])
    return out


def misses(strategy, items, encode):
    """좁힘에서 놓친 문항. 근거마다 합친 것, 벡터, BM25의 순위(끝까지 센 것)를 적고, 상위 5개를 보인다."""
    index = MemoryIndex.load(strategy)
    searcher = Searcher(index, BM25Index(index.chunks), encode)
    for item in items:
        doc_ids = sorted({e["doc_id"] for e in item["evidence"]})
        found = {m: [c for _, c in searcher.search(item["question"], 2 * DEPTH if m == "hybrid" else len(index.chunks), doc_ids, m)] for m in ("hybrid", "vector", "bm25")}
        ranks = [[next((n for n, c in enumerate(cs, 1) if holds(c, e)), None) for cs in found.values()] for e in item["evidence"]]
        if all_within([r[0] for r in ranks], 5):
            continue
        print(f"\n{item['id']} [{item['topic']}] {item['question']}")
        for e, rank in zip(item["evidence"], ranks):
            print(f"   근거 {e['doc_id']}번 {e['page']}쪽: 합친 것 {rank[0] or '-'}, 벡터 {rank[1] or '-'}, BM25 {rank[2] or '-'} | {e['quote'][:50]}")
        for n, c in enumerate(found["hybrid"][:5], 1):
            print(f"   {n}위 {c['chunk_id']} {c['pages']}쪽 {' > '.join(c['section_path'])[-45:]} | {' '.join(c['text_raw'].split())[:70]}")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("strategies", nargs="+")
    parser.add_argument("--base", help="견줄 방법. 기본은 마지막에서 두 번째 것")
    parser.add_argument("--misses", action="store_true", help="마지막 방법이 좁힘에서 놓친 문항만 보인다")
    parser.add_argument("--title-only", action="store_true", help="LLM에 넘길 글에서 되풀이한 열 이름을 빼고 센다")
    args = parser.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    encode, count_tokens = question_encoder(), token_counter()
    doc_ids = [p.stem for p in sorted((ROOT / "data/processed/chunks/S0").glob("*.jsonl"))]
    blocks = {d: load(ROOT / f"data/processed/blocks/{d}.jsonl") for d in doc_ids}
    items, _ = select(load(ROOT / "eval/dev_questions.jsonl"), doc_ids)
    if args.misses:
        return misses(args.strategies[-1], items, encode)
    found = {s: run(s, items, blocks, encode, count_tokens, args.title_only) for s in dict.fromkeys(args.strategies + ([args.base] if args.base else []))}
    n = len(items)

    print(f"확인된 {n}문항, 합친 검색. 토큰은 LLM에 넘길 글을 임베딩 모델의 토크나이저로 센 것이다.\n")
    print("| 방법 | 청크 | 좁힘 모두 5 | 95% 구간 | 모두 10 | 하나라도 5 | MRR@10 | 전체 모두 5 | 모두 10 | 열 이름까지 | 상위 5개에 열 이름까지 | 상위 5개 글자 / 토큰 | 같은 분량 |")
    print("|---|" + "---:|" * 12)
    for s, r in found.items():
        near, far = r["ranks"]["좁힘", "hybrid"].values(), r["ranks"]["전체", "hybrid"].values()
        hits = sum(r["hit"]["좁힘"].values())
        print(f"| {s} | {r['chunks']:,} | {hits}/{n} | {interval(hits, n)} | {sum(all_within(x, 10) for x in near)} | {sum(any_within(x, 5) for x in near)} | {sum(map(reciprocal, near)) / n:.3f} "
              f"| {sum(r['hit']['전체'].values())}/{n} | {sum(all_within(x, 10) for x in far)} | {sum(r['kept'].values())}/{len(r['in_table'])} | {sum(r['named'].values())}/{n} "
              f"| {sum(r['chars']) / n:,.0f} / {sum(r['tokens']) / n:,.0f} | {sum(r['hit']['같은 분량'].values())}/{n} |")

    print("\n항목별, 좁힘의 `모두 상위 5`\n\n| 방법 | " + " | ".join(f"{k} ({len(v.split())})" for k, v in TOPICS.items()) + " |\n|---|" + "---:|" * len(TOPICS))
    for s, r in found.items():
        print(f"| {s} | " + " | ".join(str(sum(r["hit"]["좁힘"][f"dev-{i}"] for i in v.split())) for v in TOPICS.values()) + " |")

    print("\n절이 둘 이상 섞인 청크: " + ", ".join(f"{s} {r['mixed']:.0%}" for s, r in found.items()))
    print("좁힘의 상위 5개가 모두 한 절인 문항: " + ", ".join(f"{s} {r['one_section']}" for s, r in found.items()))

    base = args.base or args.strategies[-2]
    for s in [s for s in found if s != base] if args.base else args.strategies[-1:]:
        print(f"\n{base} → {s}")
        for scope in ("좁힘", "전체", "같은 분량"):
            old, new = found[base]["hit"][scope], found[s]["hit"][scope]
            better, worse = [i for i in old if new[i] and not old[i]], [i for i in old if old[i] and not new[i]]
            print(f"- {scope}: 좋아짐 {len(better)} {' '.join(better)} / 나빠짐 {len(worse)} {' '.join(worse)} (부호검정 p={sign_test(len(better), len(worse)):.2f})")
        ratio = sum(found[s]["tokens"]) / sum(found[base]["tokens"])
        print(f"- 상위 5개의 토큰 {ratio:.2f}배, 열 이름까지 든 문항 {sum(found[base]['kept'].values())} → {sum(found[s]['kept'].values())}")


if __name__ == "__main__":
    main()
