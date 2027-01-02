"""재순위 모델로 공고 안의 글 순서를 다시 매기면 근거가 더 넘어가는지 LLM 없이 견준다. 기준은 rules.md의 12절이다.

    python experiments/retry/rerank_ways.py 모델_폴더 dev 결과.json          # dev, fresh, again 가운데 하나. 그래픽 카드가 있으면 그것으로 잰다
    python experiments/retry/rerank_ways.py 모델_폴더 dev --time          # CPU에서 질문 하나에 걸리는 시간
    python experiments/retry/query_ways.py sum 결과1.json 결과2.json 결과3.json          # 합친 표

서비스의 코드는 바꾸지 않는다. 모델은 BAAI/bge-reranker-v2-m3의 953dc6f이고 저장소에 두지 않는다. 모두 이미 본 문항이다.
"""
import json
import os
import statistics
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
if sys.argv[2:3] != ["dev"]:
    os.environ["NOTICE_RAG_OPEN_HELD_OUT"] = "1"
sys.path[:0] = [str(HERE), str(HERE.parents[1] / "src"), str(HERE.parents[1] / "eval")]
import torch  # noqa: E402
from sentence_transformers import CrossEncoder  # noqa: E402
import query_ways as ways  # noqa: E402
from notice_rag import conversation  # noqa: E402
from notice_rag.notices import Catalog  # noqa: E402
from notice_rag.search import Searcher  # noqa: E402

base, CANDIDATES = ways.base, 50
WAYS = [("지금", 0), ("바꿈", 0), ("더함", 1), ("더함", 2), ("더함", 3)]


class Reranker:
    """질문과 공고가 같으면 한 번만 매긴다"""

    def __init__(self, folder, device):
        self.model, self.kept = CrossEncoder(folder, device=device, max_length=512, model_kwargs={"dtype": torch.float16 if device == "cuda" else torch.float32}), {}

    def order(self, searcher, question, doc_ids):
        key = question, tuple(doc_ids)
        if key not in self.kept:
            found = [c for _, c in searcher.search(question, CANDIDATES, list(doc_ids))]
            scores = self.model.predict([(question, c["text_for_index"]) for c in found], batch_size=16, show_progress_bar=False) if found else []
            self.kept[key] = sorted(((float(s), c) for s, c in zip(scores, found)), key=lambda x: -x[0])
        return self.kept[key]


class Reordered:
    """처음 찾는 글만 다시 매긴 순서로 주는 Searcher"""

    def __init__(self, inner, question, reranker):
        self.inner, self.question, self.reranker = inner, question, reranker

    def __getattr__(self, name):
        return getattr(self.inner, name)

    def search(self, question, k=10, doc_ids=None, method="hybrid"):
        if method != "hybrid" or question != self.question or not doc_ids:
            return self.inner.search(question, k, doc_ids, method)
        return self.reranker.order(self.inner, question, doc_ids)[:k]


def gather_with(how, count, reranker):
    original, gather_original = conversation.text_evidence, conversation.gather

    def text_evidence(query, doc_ids, searcher, k, *rest):
        out = original(query, doc_ids, Reordered(searcher, query, reranker) if how == "바꿈" else searcher, k, *rest)
        have = {e["chunk_id"] for e in out}
        for d in doc_ids if count and len(doc_ids) <= 2 else ():
            found = [(s, c) for s, c in reranker.order(searcher, query, [d]) if c["chunk_id"] not in have][:count]
            have |= {c["chunk_id"] for _, c in found}
            out += [{"doc_id": c["doc_id"], "pages": c["pages"], "table": "", "chunk_id": c["chunk_id"], "score": s, "text": conversation.passage(c)} for s, c in found]
        return out

    def gather(*args):
        conversation.text_evidence = text_evidence
        try:
            return gather_original(*args)
        finally:
            conversation.text_evidence = original
    return gather


def main(folder, which, out):
    timing = out == "--time"
    if which == "again":
        base.saved_conditions = lambda _: ways.again_conditions()
    catalog, searcher = Catalog(as_of=base.AS_OF, hide=base.held_out()), Searcher.load()
    reranker, neighbors = Reranker(folder, "cuda" if torch.cuda.is_available() and not timing else "cpu"), base.joined(searcher.bm25.chunks)
    rows, _ = base.turns(which, catalog, searcher)
    if timing:
        took = []
        for _, _, args in rows[:5]:
            start = time.perf_counter()
            reranker.order(searcher, args[1], [next(d for some in args[3].doc_ids.values() for d in some)])
            took.append(time.perf_counter() - start)
        print(f"CPU {torch.get_num_threads()}줄기, 후보 {CANDIDATES}개, 5문항: 첫째를 뺀 중앙값 {statistics.median(took[1:]):.1f}초, 모두 {[round(t, 1) for t in took]}")
        return
    found = {}
    for how, count in WAYS:
        graded = base.grade(rows, gather_with(how, count, reranker), neighbors)
        found[how + (f" · {count}" if count else "")] = {"whole": {r[1]: all(r[2]) for r in graded}, "evidence": sum(sum(r[2]) for r in graded), "letters": [r[3] for r in graded]}
    Path(out).write_text(json.dumps(found, ensure_ascii=False), encoding="utf-8")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main(*sys.argv[1:4])
