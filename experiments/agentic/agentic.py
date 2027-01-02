"""LLM이 도구를 골라 근거를 더 찾는 방식을 저장된 지금 방식의 답과 견준다. 규칙은 rules.md, LLM에 주는 절차는 SKILL.md다.

    python experiments/agentic/agentic.py dry                 # LLM 없이 도구와 지시문을 본다
    python experiments/agentic/agentic.py ask agent --first 2 # 앞의 두 문항. LLM을 부른다 → answers_agent.jsonl, calls.jsonl
    python experiments/agentic/agentic.py ask agent           # 나머지. 받은 문항은 다시 부르지 않는다
    python experiments/agentic/agentic.py ask scored          # 점수를 붙임. 규칙은 rules_scored.md
    python experiments/agentic/agentic.py make 저장소_밖의_폴더  # 가린 채점지. compare와 join은 최종 평가의 것과 같다
    python experiments/agentic/agentic.py report              # → report.md

make, compare, join, report에 --scored를 붙이면 지금과 점수를 붙임만 견준다 → judged_scored.jsonl, report_scored.md

키와 주소는 환경 변수 ANTHROPIC_API_KEY, ANTHROPIC_BASE_URL에서 읽는다. 조건 뽑기는 저장된 것만 쓰고 부르지 않는다.
"""
import argparse
import hashlib
import importlib.util
import json
import statistics
import sys
import time
from pathlib import Path
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
ARGV, sys.argv = sys.argv, sys.argv[:1]
spec = importlib.util.spec_from_file_location("grep_search", ROOT / "experiments/grep_search/grep_search.py")
base = importlib.util.module_from_spec(spec)
spec.loader.exec_module(base)
sys.path.insert(0, str(ROOT / "experiments/final"))
import grade  # noqa: E402
import run  # noqa: E402
from notice_rag import conversation  # noqa: E402
from notice_rag.answering import MODEL, answered_by, make_client  # noqa: E402

LAST = ROOT / "experiments/last"
CAP, RESERVE = {"agent": 650_000, "scored": 270_000}, {"agent": 40_000, "scored": 20_000}          # scored의 상한은 새로 쓰는 것만 센다
COUNT, START, ROUNDS, CALLS_EACH, TEXTS = 20, 4, 3, 3, 10
TOPICS = ("일정", "보증금과 임대료", "공급 호수", "공급 위치", "소득·자산 기준과 계산")
PAIR, TAG = ("now", "agent"), ""          # 견주는 두 방법과 판정 파일의 꼬리말. --scored가 바꾼다
ARMS = {"now": "지금", "agent": "도구를 고름", "scored": "점수를 붙임"}
CALL = {"tool": {"type": "string", "enum": ["grep", "search", "read", "table"]}, "notice": {"type": "string"}, "words": {"type": "array", "items": {"type": "string"}}, "query": {"type": "string"},
        "id": {"type": "string"}, "before": {"type": "integer"}, "after": {"type": "integer"}, "topic": {"type": "string", "enum": ["", *TOPICS]}}
SCHEMA = {"type": "object", "properties": {"check": {"type": "string"}, "done": {"type": "boolean"}, "calls": {"type": "array", "items": {"type": "object", "properties": CALL, "required": list(CALL), "additionalProperties": False}}}, "required": ["check", "done", "calls"], "additionalProperties": False}
CHOOSE = {"max_tokens": 1500, "output_config": {"format": {"type": "json_schema", "schema": SCHEMA}}}
ASK = """{skill}

## 질문
{question}
사용자가 한 말: {said}

## 파악한 조건
{conditions}

## 찾을 공고
{notices}

## 지금까지 모은 근거
{evidence}

## 지금까지 해 본 것
{history}

## 할 일
check에 물은 것을 하나씩 적고, 그 답이 어느 글에 있는지나 없는지를 네 줄 안으로 적는다.
모두 있으면 done을 참으로 하고 calls를 비운다. 모자라면 done을 거짓으로 하고 calls에 도구를 {each}개까지 적는다. 쓰지 않는 칸은 빈 글, 빈 목록, 0으로 둔다. notice에는 공고 번호를 적는다. 앞으로 {left}번 더 찾을 수 있다."""
SCORED = "\n\n근거의 `검색 점수`는 질문과 가까운 정도를 코드가 잰 것이다. 높을수록 가깝지만 답이 들어 있다는 뜻은 아니다. 점수가 없는 근거는 표에서 조건으로 찾았거나, 앞뒤 글을 잇거나 다른 말로 찾아 더한 것이다."


