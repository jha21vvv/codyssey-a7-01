"""LLM에 넘어가지 않은 근거가 그 공고의 글 조각에서 몇 위인지 본다. LLM을 부르지 않는다.

    python experiments/retry/rank_missing.py dev          # dev, fresh, final, unseen, again 가운데 하나. 모두 이미 본 문항이다

999는 그 글을 담은 조각을 찾지 못했다는 뜻이다(표의 줄이라 글자가 다르게 이어지는 것). `공고 다름`은 답할 공고를 다르게 고른 것이다.
"""
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
if sys.argv[1:] != ["dev"]:
    os.environ["NOTICE_RAG_OPEN_HELD_OUT"] = "1"
sys.path[:0] = [str(HERE), str(HERE.parents[1] / "src"), str(HERE.parents[1] / "eval")]
import query_ways as ways  # noqa: E402
from notice_rag import conversation  # noqa: E402
from notice_rag.notices import Catalog  # noqa: E402
from notice_rag.search import Searcher  # noqa: E402

base = ways.base


def main(which):
    if which == "again":
        base.saved_conditions = lambda _: ways.again_conditions()
    catalog, searcher = Catalog(as_of=base.AS_OF, hide=base.held_out()), Searcher.load()
    rows, _ = base.turns(which, catalog, searcher)
    chunks, neighbors = searcher.bm25.chunks, base.joined(searcher.bm25.chunks)
    for (_, q, args), graded in zip(rows, base.grade(rows, conversation.gather, neighbors)):
        for e, given in zip(q["evidence"], graded[2]):
            if given or "file" in e:
                continue
            doc_id, quote = e["doc_id"], base.norm(e["quote"])
            if doc_id not in {d for some in args[3].doc_ids.values() for d in some}:
                print(f"{q['id']}\t공고 다름 {doc_id}")
                continue
            holds = {c["chunk_id"] for c in chunks if c["doc_id"] == doc_id and quote in base.norm(c["text_raw"])} or {i for ids, text in neighbors.get(doc_id, ()) if len(ids) == 2 and quote in text for i in ids}
            ranks = [min((n for n, (_, c) in enumerate(searcher.search(args[1], 200, [doc_id], way), 1) if c["chunk_id"] in holds), default=999) for way in ("vector", "bm25", "hybrid")]
            print(f"{q['id']}\t벡터 {ranks[0]}\tBM25 {ranks[1]}\t합 {ranks[2]}\t{e['quote'][:50]!r}")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main(sys.argv[1])
