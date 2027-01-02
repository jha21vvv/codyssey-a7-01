"""한 번짜리 문항을 take_turn으로 돌리고 답까지 남긴다. 세는 법은 rules.md에 있다.

    python experiments/retry/measure.py run turns_before.jsonl --env-file 설정_파일          # tune 40문항. 상태 없이 문항마다 새 대화다
    python experiments/retry/measure.py run turns_check.jsonl --split check --env-file 설정_파일          # 마지막에 한 번만. 파일이 있으면 돌지 않는다
    python experiments/retry/measure.py talks dialogues_after.jsonl dlg-04/3 dlg-06/4 --env-file 설정_파일          # 대화 기억 실험의 대화에서 그 차례만. 앞의 상태는 대화 기억 실험이 남긴 것이다
    python experiments/retry/measure.py report turns_before.jsonl [--judged judged.jsonl]
    python experiments/retry/measure.py show turns_before.jsonl dev-21

LLM의 답은 calls.jsonl에 저장하고 같은 입력은 다시 부르지 않는다. 조건 뽑기는 되묻기 실험과 대화 기억 실험이 저장한 것도 쓴다. 떼어 둔 공고 13개는 LLM에 넘기지 않는다.
"""
import argparse
import hashlib
import json
import statistics
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "eval"), str(ROOT / "experiments/memory")]
import measure as talks  # noqa: E402  대화 기억 실험의 도구. 이름이 같아 memory 폴더의 것이 먼저 불리는지 아래에서 본다
from notice_rag import conversation  # noqa: E402
from notice_rag.notices import Catalog  # noqa: E402
from notice_rag.understand import MODEL, PROMPT, SETTINGS, make_client  # noqa: E402
from notice_rag.values import unsupported  # noqa: E402
from score_search import holds, share  # noqa: E402

assert hasattr(talks, "SavedClient")
AS_OF, HELD, read, write = talks.AS_OF, talks.HELD, talks.read, talks.write
CAP, FOR_CHECK, WORKERS = 1_000_000, 320_000, 3
CALLS, OTHER, QUESTIONS = HERE / "calls.jsonl", HERE / "calls_other_model.jsonl", ROOT / "eval/dev_questions_2.jsonl"
EARLIER = (ROOT / "experiments/memory/calls.jsonl",)
TUNE = ROOT / "experiments/asking/conditions_tune.jsonl"
STATUS = {"A": ("answer",), "B": ("answer",), "C": ("ask",), "D": ("not_found",)}


def key_of(model, settings, messages):
    return hashlib.sha256(json.dumps([model, settings, messages], ensure_ascii=False, sort_keys=True).encode()).hexdigest()[:16]


class OverCap(BaseException):
    """토큰 한도에 닿았다. take_turn이 삼키고 처음 답으로 넘어가지 않게 Exception이 아닌 것으로 둔다."""


class Swapped(BaseException):
    """API가 부른 것과 다른 모델로 답했다. 그 답은 쓰지 않고, 남은 것도 더 부르지 않는다."""


class Guard:
    """응답의 모델이 부른 것인지 본다. 다르면 답을 버리고, 쓴 토큰만 OTHER에 남긴다."""

    def __init__(self, client):
        self.client, self.messages, self.swapped = client, self, ""

    def create(self, model, messages, **settings):
        if self.swapped:
            raise Swapped(self.swapped)
        m = self.client.messages.create(model=model, messages=messages, **settings)
        if not str(m.model).startswith(model):
            with open(OTHER, "a", encoding="utf-8", newline="\n") as f:
                f.write(json.dumps({"key": key_of(model, settings, messages), "model": m.model, "input_tokens": m.usage.input_tokens, "output_tokens": m.usage.output_tokens}) + "\n")
            self.swapped = f"{model}을 불렀는데 {m.model}이 답했다"
            raise Swapped(self.swapped)
        return m


