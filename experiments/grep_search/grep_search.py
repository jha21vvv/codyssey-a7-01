"""grep 검색과 앞뒤 이어 읽기를 지금의 검색과 견준다. LLM을 부르지 않는다. 규칙은 rules.md에 있다.

    python experiments/grep_search/grep_search.py dev       # 개발 112문항. 방법을 고른다 → dev.jsonl
    python experiments/grep_search/grep_search.py confirm   # 고른 것만 나머지 113문항에서 → confirm.jsonl
    python experiments/grep_search/grep_search.py report    # 저장한 결과를 표로 → report.md
"""
import argparse
import hashlib
import importlib.util
import json
import os
import re
import statistics
import sys
from math import comb
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
os.environ["NOTICE_RAG_OPEN_HELD_OUT"] = "1"  # 최종 문항의 공고도 연다. 최종 평가는 끝났다
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "eval")]
spec = importlib.util.spec_from_file_location("find_more", ROOT / "experiments/retry/find_more.py")
find_more = importlib.util.module_from_spec(spec)
spec.loader.exec_module(find_more)
from notice_rag import conversation  # noqa: E402
from notice_rag.retry import HEADINGS, words_of  # noqa: E402
from preprocessing.chunking import passage  # noqa: E402

CONFIRM = ("final", "fresh", "unseen")
EXPLICIT = {"일정", "제출 서류", "신청 방법", "공급 위치"}  # 자리가 분명한 항목
COMMON = 0.2  # 그 공고의 청크 가운데 이보다 많이 나오는 말은 버린다
JOSA = re.compile(r"(?:에서는|에서도|으로는|까지는|부터는|이라도|에서|으로|까지|부터|에게|한테|이나|라도|처럼|보다|마다|은|는|이|가|을|를|에|의|도|로|와|과|만|요)$")
squeeze = lambda text: re.sub(r"\s+", "", text)
KINDS = ("공고문의 말", "둘 다", "질문의 말")  # 찾은 수가 같을 때 고르는 순서


# ── grep ────────────────────────────────────────────────────────────────
def question_words(question):
    """질문의 말: 조사를 뗀 두 글자 이상의 한글 낱말과 숫자가 붙은 말."""
    out = []
    for token in re.findall(r"[가-힣A-Za-z0-9]+", question):
        bare = JOSA.sub("", token)
        out.append(bare if len(bare) >= 2 else token)
    return list(dict.fromkeys(w for w in out if len(w) >= 2))


def notice_words(question, asked):
    """공고문의 말: 지금 코드가 질문을 바꾼 말과 물은 항목의 절 제목."""
    return list(dict.fromkeys(w for text in words_of(question) + [HEADINGS.get(a, "") for a in asked] for w in text.split()))


def patterns(kind, question, asked):
    ours, theirs = question_words(question), notice_words(question, asked)
    return {"질문의 말": ours, "공고문의 말": theirs, "둘 다": list(dict.fromkeys(theirs + ours))}[kind]


class Grep:
    """공고 하나 안에서 글자가 그대로 있는 청크를 찾는다. 점수를 매기지 않고 맞은 말의 가짓수로만 줄 세운다."""

    def __init__(self, chunks):
        self.docs = {}
        for c in chunks:
            self.docs.setdefault(c["doc_id"], []).append((c, squeeze(" ".join(c["section_path"])), squeeze(c["text_raw"])))

    def search(self, words, doc_id, k):
        kept = self.docs[doc_id]
        hits = {w: {i for i, (_, title, text) in enumerate(kept) if w in title or w in text} for w in dict.fromkeys(map(squeeze, words))}
        hits = {w: rows for w, rows in hits.items() if rows}
        rare = {w: rows for w, rows in hits.items() if len(rows) <= COMMON * len(kept)}
        if hits and not rare:
            word = min(hits, key=lambda w: len(hits[w]))
            rare = {word: hits[word]}
        found = set().union(*rare.values(), set())
        order = sorted(found, key=lambda i: (-sum(i in rows for rows in rare.values()), -sum(w in kept[i][1] for w in rare), i))
        return [(0.0, kept[i][0]) for i in order[:k]]


# ── 글을 찾는 법 ─────────────────────────────────────────────────────────
NOW = {"first": (10, 7), "read": (2, 1), "before": 0, "after": 1, "helpers": True, "grep": 0, "only": ""}
WAYS = {
    "지금": {},
    "grep만": {"only": "always"},
    "grep으로 바꿈": {"helpers": False, "grep": 4},
    "grep을 더함": {"grep": 2},
    "갈래": {"only": "explicit"},
    "이어 읽기 없음": {"read": (0, 0), "after": 0},
    "앞뒤 1": {"before": 1},
    "뒤 2": {"after": 2},
    "앞뒤 2": {"before": 2, "after": 2},
    "앞뒤 1, 넓게": {"read": (5, 3), "before": 1},
    "앞뒤 1, 같은 양": {"first": (7, 5), "read": (4, 2), "before": 1},
}
GREPS, READS = ("grep만", "grep으로 바꿈", "grep을 더함", "갈래"), ("이어 읽기 없음", "앞뒤 1", "뒤 2", "앞뒤 2", "앞뒤 1, 넓게", "앞뒤 1, 같은 양")


