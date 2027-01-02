"""멘토가 권한 `목차 → 문단`(S8a, S8b)을 S3, S5b와 공고 50개에서 견준다. 규칙은 rules_mentor.md에 있다. LLM을 부르지 않는다.

    python experiments/chunking/mentor_way.py build S8a      # 청크와 벡터. 이미 맞는 벡터는 다시 만들지 않는다. index.csv에는 적지 않는다
    python experiments/chunking/mentor_way.py search         # 네 방법의 문항마다의 순위를 mentor_search.jsonl에 적는다
    python experiments/chunking/mentor_way.py report
    python experiments/chunking/mentor_way.py handed S8b unseen      # 서비스가 LLM에 넘기는 근거까지. 묶음은 dev, final, fresh, unseen (retry/find_more.py)

찾기와 채점은 notices50.py의 것을 그대로 쓴다. 앞의 결과 파일(search_50_*.jsonl)은 건드리지 않고, S3과 S5b가 그때와 같은 수인지 견준다.
"""
import argparse
import hashlib
import json
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import notices50 as base  # noqa: E402
from notice_rag import index  # noqa: E402
from preprocessing.chunking import BLOCKS, load_blocks  # noqa: E402

NAMES = ("S3", "S5b", "S8a", "S8b")
OUT, RULES = base.HERE / "mentor_search.jsonl", base.HERE / "rules_mentor.md"
MIXED = ("tbl-14", "tbl-21", "tbl-35", "tbl-38", "tbl-40", "tbl-45")


def rules_hash():
    """`나중에 고친 것`의 앞까지. 점수를 본 뒤에 규칙이 바뀌지 않았는지 본다."""
    text = RULES.read_text(encoding="utf-8").split("## 나중에 고친 것")[0]
    return hashlib.sha256(text.encode()).hexdigest()[:16]


def saved_conditions(asked):
    """청킹 비교 때 뽑아 둔 조건을 문항 번호로 읽는다. 그 뒤 지시문과 모델이 바뀌어 열쇠로는 찾을 수 없다."""
    rows = base.read(base.ROOT / "experiments/understanding/conditions.jsonl") + base.read(base.ROOT / "experiments/notices_50/conditions.jsonl")
    found = {r["id"]: r for r in rows}
    assert len(found) == len(rows) and set(asked) <= set(found)
    return {i: found[i] for i in asked}


base.load_conditions = saved_conditions


def run_build(names):
    doc_ids = sorted(p.stem for p in BLOCKS.glob("*.jsonl"))
    for name in names:
        index.build(name, doc_ids, {}, files_only=True)


def run_search(names):
    here, rows = base.HERE, []
    with tempfile.TemporaryDirectory() as folder:
        base.HERE = Path(folder)          # notices50은 결과를 HERE에 적는다. 앞의 결과를 덮어쓰지 않는다
        try:
            base.run_search(argparse.Namespace(strategy=list(NAMES)))
            for name in NAMES:
                rows += base.read(Path(folder) / f"search_50_{name}.jsonl")
        finally:
            base.HERE = here
    base.write(OUT, [{"rules": rules_hash()}, *rows])


def sections_in(chunk, groups):
    return len({groups[i] for i in chunk["block_ids"] if i in groups})


def run_report(names):
    first, *found = base.read(OUT)
    print("규칙이 점수를 내기 전과 같음:", first["rules"] == rules_hash(), first["rules"])
    for name in ("S3", "S5b"):
        before = {(r["id"], r["scope"], r["pool"]): r["ranks"] for r in base.read(base.HERE / f"search_50_{name}.jsonl")}
        now = [r for r in found if r["strategy"] == name]
        print(f"{name}: 청킹 비교 때와 순위가 다른 줄 {sum(before[r['id'], r['scope'], r['pool']] != r['ranks'] for r in now)} / {len(now)}")

    print("\n| 방법 | 청크 | 글자 수 중앙값 | 100자가 안 되는 청크 | 절이 둘 이상 섞인 청크 |\n|---|---:|---:|---:|---:|")
    doc_ids = sorted(p.stem for p in BLOCKS.glob("*.jsonl"))
    groups = {b["block_id"]: b["chunk_group"] for d in doc_ids for b in load_blocks(d) if not b["heading"]}
    for name in NAMES:
        chunks = [c for d in doc_ids for c in index.load_chunks(name, d)]
        sizes = sorted(len(c["text_raw"]) for c in chunks)
        print(f"| {name} | {len(chunks):,} | {sizes[len(sizes) // 2]} | {sum(s < 100 for s in sizes) / len(sizes):.0%} | {sum(sections_in(c, groups) > 1 for c in chunks) / len(chunks):.0%} |")

    base.STRATEGIES, base.read_search = NAMES, lambda: found
    base.pairs = pairs
    base.run_report(None)
    main_rows = {(r["strategy"], r["id"]): r for r in found if (r["scope"], r["pool"]) == base.MAIN}
    print("\n섞인 청크 때문에 놓쳤던 문항의 가장 낮은 근거의 순위(-는 30위 밖):\n\n| 문항 | " + " | ".join(NAMES) + " |\n|---|" + "---:|" * len(NAMES))
    for i in MIXED:
        worst = lambda ranks: "-" if None in ranks else max(ranks)
        print(f"| {i} | " + " | ".join(str(worst(main_rows[n, i]["ranks"]["hybrid"])) for n in NAMES) + " |")


def pairs(hits, names=None):
    for a, b in (("S3", "S8a"), ("S3", "S8b"), ("S5b", "S8b")):
        better, worse = base.changed(hits[a], hits[b])
        print(f"- {a} → {b}: 좋아짐 {len(better)} / 나빠짐 {len(worse)}, 차이 {len(better) - len(worse):+d} (부호검정 p={base.sign_test(len(better), len(worse)):.2f})"
              f"\n  - 좋아짐 {' '.join(better) or '없음'}\n  - 나빠짐 {' '.join(worse) or '없음'}")


def run_handed(names):
    """find_more.py를 청크만 바꿔 그대로 돌린다. 떼어 둔 공고를 여는지는 find_more.py가 sys.argv를 보고 정한다."""
    from notice_rag.search import Searcher
    name, which = names
    load = Searcher.load
    Searcher.load = lambda: load(name)
    sys.argv = ["find_more.py", which, "--detail"]
    sys.path.insert(0, str(base.ROOT / "experiments/retry"))
    import find_more
    print(f"## {name}, {which}")
    find_more.main()


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("step", choices=("build", "search", "report", "handed"))
    parser.add_argument("strategy", nargs="*", default=["S8a", "S8b"])
    args = parser.parse_args()
    {"build": run_build, "search": run_search, "report": run_report, "handed": run_handed}[args.step](args.strategy)