class Client(talks.SavedClient):
    """대화 기억 실험의 것에 앞 작업이 저장한 뽑기를 더한다. 토큰은 이 작업에서 새로 부른 것만 센다. 부를 때마다 걸린 시간을 남긴다."""

    def __init__(self, client=None, cap=CAP, workers=WORKERS):
        super().__init__(client and Guard(client), CALLS, workers)
        self.other = sum(r["input_tokens"] + r["output_tokens"] for r in read(OTHER)) if OTHER.exists() else 0
        self.cap, self.mine = cap, set(self.saved)
        for path in EARLIER:
            for r in read(path):
                self.saved.setdefault(r["key"], r)
        for r in read(TUNE):                                          # 되묻기 실험은 거르기 전의 첫 답을 남겼다. 다시 시킨 것은 없다
            if not r["retried"]:
                messages = [{"role": "user", "content": PROMPT.replace("{question}", r["question"])}]
                key = key_of(MODEL, SETTINGS, messages)
                self.saved.setdefault(key, {"key": key, "kind": "뽑기", "stop": "end_turn", "text": json.dumps(r["first"], ensure_ascii=False), "input_tokens": r["input_tokens"], "output_tokens": r["output_tokens"], "seconds": r["seconds"]})

    def total(self):
        return self.other + sum(r["input_tokens"] + r["output_tokens"] for k, r in self.saved.items() if k in self.mine or r in self.new)

    def watch(self):
        return Watch(self)


class Watch:
    """차례 하나의 부른 기록을 모은다."""

    def __init__(self, whole):
        self.whole, self.messages, self.calls = whole, self, []

    def create(self, model, messages, **settings):
        key = key_of(model, settings, messages)
        if key not in self.whole.saved and self.whole.total() > self.whole.cap - 12_000 * self.whole.workers:
            raise OverCap(f"토큰 한도에 닿았다: {self.whole.total():,}")
        talks.CAP = 10**9                                             # 한도는 위에서 이 작업의 것으로 본다
        message = self.whole.create(model, messages, **settings)
        row = self.whole.saved[key]
        self.calls.append({k: row[k] for k in ("key", "kind", "input_tokens", "output_tokens", "seconds")})
        return message


def reached(item, evidence, chunks):
    """정답의 근거마다 넘어간 청크에 들었는지 → [True, False, …]. 표에서 찾은 줄은 not_given(꼭 들어야 하는 값 가운데 넘기지 않은 것)으로 본다."""
    given = [chunks[e["chunk_id"]] for e in evidence if e.get("chunk_id")]
    return [any(holds(c, e) for c in given) for e in item["evidence"] if "file" not in e]


def values_lost(item, text):
    """꼭 들어야 하는 금액, 날짜, 비율 가운데 글에 없는 것. 표기가 달라도 같은 값이면 같다."""
    return unsupported("\n".join(item["must_include"]), [text])


def run_one(item, client, tools, chunks, state=None):
    watch, start = client.watch(), time.perf_counter()
    row = {"id": item["id"], "group": item["group"], "question": item["question"]}
    try:
        r = conversation.take_turn(item["question"], state, client=watch, hide=HELD, **tools)
    except (Exception, OverCap, Swapped) as error:
        return {**row, "error": f"{type(error).__name__}: {str(error)[:200]}", "calls": watch.calls}
    if stopped := (r.log.get("retry") or {}).get("error"):             # 서비스는 처음 답을 내보내지만, 재는 것은 이어서 다시 받는다
        return {**row, "error": f"다시 묻다가 끊김: {stopped}", "calls": watch.calls}
    spent = time.perf_counter() - start
    evidence = r.log.get("evidence", [])
    given = r.log.get("prompt") or ""
    llm = sum(c["seconds"] for c in watch.calls)
    return {**row, "action": r.action, "text": r.text, "ask": r.ask, "doc_ids": r.doc_ids, "sources": r.sources, "warnings": r.warnings, "notes": r.notes, "intent": r.log["intent"],
            "asked": r.log["conditions"]["asked"], "evidence": [{k: v for k, v in e.items() if k != "text"} for e in evidence], "reached": reached(item, evidence, chunks), "not_given": values_lost(item, given) if given else None,
            "lost": values_lost(item, r.text), "calls": watch.calls, "seconds": round(llm, 2), "wall": round(spent, 2), "answers": r.log.get("answers") or ([r.log["answer"]] if "answer" in r.log else []),
            "retry": r.log.get("retry"), "blocked": r.log.get("blocked")}