class Finder:
    def __init__(self, searcher):
        self.searcher, self.grep, self.kind = searcher, Grep(searcher.bm25.chunks), KINDS[0]
        self.place = {}
        for d, kept in self.grep.docs.items():
            for i, (c, *_) in enumerate(kept):
                self.place[c["chunk_id"]] = (d, i)

    def near(self, chunk, before, after):
        d, i = self.place[chunk["chunk_id"]]
        kept = self.grep.docs[d]
        return [kept[j][0] for j in (*range(i - 1, i - 1 - before, -1), *range(i + 1, i + 1 + after)) if 0 <= j < len(kept)]

    def texts(self, way, call):
        """→ 넘길 글. 공고마다 찾아 번갈아 담고, 공고가 셋부터는 둘일 때의 수를 나눠 쓴다(conversation.text_evidence와 같다)."""
        s, query, ids, table = {**NOW, **WAYS[way]}, call["query"], call["doc_ids"], call["table"]
        words = patterns(self.kind, query, call["asked"])
        k, read = s["first"][table], s["read"][table]
        share = len(ids) <= 2  # 드문 말은 공고가 둘까지만 찾는다
        size = k + read * (s["before"] + s["after"]) + (3 + share) * s["helpers"] + s["grep"]
        if s["only"] == "always" or s["only"] == "explicit" and call["explicit"]:
            groups = [[[f] for f in self.grep.search(words, d, size)] for d in ids]
        else:
            groups = [self.one(s, d, k, read, query, words, call["reworded"], share) for d in ids]
        found = {}
        for rank in range(max(map(len, groups), default=0)):
            for one in groups:
                for score, c in one[rank] if rank < len(one) else ():
                    found.setdefault(c["chunk_id"], c)
        return [{"doc_id": c["doc_id"], "chunk_id": c["chunk_id"], "text": passage(c)} for c in list(found.values())[: size * min(len(ids), 2)]]

    def one(self, s, d, k, read, query, words, reworded, share):
        groups = [[f] for f in self.searcher.search(query, k, [d])]
        have = {group[0][1]["chunk_id"] for group in groups}

        def fresh(found, limit):
            new = [(score, c) for score, c in found if c["chunk_id"] not in have][:limit]
            have.update(c["chunk_id"] for _, c in new)
            return new

        for group in groups[:read]:
            group += fresh([(0.0, c) for c in self.near(group[0][1], s["before"], s["after"])], None)
        if s["helpers"]:  # 지금 코드의 보조 셋(conversation.widen)과 같은 순서다
            by_word = lambda text, n: self.searcher.search(text, n, [d], "bm25")
            groups += [[f] for f in fresh(by_word(reworded, conversation.DEPTH) if reworded else [], 2)]
            groups += [[f] for f in fresh(by_word(query, 1), 1)]
            for phrase in self.searcher.rare(words_of(query), d) if share else ():
                if new := fresh(by_word(phrase, 3), 1):
                    groups.append(new)
                    break
        return groups + [[f] for f in fresh(self.grep.search(words, d, 1000) if s["grep"] else [], s["grep"])]


# ── 세기 ────────────────────────────────────────────────────────────────
def useful(given, question, neighbors, must):
    """넘긴 것마다 정답 근거를 하나라도 담았는지. 두 글에 걸친 인용문이면 둘 다 담은 것이다."""
    out = [any(find_more.covered(e, [g], neighbors, must) for e in question["evidence"]) for g in given]
    where = {g["chunk_id"]: i for i, g in enumerate(given) if g.get("chunk_id")}
    for e in question["evidence"]:
        quote = find_more.norm(e["quote"])
        pairs = neighbors.get(e["doc_id"], ()) if "file" not in e else ()
        if any(len(ids) == 1 and quote in text and ids[0] in where for ids, text in pairs):
            continue
        for ids, text in pairs:
            if len(ids) == 2 and set(ids) <= set(where) and quote in text:
                for i in ids:
                    out[where[i]] = True
    return out


def grade(given, question, neighbors):
    must = "\n".join(question["must_include"])
    hit = [find_more.covered(e, given, neighbors, must) for e in question["evidence"]]
    good = useful(given, question, neighbors, must)
    return {"whole": all(hit), "exact": all(find_more.covered(e, given, neighbors, must, "글") for e in question["evidence"]), "hit": sum(hit), "of": len(hit),
            "precision": round(sum(good) / len(good), 4) if good else 0.0, "items": len(given), "chars": sum(len(g["text"]) for g in given)}


