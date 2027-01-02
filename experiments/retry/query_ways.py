"""글을 찾는 질의를 바꾸면 근거가 더 넘어가는지 LLM 없이 견준다. 기준은 rules.md의 11절이다.

    python experiments/retry/query_ways.py dev 결과.json          # dev, fresh, again 가운데 하나. 셋을 따로 동시에 돌려도 된다
    python experiments/retry/query_ways.py sum 결과1.json 결과2.json 결과3.json          # 합친 표

서비스의 코드는 바꾸지 않고, 글을 찾는 자리(text_evidence)만 바꿔 끼운다. 모두 이미 본 문항이다.
"""
import json
import os
import re
import statistics
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
if sys.argv[1:2] and sys.argv[1] not in ("dev", "sum"):
    os.environ["NOTICE_RAG_OPEN_HELD_OUT"] = "1"
sys.path[:0] = [str(HERE), str(ROOT / "src"), str(ROOT / "eval")]
import find_more as base  # noqa: E402
from notice_rag import conversation  # noqa: E402
from notice_rag.notices import Catalog  # noqa: E402
from notice_rag.search import DEPTH, Searcher, fuse  # noqa: E402

NAMES = re.compile(r"SH|LH|서울주택도시공사|(?:20)?\d{2}\s*년도?|제?\s*\d+\s*차|[상하]반기|공고|모집|공공임대|예비입주자|입주자", re.I)
WORDS = {r["id"]: r for r in base.read("experiments/retry/look_for.jsonl")} if (HERE / "look_for.jsonl").exists() else {}


def asks(text):
    return " ".join(s for s in re.split(r"(?<=[?!.])\s+|\n+", text.strip()) if "?" in s) or text


def without(text, conditions, people=True):
    """조건으로 뽑힌 토막과 공고를 부르는 말을 뺀 물음. 단지와 주택형은 둔다"""
    rows = conditions["search"] + (conditions["applicant"] if people else [])
    for part in sorted({r["source_text"] for r in rows if r.get("source_text") and r["field"] not in ("complex", "housing_type")}, key=len, reverse=True):
        text = text.replace(part, " ")
    return " ".join(re.sub(r"[()「」,·]", " ", NAMES.sub(" ", text)).split())


QUERIES = {"공고 이름을 뺌": lambda q, c, i: without(q, c, False), "이름과 사정을 뺌": lambda q, c, i: without(q, c), "묻는 문장만": lambda q, c, i: asks(q), "모두 뺌": lambda q, c, i: without(asks(q), c),
           "처음 질의(대조)": lambda q, c, i: q, "찾을 말": lambda q, c, i: WORDS[i]["look_for"], "있을 법한 문장": lambda q, c, i: WORDS[i]["sentence"], "찾을 말과 문장": lambda q, c, i: f"{WORDS[i]['look_for']} {WORDS[i]['sentence']}"}
OURS, LLM = list(QUERIES)[:4], list(QUERIES)[5:]
WAYS = [("지금", "", 0), *((how, q, 0) for how in ("바꿈", "섞음") for q in OURS), *(("더함", q, n) for q in [*OURS, "처음 질의(대조)", *(LLM if WORDS else [])] for n in (1, 2, 3))]


def again_conditions():
    out, heard = [], {a["id"]: a["heard"] for a in base.read("experiments/again/answers_now.jsonl")}
    for q in base.read("eval/again_questions.jsonl"):
        h = heard[q["id"]]
        clean = base.tidy(q["question"], h["first"])[0]
        if h.get("second"):
            clean = base.keep_first(clean, {"intent": h["intent"], "asked": h["asked"], "search": base.read_again(q["question"], [dict(r) for r in h["search"]]), "applicant": h["applicant"]})
        out.append(("둘째 새 40", q, {**h, **clean}))
    return out