def run_talks(wanted, client, tools, chunks):
    """이어지는 대화의 차례 하나씩. 그 차례 앞의 상태는 대화 기억 실험이 남긴 것(turns_fixed.jsonl)을 쓴다."""
    dialogues = {d["id"]: d for d in read(talks.DIALOGUES)}
    before = {(r["id"], r["turn"]): r for r in read(EARLIER[0].with_name("turns_fixed.jsonl"))}
    rows = []
    for name in wanted:
        d, n = name.split("/")
        turn = dialogues[d]["turns"][int(n) - 1]
        item = {"id": name, "group": turn["expect"], "question": turn["user"], "evidence": turn.get("evidence", []), "must_include": turn["must_include"]}
        rows.append(run_one(item, client, tools, chunks, before[d, int(n) - 1]["state"] if int(n) > 1 else None))
        print(name, rows[-1].get("action", rows[-1].get("error")), rows[-1].get("seconds"), flush=True)
    return rows


def source_ok(item, row):
    """score_answers.py와 같다. 근거를 대지 않았으면 None"""
    if item["group"] == "C" or not row.get("sources") or not item["evidence"]:
        return None
    gold = {}
    for e in item["evidence"]:
        if e.get("page"):
            gold.setdefault(e["doc_id"], set()).add(e["page"])
    return all(s["doc_id"] in gold for s in row["sources"]) and any(gold[s["doc_id"]] & set(s["pages"]) for s in row["sources"])