def load():
    from notice_rag.search import Searcher
    searcher = Searcher.load()
    return searcher, find_more.Catalog(as_of=find_more.AS_OF, hide=find_more.held_out()), find_more.joined(searcher.bm25.chunks)


def calls(which, catalog, searcher):
    """문항마다 지금의 gather를 한 번 돌려 표와, 글을 찾을 때 받은 것을 붙잡는다."""
    rows, _ = find_more.turns(which, catalog, searcher)
    original, out = conversation.text_evidence, []
    for name, q, args in rows:
        caught = {}

        def catch(query, doc_ids, _searcher, k, reworded="", *_):
            caught.update(query=query, doc_ids=list(doc_ids), table=k == conversation.WITH_TABLE, reworded=reworded)
            return []

        conversation.text_evidence = catch
        try:
            tables = conversation.gather(*args)
            conversation.text_evidence = original
            now = conversation.gather(*args)
        finally:
            conversation.text_evidence = original
        asked = args[2]["asked"]
        topics = set(asked) - {conversation.COMPARING}
        caught.update(asked=asked, explicit=bool(topics) and topics <= EXPLICIT)
        out.append((name, q, tables, caught, [e.get("chunk_id") for e in now if e.get("chunk_id")]))
    return out


def run(which, ways, finder, catalog, neighbors, write):
    for name, q, tables, call, now in calls(which, catalog, finder.searcher):
        same = [g["chunk_id"] for g in finder.texts("지금", call)]
        if same != now:
            raise SystemExit(f"{q['id']}: `지금`이 서비스의 코드와 다른 글을 넘긴다\n{same}\n{now}")
        base = {"id": q["id"], "set": name, "explicit": call["explicit"], "docs": len(call["doc_ids"])}
        for k in (5, 10):
            for method in ("벡터", "BM25", "합친 것", *KINDS):
                given = []
                for d in call["doc_ids"]:
                    found = finder.grep.search(patterns(method, call["query"], call["asked"]), d, k) if method in KINDS else finder.searcher.search(call["query"], k, [d], {"벡터": "vector", "BM25": "bm25", "합친 것": "hybrid"}[method])
                    given += [{"doc_id": d, "chunk_id": c["chunk_id"], "text": passage(c)} for _, c in found]
                write({**base, "part": "찾는 법", "way": method, "k": k, **grade(given, q, neighbors)})
        for way in ways:
            texts = finder.texts(way, call)
            write({**base, "part": "넘기는 근거", "way": way, **grade(tables + texts, q, neighbors), "chunks": [t["chunk_id"] for t in texts]})


def read(name):
    return [json.loads(line) for line in open(HERE / name, encoding="utf-8")]


def best_kind(rows):
    count = lambda kind: sum(r["whole"] for r in rows if r["part"] == "찾는 법" and r["way"] == kind and r["k"] == 10)
    return max(KINDS, key=lambda kind: (count(kind), -KINDS.index(kind)))


def best_way(rows, names):
    """rules.md의 고르는 법 1번."""
    of = lambda way: [r for r in rows if r["part"] == "넘기는 근거" and r["way"] == way]
    size = {w: statistics.median(r["chars"] for r in of(w)) for w in (*names, "지금")}
    able = [w for w in names if size[w] <= 1.2 * size["지금"]]
    whole = {w: sum(r["whole"] for r in of(w)) for w in able}
    return min((w for w in able if whole[w] >= max(whole.values()) - 2), key=lambda w: (size[w], -whole[w]))


def both(grep_way, read_way):
    WAYS["함께"] = {**WAYS[read_way], **WAYS[grep_way]}


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("step", choices=("dev", "confirm", "report"))
    step = parser.parse_args().step
    sys.stdout.reconfigure(encoding="utf-8")
    if step == "report":
        return report()
    rules = hashlib.sha256((HERE / "rules.md").read_bytes().replace(b"\r\n", b"\n")).hexdigest()[:16]
    searcher, catalog, neighbors = load()
    finder, rows = Finder(searcher), []
    if step == "dev":
        # 찾을 말을 먼저 고르고, 그것으로 방법을 견준다
        run("dev", (), finder, catalog, neighbors, rows.append)
        finder.kind, first = best_kind(rows), rows[:]
        rows.clear()
        run("dev", tuple(WAYS), finder, catalog, neighbors, rows.append)
        assert [r for r in rows if r["part"] == "찾는 법"] == first
        picked = {"kind": finder.kind, "grep": best_way(rows, GREPS), "read": best_way(rows, READS)}
        both(picked["grep"], picked["read"])
        run("dev", ("함께",), finder, catalog, neighbors, lambda r: rows.append(r) if r["part"] == "넘기는 근거" else None)
    else:
        picked = read("dev.jsonl")[0]["picked"]
        if (HERE / "confirm.jsonl").exists():
            raise SystemExit("확인은 한 번만 한다. confirm.jsonl이 이미 있다")
        finder.kind = picked["kind"]
        both(picked["grep"], picked["read"])
        for which in CONFIRM:
            run(which, ("지금", picked["grep"], picked["read"], "함께"), finder, catalog, neighbors, rows.append)
    with open(HERE / f"{step}.jsonl", "w", encoding="utf-8", newline="\n") as f:
        for r in ({"rules": rules, "picked": picked}, *rows):
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    print(picked)