def questions():
    """rules.md의 20문항. 추리는 조건은 dry가 다시 확인한다."""
    chosen = json.loads((HERE / "questions.json").read_text(encoding="utf-8"))
    items = {q["id"]: q for q in run.read(ROOT / "eval/last_questions.jsonl")}
    return [items[i] for i in chosen]


class Stop(Exception):
    """규칙에 따라 모두 멈춘다."""


class Client:
    """저장된 조건 뽑기는 그대로 돌려주고, 답과 도구 고르기만 부른다. 부른 것은 바로 남긴다."""

    def __init__(self, live=None, stored_only=False):
        self.messages, self.live, self.stored_only = self, live, stored_only
        self.old = {r["key"]: r for r in run.read(LAST / "calls.jsonl")}
        self.mine, self.now = {r["key"]: r for r in run.read(HERE / "calls.jsonl")}, []
        self.spent = sum(r["input_tokens"] + r["output_tokens"] for r in self.mine.values())

    def create(self, model, messages, **settings):
        key = run.key_of(model, settings, messages)
        kind = "고르기" if settings == CHOOSE else "답" if settings == conversation.ANSWER else "뽑기"
        row = self.old.get(key) if kind == "뽑기" or self.stored_only else self.mine.get(key)
        if row is None:
            if kind == "뽑기" or self.live is None:
                raise Stop(f"저장된 것이 없다: {kind}")
            began = time.perf_counter()
            m = self.live.messages.create(model=model, messages=messages, **settings)
            row = {"key": key, "kind": kind, "model": answered_by(model, m), "stop": m.stop_reason, "text": "".join(b.text for b in m.content if b.type == "text"), "input_tokens": m.usage.input_tokens, "output_tokens": m.usage.output_tokens, "seconds": round(time.perf_counter() - began, 2)}
            run.append(HERE / "calls.jsonl", row)
            self.mine[key], self.spent = row, self.spent + row["input_tokens"] + row["output_tokens"]
        self.now.append({k: row[k] for k in ("key", "input_tokens", "output_tokens", "seconds")} | {"kind": kind})
        return SimpleNamespace(model=row["model"], stop_reason=row["stop"], content=[SimpleNamespace(type="text", text=row["text"])], usage=SimpleNamespace(input_tokens=row["input_tokens"], output_tokens=row["output_tokens"]))