def report(items, rows, judged):
    rows = [r for r in rows if r["id"] in items]
    done = [r for r in rows if "error" not in r]
    print(f"문항 {len(rows)}개, 멈춘 것 {len(rows) - len(done)}개 {[r['id'] for r in rows if 'error' in r]}\n\n| 재는 것 | 수 |\n|---|---:|")
    if judged:
        for g in "ABCD":
            print(f"| 맞음 {g} | {share(judged.get(r['id'], False) for r in rows if r['group'] == g)} |")
        print(f"| 맞음 모두 | {share(judged.get(r['id'], False) for r in rows)} |")
    print(f"| 상태가 맞음 | {share(r['action'] in STATUS[r['group']] for r in done)} |")
    ok = [s for r in done if (s := source_ok(items[r["id"]], r)) is not None]
    print(f"| 출처가 맞음(근거를 댄 답에서) | {share(ok) if ok else '0/0'} |")
    print(f"| 근거에 없는 값을 내보낸 답 | {sum(bool(r['warnings']) for r in done)} |")
    print(f"| 근거에 없는 값을 코드가 막은 답 | {sum(bool(r['blocked']) for r in done)} |")
    again = [r["retry"] for r in done if r["retry"]]
    print(f"| 다시 찾음: 모두 / 그 답을 씀 / 부르다 끊김 | {len(again)} / {sum(bool(a.get('taken')) for a in again)} / {sum('error' in a for a in again)} |")
    fresh = [r for r in done if all(c["input_tokens"] for c in r["calls"])]
    for name, some in (("답까지", [r for r in fresh if len(r["calls"]) > 1]), ("답을 LLM이 쓰지 않음", [r for r in fresh if len(r["calls"]) == 1])):
        if some:
            s = sorted(r["seconds"] for r in some)
            print(f"| 응답 시간(초), {name} {len(s)}개: 중앙값 / 95% / 최대 | {statistics.median(s):.1f} / {s[min(len(s) - 1, int(len(s) * 0.95))]:.1f} / {s[-1]:.1f} |")
    s = sorted(r["seconds"] for r in fresh)
    print(f"| 응답 시간(초), 모두 {len(s)}개: 중앙값 / 95% / 최대 | {statistics.median(s):.1f} / {s[min(len(s) - 1, int(len(s) * 0.95))]:.1f} / {s[-1]:.1f} |")
    answers = [c for r in done for c in r["calls"] if c["kind"] == "답"]
    print(f"| 답 쓰기: 부른 수, 하나의 입력 / 출력 / 초(중앙값) | {len(answers)}, " + " / ".join(f"{statistics.median(c[k] for c in answers):,.1f}" for k in ("input_tokens", "output_tokens", "seconds")) + " |" if answers else "| 답 쓰기 | 0 |")
    print("\n| 문항 | 묶음 | 한 일 | 맞음 | 근거가 넘어감 | 답에 빠진 값 | 초 | 다시 찾음 |\n|---|---|---|---|---|---|---:|---|")
    for r in rows:
        if "error" in r:
            print(f"| {r['id']} | {r['group']} | 멈춤: {r['error']} | | | | | |")
            continue
        mark = "" if r["id"] not in judged else "맞음" if judged[r["id"]] else "틀림"
        print(f"| {r['id']} | {r['group']} | {r['action']} {', '.join(r['ask'])} | {mark} | {sum(r['reached'])}/{len(r['reached'])} | {', '.join(r['lost'])[:60]} | {r['seconds']} | {'; '.join((r['retry'] or {}).get('why', []))[:80]}{' → 씀' if (r['retry'] or {}).get('taken') else ''} |")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("what", choices=("run", "talks", "report", "show"))
    parser.add_argument("out", type=Path)
    parser.add_argument("ids", nargs="*")
    parser.add_argument("--split", choices=("tune", "check"), default="tune")
    parser.add_argument("--judged", type=Path, help="[{id, correct}]")
    parser.add_argument("--workers", type=int, default=WORKERS)
    parser.add_argument("--cap", type=int, default=CAP, help="이 작업에서 쓸 토큰의 한도. 앞에 쓴 것도 센다")
    parser.add_argument("--env-file", type=Path)
    args = parser.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    out = args.out if args.out.is_absolute() or args.out.exists() else HERE / args.out
    if args.split == "check" and args.what != "run" and not out.exists():
        raise SystemExit("check는 아직 재지 않았다")
    items = {q["id"]: q for q in read(QUESTIONS) if q["split"] == args.split and (not args.ids or q["id"] in args.ids)}
    if args.what == "show":
        for r in read(out):
            if r["id"] in items:
                i = items[r["id"]]
                print(f"\n### {r['id']} ({r['group']}) {r['question']}\n[{r.get('action')} {r.get('ask')}] 공고 {r.get('doc_ids')} 물은 항목 {r.get('asked')}\n{r.get('text', r.get('error'))}\n정답: {i['answer']}\n꼭: {i['must_include']} 빠진 조건 {i['missing']}\n근거 {[(e['doc_id'], e.get('page')) for e in i['evidence']]} 넘어감 {r.get('reached')} 표 {[(e['doc_id'], e['table']) for e in r.get('evidence', []) if e['table']]} 청크 {[(e['doc_id'], e['pages']) for e in r.get('evidence', []) if not e['table']]}")
        return
    if args.what == "report":
        report(items, read(out), {j["id"]: j["correct"] for j in read(args.judged)} if args.judged else {})
        return
    before = {r["id"]: r for r in read(out) if "error" not in r}
    if args.split == "check" and len(before) == len(items):
        raise SystemExit("check는 한 번만 잰다. 이미 잰 결과가 있다")
    from notice_rag.search import Searcher
    client = Client(make_client(args.env_file) if args.env_file else None, args.cap if args.split == "check" else args.cap - FOR_CHECK, args.workers)
    searcher = Searcher.load()
    searcher.search("준비", 1)
    chunks = {c["chunk_id"]: c for c in searcher.bm25.chunks}
    tools = {"catalog": Catalog(as_of=AS_OF), "searcher": searcher}
    if args.what == "talks":
        rows = [*before.values(), *run_talks([i for i in args.ids if i not in before], client, tools, chunks)]
        write(out, rows)
        print(f"새로 부른 것 {len(client.new)}번. 이 작업에서 모두 합쳐 {client.total():,}/{CAP:,}")
        return
    todo = [i for i in items.values() if i["id"] not in before]
    with ThreadPoolExecutor(args.workers) as pool:
        rows = list(pool.map(lambda i: run_one(i, client, tools, chunks), todo))
    rows = sorted([*before.values(), *rows], key=lambda r: r["id"])
    write(out, rows)
    print(f"이번에 새로 부른 것 {len(client.new)}번, 입력 {sum(r['input_tokens'] for r in client.new):,} 출력 {sum(r['output_tokens'] for r in client.new):,}토큰. 이 작업에서 모두 합쳐 {client.total():,}/{CAP:,}\n")
    report(items, rows, {})


if __name__ == "__main__":
    main()