class Swapped:
    """처음 찾기(hybrid)의 질의만 바꾼 Searcher. 나머지는 그대로다"""

    def __init__(self, inner, query, mix):
        self.inner, self.query, self.mix = inner, query, mix

    def __getattr__(self, name):
        return getattr(self.inner, name)

    def search(self, question, k=10, doc_ids=None, method="hybrid"):
        if method != "hybrid":
            return self.inner.search(question, k, doc_ids, method)
        if self.mix:
            return fuse([self.inner.search(q, DEPTH, doc_ids, m) for q in (question, self.query) for m in ("vector", "bm25")], k)
        return self.inner.search(self.query, k, doc_ids)


def gather_with(how, name, count, ids_of):
    """gather와 같은 것을 하되 글을 찾는 법만 바꾼 함수"""
    original = conversation.text_evidence

    def gather(*args):
        number, conditions = ids_of[id(args[2])], args[2]

        def text_evidence(query, doc_ids, searcher, k, *rest):
            new = QUERIES[name](query, conditions, number) if name else ""
            if how in ("바꿈", "섞음") and new:
                return original(query, doc_ids, Swapped(searcher, new, how == "섞음"), k, *rest)
            out = original(query, doc_ids, searcher, k, *rest)
            have = {e["chunk_id"] for e in out}
            for d in doc_ids if count and new and len(doc_ids) <= 2 else ():
                found = [(s, c) for s, c in searcher.search(new, DEPTH, [d]) if c["chunk_id"] not in have][:count]
                have |= {c["chunk_id"] for _, c in found}
                out += [{"doc_id": c["doc_id"], "pages": c["pages"], "table": "", "chunk_id": c["chunk_id"], "score": s, "text": conversation.passage(c)} for s, c in found]
            return out
        conversation.text_evidence = text_evidence
        try:
            return gather_original(*args)
        finally:
            conversation.text_evidence = original
    gather_original = conversation.gather
    return gather


def measure(which, out):
    if which == "again":
        base.saved_conditions = lambda _: again_conditions()
    catalog, searcher = Catalog(as_of=base.AS_OF, hide=base.held_out()), Searcher.load()
    plain, kept = searcher.search, {}

    def search(question, k=10, doc_ids=None, method="hybrid"):          # 방법마다 같은 찾기를 되풀이하므로 한 번만 한다
        key = (question, k, tuple(doc_ids or ()), method)
        if key not in kept:
            kept[key] = plain(question, k, doc_ids, method)
        return kept[key]
    searcher.search = search
    rows, _ = base.turns(which, catalog, searcher)
    neighbors, ids_of = base.joined(searcher.bm25.chunks), {id(args[2]): q["id"] for _, q, args in rows}
    found = {}
    for way in WAYS:
        graded = base.grade(rows, gather_with(*way, ids_of), neighbors)
        found[" · ".join(str(x) for x in way if x)] = {"whole": {r[1]: all(r[2]) for r in graded}, "evidence": sum(sum(r[2]) for r in graded), "letters": [r[3] for r in graded]}
    Path(out).write_text(json.dumps(found, ensure_ascii=False), encoding="utf-8")


def total(paths):
    sets = [json.loads(Path(p).read_text(encoding="utf-8")) for p in paths]
    print("이미 본 문항이다. 답이 맞는지가 아니라 정답 근거가 LLM에 넘어가는지만 센다.\n\n| 방법 | 묶음마다 모두 넘어감 | 합 | 넘어간 근거 | 글자(중앙값) | 좋아짐 | 빠짐 |\n|---|---:|---:|---:|---:|---|---|")
    for way in sets[0]:
        now = [s[way]["whole"] for s in sets]
        before = {i: ok for s in sets for i, ok in s["지금"]["whole"].items()}
        after = {i: ok for s in now for i, ok in s.items()}
        names = lambda want: ", ".join(f"`{i}`" for i in after if after[i] is want and before[i] is not want)
        print(f"| {way} | {', '.join(f'{sum(s.values())}/{len(s)}' for s in now)} | {sum(after.values())}/{len(after)} | {sum(s[way]['evidence'] for s in sets)} | {statistics.median(n for s in sets for n in s[way]['letters']):,.0f} | {names(True)} | {names(False)} |")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    total(sys.argv[2:]) if sys.argv[1] == "sum" else measure(sys.argv[1], sys.argv[2])