# ── 도구 ────────────────────────────────────────────────────────────────
class Tools:
    """한 문항에서 모은 근거와 도구 넷."""

    def __init__(self, finder, call, rest):
        self.finder, self.ids, self.rest = finder, call["doc_ids"], rest
        self.tables, self.texts, self.history = [], [], []

    def add(self, chunks, limit=99):
        """새 글만 자리가 남은 만큼 더한다 → (더한 번호, 자리가 없어 못 더한 수)"""
        have = {t["chunk_id"] for t in self.texts}
        new = [c for c in chunks if c["chunk_id"] not in have][:limit]
        kept = new[: max(0, TEXTS - len(self.texts))]
        names = self.rest["catalog"].notices
        self.texts += [{"doc_id": c["doc_id"], "pages": c["pages"], "table": "", "chunk_id": c["chunk_id"], "score": 0.0, "text": base.passage(c), "name": names[c["doc_id"]].name} for c in kept]
        return [c["chunk_id"] for c in kept], len(new) - len(kept)

    def say(self, done, added, extra=""):
        new, full = added
        self.history.append(f"- {done} → " + (f"{', '.join(new)}를 더함" if new else "새로 더한 글이 없음") + (f", 자리가 없어 {full}개는 더하지 못함" if full else "") + extra)

    def use(self, c):
        docs = [c["notice"]] if c["notice"] in self.ids else self.ids
        if c["tool"] == "grep":
            words = [w for w in c["words"] if w.strip()][:4]
            hits = [x for d in docs for _, x in self.finder.grep_plain(words, d)]
            if len(docs) > 1:
                hits.sort(key=lambda x: -sum(base.squeeze(w) in base.squeeze(x["text_raw"]) for w in words))
            added = self.add(hits[:2])
            others = [f"\n  - {x['chunk_id']} ({' > '.join(x['section_path'][-2:])}): …{self.finder.around(x, words)}…" for x in hits[2:8]]
            self.say(f"grep {words} ({', '.join(docs)}): {len(hits)}곳", added, "".join(others))
        elif c["tool"] == "search":
            found = [x for d in docs for _, x in self.finder.searcher.search(c["query"], 6, [d])] if c["query"].strip() else []
            self.say(f"search `{c['query']}` ({', '.join(docs)})", self.add(found, 3))
        elif c["tool"] == "read":
            if c["id"] not in self.finder.place or self.finder.place[c["id"]][0] not in self.ids:
                return self.history.append(f"- read {c['id']} → 그런 글이 없음")
            d, i = self.finder.place[c["id"]]
            near = range(i - min(max(c["before"], 0), 2), i + min(max(c["after"], 0), 2) + 1)
            kept = self.finder.grep.docs[d]
            self.say(f"read {c['id']} 앞 {c['before']} 뒤 {c['after']}", self.add([kept[j][0] for j in near if 0 <= j < len(kept)]))
        else:
            rows = self.rest["table"](c["topic"]) if c["topic"] else []
            new = [r for r in rows if r["doc_id"] in docs and r["text"] not in {t["text"] for t in self.tables}]
            self.tables = [t for t in self.tables if not any((t["doc_id"], t["table"]) == (r["doc_id"], r["table"]) and t["text"] in r["text"] for r in new)] + new
            self.history.append(f"- table `{c['topic']}` → " + (f"표의 묶음 {len(new)}개를 더함" if new else "새로 더한 줄이 없음"))

    def evidence(self):
        return self.tables + self.texts


class Finder(base.Finder):
    def grep_plain(self, words, d):
        """낱말을 거르지 않는다. 무엇이 흔한지는 LLM이 결과의 수를 보고 안다."""
        flat = [base.squeeze(w) for w in words]
        rows = [(sum(w in title or w in text for w in flat), i, c) for i, (c, title, text) in enumerate(self.grep.docs[d])]
        return [(0.0, c) for n, i, c in sorted((r for r in rows if r[0]), key=lambda r: (-r[0], r[1]))]

    @staticmethod
    def around(chunk, words):
        text = " ".join(chunk["text_raw"].split())
        at = next((p for w in words if (p := text.find(w)) >= 0), 0)
        return text[max(0, at - 40) : at + 80]


def gather_with(client, finder, trace):
    """conversation.gather 자리에 넣을 함수. 답을 쓰는 단계는 그대로다."""
    original = conversation.gather

    def gather(text, question, conditions, decision, catalog, searcher, hide):
        caught, keep = {}, conversation.text_evidence
        conversation.text_evidence = lambda query, ids, *_: caught.update(doc_ids=list(ids)) or []
        try:
            tables = original(text, question, conditions, decision, catalog, searcher, hide)
        finally:
            conversation.text_evidence = keep

        def table(topic):
            asked = {**conditions, "asked": [topic]}
            rows = conversation.table_evidence(f"{question}\n{text}", asked, decision, catalog, hide)
            conversation.add_steps(rows, [topic], caught["doc_ids"], catalog)
            return [r for r in rows if r["found"]]

        tools = Tools(finder, caught, {"catalog": catalog, "table": table})
        tools.tables = tables
        groups = [searcher.search(question, START, [d]) for d in caught["doc_ids"]]
        tools.add([g[i][1] for i in range(START) for g in groups if i < len(g)], START if len(groups) < 2 else 2 * START - 2)
        for turn in range(ROUNDS):
            prompt = ASK.format(skill=(HERE / "SKILL.md").read_text(encoding="utf-8").strip(), question=question, said=text, conditions=conversation.describe(conditions, decision, catalog, ()),
                                notices="\n".join(f"- {d}: {catalog.notices[d].name}" for d in caught["doc_ids"]), evidence="\n\n".join(f"[{e.get('chunk_id') or '표: ' + e['table']}] 공고 {e['doc_id']} · {', '.join(map(str, e['pages']))}쪽\n{e['text']}" for e in tools.evidence()) or "없다.",
                                history="\n".join(tools.history) or "아직 없다.", each=CALLS_EACH, left=ROUNDS - turn)
            if client is None:
                trace.update(prompt=prompt, tools=tools)
                break
            m = client.create(model=MODEL, messages=[{"role": "user", "content": prompt}], **CHOOSE)
            if m.stop_reason != "end_turn":
                raise Stop(f"도구를 고르는 답이 끝나지 않음: {m.stop_reason}")
            said = json.loads(m.content[0].text)
            trace.setdefault("turns", []).append(said)
            if said["done"] or not said["calls"]:
                break
            for c in said["calls"][:CALLS_EACH]:
                tools.use(c)
        trace["history"] = tools.history
        return tools.evidence()

    return gather