# ── 표 ─────────────────────────────────────────────────────────────────
def mcnemar(better, worse):
    n = better + worse
    return min(1.0, 2 * sum(comb(n, i) for i in range(min(better, worse) + 1)) / 2**n) if n else 1.0


def table(rows):
    of = lambda way: {r["id"]: r for r in rows if r["part"] == "넘기는 근거" and r["way"] == way}
    now, out = of("지금"), ["| 글을 찾는 법 | 근거가 모두 넘어감 | 좋아짐 / 나빠짐 | p | 그대로 있는 것만 | 정밀도 | 넘긴 것 | 글자(중앙값) |", "|---|---:|---:|---:|---:|---:|---:|---:|"]
    for way in dict.fromkeys(r["way"] for r in rows if r["part"] == "넘기는 근거"):
        mine = of(way)
        up, down = sum(mine[i]["whole"] and not now[i]["whole"] for i in now), sum(now[i]["whole"] and not mine[i]["whole"] for i in now)
        mean = lambda key: statistics.mean(r[key] for r in mine.values())
        out.append(f"| {way} | {sum(r['whole'] for r in mine.values())}/{len(mine)} | {f'{up} / {down}' if way != '지금' else ''} | {f'{mcnemar(up, down):.2f}' if way != '지금' else ''} | {sum(r['exact'] for r in mine.values())} | {mean('precision'):.1%} | {mean('items'):.1f} | {statistics.median(r['chars'] for r in mine.values()):,.0f} |")
    return out


def plain(rows):
    some = [r for r in rows if r["part"] == "찾는 법"]
    parts = (("모두", lambda r: True), ("자리가 분명함", lambda r: r["explicit"]), ("나머지", lambda r: not r["explicit"]))
    size = {name: len({r["id"] for r in some if f(r)}) for name, f in parts}
    out = ["| 찾는 법 | " + " | ".join(f"{name} ({size[name]}), 5개 / 10개" for name, _ in parts) + " |", "|---|---:|---:|---:|"]
    for way in dict.fromkeys(r["way"] for r in some):
        cells = [" / ".join(str(sum(r["whole"] for r in some if r["way"] == way and r["k"] == k and f(r))) for k in (5, 10)) for _, f in parts]
        out.append(f"| {'grep: ' if way in KINDS else ''}{way} | " + " | ".join(cells) + " |")
    return out


def report():
    (head, *dev), lines = read("dev.jsonl"), []
    lines += ["# 낸 그대로", "", f"규칙의 해시 `{head['rules']}`. 고른 것: {json.dumps(head['picked'], ensure_ascii=False)}", "", "## 개발 112문항: 찾는 법만", "", *plain(dev), "", "## 개발 112문항: 서비스가 넘기는 근거", "", *table(dev)]
    if (HERE / "confirm.jsonl").exists():
        _, *confirm = read("confirm.jsonl")
        ways = {r["way"] for r in confirm if r["part"] == "넘기는 근거"}
        lines += ["", "## 확인 113문항: 찾는 법만", "", *plain(confirm), "", "## 확인 113문항: 서비스가 넘기는 근거", "", *table(confirm), "", "## 모두 225문항", "", *table([r for r in dev + confirm if r["part"] != "넘기는 근거" or r["way"] in ways]), "", "## 달라진 문항", ""]
        for way in ways - {"지금"}:
            now, mine = ({r["id"]: r["whole"] for r in dev + confirm if r["part"] == "넘기는 근거" and r["way"] == w} for w in ("지금", way))
            lines.append(f"- {way}: 좋아짐 {', '.join(i for i in now if mine[i] and not now[i]) or '없음'} / 나빠짐 {', '.join(i for i in now if now[i] and not mine[i]) or '없음'}")
    text = "\n".join(lines) + "\n"
    (HERE / "report.md").write_text(text, encoding="utf-8", newline="\n")
    print(text)


if __name__ == "__main__":
    main()