# ── 답 받기 ─────────────────────────────────────────────────────────────
def scores_of(searcher, question, docs):
    return {c["chunk_id"]: s for d in docs for s, c in searcher.search(question, 1000, [d])}


def take(item, arm, client, tools, finder):
    """→ 답의 기록. arm이 now면 저장된 답을 재생한다."""
    gather, build, trace, seen = conversation.gather, conversation.build_prompt, {}, {}
    client.now, began = [], time.perf_counter()

    def watch(text, question, conditions, decision, evidence, *rest):
        seen["evidence"] = evidence
        if arm != "scored":
            return build(text, question, conditions, decision, evidence, *rest)
        points = scores_of(finder.searcher, question, {e["doc_id"] for e in evidence})
        shown = [e if e["table"] else {**e, "name": f"{e['name']} · 검색 점수 {format(points[e['chunk_id']], '.4f') if e['chunk_id'] in points else '없음'}"} for e in evidence]
        return build(text, question, conditions, decision, shown, *rest) + SCORED

    try:
        conversation.build_prompt = watch
        if arm == "agent":
            conversation.gather = gather_with(client, finder, trace)
        reply = conversation.take_turn(item["question"], client=client, **tools)
    finally:
        conversation.gather, conversation.build_prompt = gather, build
    heard = sum(c["seconds"] for c in client.now if c["kind"] == "뽑기")
    return {"id": item["id"], "group": item["group"], "method": arm, "question": item["question"], "action": reply.action, "text": reply.text, "ask": reply.ask, "sources": reply.sources, "warnings": reply.warnings, "blocked": reply.log.get("blocked", []),
            "evidence": [{k: e.get(k) for k in ("doc_id", "pages", "table", "chunk_id", "text")} for e in seen.get("evidence", [])], "trace": {k: v for k, v in trace.items() if k in ("turns", "history")},
            "calls": client.now, "seconds": round(time.perf_counter() - began + heard, 2)}


def load():
    searcher = run.load_searcher()
    return Finder(searcher), {"catalog": run.Catalog(as_of=run.AS_OF), "searcher": searcher, "hide": frozenset()}


def dry():
    """문항을 추리는 조건을 다시 보고(questions.json이 없으면 만든다), 도구를 LLM 없이 써 본다."""
    finder, tools = load()
    client, old, good = Client(stored_only=True), {r["id"]: r for r in run.read(LAST / "answers_now.jsonl")}, []
    for q in run.read(ROOT / "eval/last_questions.jsonl"):
        try:
            row = take(q, "now", client, tools, finder)
        except Stop:
            continue
        if row["text"] == old[q["id"]]["text"] and row["evidence"] and q["group"] != "C":
            good.append(q["id"])
            row |= {"seconds": old[q["id"]]["seconds"]}
            rows = globals().setdefault("_rows", {})
            rows[q["id"]] = row
    chosen = sorted(good, key=lambda i: hashlib.sha256(i.encode()).hexdigest())[:COUNT]
    path = HERE / "questions.json"
    if path.exists():
        assert json.loads(path.read_text(encoding="utf-8")) == chosen
    path.write_text(json.dumps(chosen) + "\n", encoding="utf-8", newline="\n")
    run.write(HERE / "answers_now.jsonl", [_rows[i] for i in chosen])  # noqa: F821
    print(f"추린 것 {len(good)}개, 쓰는 것 {chosen}")
    return finder, tools, client


def try_tools():
    finder, tools, client = dry()
    sizes = []
    for q in questions():
        trace = {}
        gather = conversation.gather
        conversation.gather = gather_with(None, finder, trace)
        try:
            conversation.take_turn(q["question"], client=client, **tools)
        except Stop:
            pass
        finally:
            conversation.gather = gather
        t, sizes = trace["tools"], [*sizes, len(trace["prompt"])]
        blank = {"notice": "", "words": [], "query": "", "id": "", "before": 0, "after": 0, "topic": ""}
        first = t.texts[0]["chunk_id"]
        for c in ({"tool": "grep", "words": ["문의", "콜센터"]}, {"tool": "read", "id": first, "before": 1, "after": 1}, {"tool": "read", "id": "없는 번호"}, {"tool": "search", "query": "당첨자 발표"}, {"tool": "table", "topic": "일정"}, {"tool": "table", "topic": "소득·자산 기준과 계산"}):
            t.use({**blank, **c})
        assert len(t.texts) <= TEXTS and len({x["chunk_id"] for x in t.texts}) == len(t.texts)
        if q["id"] == questions()[0]["id"]:
            print(trace["prompt"][-3500:], "\n-----\n", "\n".join(t.history))
    print("첫 지시문의 글자:", sorted(sizes))


def ask(arm, first):
    done = {r["id"] for r in run.read(HERE / f"answers_{arm}.jsonl")}
    client = Client(make_client())
    mine = {c["key"] for r in run.read(HERE / "answers_agent.jsonl") for c in r["calls"]} if arm == "scored" else set()
    before = sum(c["input_tokens"] + c["output_tokens"] for c in client.mine.values() if c["key"] in mine)
    finder, tools = load()
    for q in questions()[:first]:
        if q["id"] in done:
            continue
        if client.spent - before + RESERVE[arm] > CAP[arm]:
            raise SystemExit(f"상한에 가까워 멈춘다: {client.spent - before:,}")
        row = take(q, arm, client, tools, finder)
        run.append(HERE / f"answers_{arm}.jsonl", row)
        print(q["id"], row["action"], f"{row['seconds']}초", [c["kind"] for c in row["calls"]], f"{client.spent - before:,}", flush=True)


# ── 채점과 표 ───────────────────────────────────────────────────────────
def rows_of():
    """방법마다 {문항: 답}. 모든 방법이 답한 문항만 남긴다."""
    rows = {arm: {r["id"]: r for r in run.read(HERE / f"answers_{arm}.jsonl")} for arm in ARMS}
    rows = {arm: rows[arm] for arm in PAIR}
    both = set.intersection(*(set(some) for some in rows.values()))
    return {arm: {i: r for i, r in some.items() if i in both} for arm, some in rows.items()}


def answers_of(*_):
    items = {q["id"]: q for q in questions()}
    return {"문항": [(items[i], r) for some in rows_of().values() for i, r in some.items()]}


def report():
    rows, items = rows_of(), {q["id"]: q for q in questions()}
    judged = {(j["id"], j["method"]): j for j in run.read(HERE / f"judged{TAG}.jsonl")}
    neighbors = base.find_more.joined([c for p in sorted((ROOT / "data/processed/chunks/S3").glob("*.jsonl")) for c in run.read(p)])
    graded = {arm: {i: base.grade(r["evidence"], items[i], neighbors) for i, r in some.items()} for arm, some in rows.items()}
    names, right = [ARMS[a] for a in rows], {a: {i for i in rows[a] if judged.get((i, a), {}).get("correct")} for a in rows}
    n = len(rows["now"])
    add = lambda name, f: lines.append(f"| {name} | " + " | ".join(str(f(a)) for a in rows) + " |")
    digest = {p: hashlib.sha256((HERE / p).read_bytes().replace(b"\r\n", b"\n")).hexdigest()[:16] for p in (("rules_scored.md",) if TAG else ("rules.md", "SKILL.md"))}
    lines = ["# 낸 그대로", "", f"{digest}. 채점은 AI가 했고 사람의 확인은 `NOT_RUN`이다.", "", f"| 재는 것 ({n}문항) | " + " | ".join(names) + " |", "|---|" + "---:|" * len(names)]
    add("**맞음**", lambda a: f"**{len(right[a])}/{n}**")
    for g in "ABD":
        some = {i for i in rows["now"] if items[i]["group"] == g}
        add(f"맞음 {g}", lambda a: f"{len(right[a] & some)}/{len(some)}")
    add("좋아짐 / 나빠짐 (p)", lambda a: "" if a == "now" else "{} / {} ({:.2f})".format(u := len(right[a] - right["now"]), d := len(right["now"] - right[a]), base.mcnemar(u, d)))
    for flag, name in (("wrong_claim", "원문과 다른 말이 있는 답"), ("invented", "지어낸 답"), ("other_notice", "다른 공고의 값으로 답함")):
        add(name, lambda a: sum(judged.get((i, a), {}).get(flag, False) for i in rows[a]))
    add("답 / 되물음 / 없다고 함", lambda a: " / ".join(str(sum(r["action"] == x for r in rows[a].values())) for x in ("answer", "ask", "not_found")))
    add("근거가 모두 넘어감", lambda a: sum(g["whole"] for g in graded[a].values()))
    add("근거 정밀도(평균)", lambda a: f"{statistics.mean(g['precision'] for g in graded[a].values()):.1%}")
    add("넘긴 것 / 글자(중앙값)", lambda a: f"{statistics.median(g['items'] for g in graded[a].values()):g} / {statistics.median(g['chars'] for g in graded[a].values()):,.0f}")
    seconds = lambda a: [r["seconds"] for r in rows[a].values()]
    add("응답 시간(초): 중앙값 / 최대", lambda a: f"{statistics.median(seconds(a)):.1f} / {max(seconds(a)):.1f}")
    tokens = lambda r: sum(c["input_tokens"] + c["output_tokens"] for c in r["calls"])
    add("한 문항의 토큰(평균, 뽑기 포함)", lambda a: f"{statistics.mean(map(tokens, rows[a].values())):,.0f}")
    add("LLM을 부른 횟수(평균, 뽑기 포함)", lambda a: f"{statistics.mean(len(r['calls']) for r in rows[a].values()):.1f}")
    used = [c for r in rows.get("agent", {}).values() for t in r["trace"].get("turns", []) for c in t["calls"][:CALLS_EACH]]
    lines += [] if TAG else ["", "도구를 쓴 횟수: " + ", ".join(f"{t} {sum(c['tool'] == t for c in used)}" for t in ("grep", "search", "read", "table"))]
    lines += ["", "| 문항 | 묶음 | " + " | ".join(names) + " |", "|---|---|" + "---|" * len(names)]
    lines += [f"| {i} | {items[i]['group']} | " + " | ".join(("맞음" if i in right[a] else "틀림") + f" ({rows[a][i]['action']}, 근거 {graded[a][i]['hit']}/{graded[a][i]['of']})" for a in rows) + " |" for i in sorted(rows["now"])]
    text = "\n".join(lines) + "\n"
    (HERE / f"report{TAG}.md").write_text(text, encoding="utf-8", newline="\n")
    print(text)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("what", choices=("dry", "ask", "make", "compare", "join", "report"))
    parser.add_argument("target", nargs="?")
    parser.add_argument("--first", type=int, default=COUNT)
    parser.add_argument("--scored", action="store_true")
    args = parser.parse_args(ARGV[1:])
    if args.scored:
        globals().update(PAIR=("now", "scored"), TAG="_scored")
    sys.stdout.reconfigure(encoding="utf-8")
    grade.answers_of, place = answers_of, SimpleNamespace(final=True, out=HERE)
    if args.what == "dry":
        try_tools()
    elif args.what == "ask":
        ask(args.target, args.first)
    elif args.what == "make":
        grade.make(place, Path(args.target), None, None)
    elif args.what == "compare":
        grade.compare(Path(args.target))
    elif args.what == "join":
        if (HERE / f"judged{TAG}.jsonl").exists():
            raise SystemExit("이미 합친 판정이 있다. 덮어쓰지 않는다")
        grade.join(place, Path(args.target), TAG)
    else:
        report()


if __name__ == "__main__":
    main()
