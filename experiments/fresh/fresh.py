"""처음 보는 40문항으로 늘린 근거(D-035), 단순한 RAG, Opus를 견준다. 규칙은 rules.md다. 받고 채점하는 도구는 최종 평가의 것(experiments/final)을 그대로 쓴다.

    python experiments/fresh/fresh.py ask now --env-file 설정_파일          # before, simple, opus도 같다. 받은 것은 다시 부르지 않고, 멈추면 같은 명령으로 잇는다
    python experiments/fresh/fresh.py make 저장소_밖의_폴더                 # 네 방법의 답을 섞어 가린 채점지를 만든다. compare와 join도 최종 평가와 같다
    python experiments/fresh/fresh.py report                                # 표로 낸다

--env-file이 없으면 환경 변수의 키를 쓴다.
"""
import argparse
import os
import statistics
import sys
from pathlib import Path
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "experiments/final")]
os.environ["NOTICE_RAG_OPEN_HELD_OUT"] = "1"          # 최종 평가가 끝나 떼어 둔 공고도 묻는다
from notice_rag import answering  # noqa: E402

OPUS = "claude-opus-4-8"
if sys.argv[1:3] == ["ask", "opus"]:                  # 다른 모듈이 이름을 가져가기 전에 바꾼다. 지시문과 설정은 그대로다
    answering.write_answer.__defaults__ = tuple(OPUS if d == answering.MODEL else d for d in answering.write_answer.__defaults__)
    answering.MODEL = OPUS
import grade  # noqa: E402
import report  # noqa: E402
import run  # noqa: E402
from notice_rag import conversation, understand  # noqa: E402

QUESTIONS = ROOT / "eval/fresh_questions.jsonl"
ARMS = {"before": "근거를 늘리기 전", "now": "지금", "simple": "단순한 RAG", "opus": "지금, Opus 4.8"}
BEFORE = {"FIRST": 10, "WITH_TABLE": 5, "REWORDED": 0, "FOLLOWING": (0, 0), "BY_WORDS": 0}          # find_more.py의 `고치기 전의 글`
CAP, WORKERS = 1_600_000, 2
PAIRS = (("before", "now"), ("simple", "now"), ("now", "opus"))
place = SimpleNamespace(final=True, out=HERE, questions=QUESTIONS)
path_of = lambda arm: HERE / f"answers_{arm}.jsonl"


def ask(arm, env_file, cap):
    assert understand.MODEL == answering.MODEL == (OPUS if arm == "opus" else "claude-haiku-4"), "모델이 섞였다"
    if run.git("status", "--porcelain", "--", "src", "data", "eval", "experiments/final", "experiments/fresh/fresh.py", "experiments/fresh/rules.md").strip():
        raise SystemExit("멈춘다: 커밋하지 않은 것이 있다")
    if arm == "before":
        for name, value in BEFORE.items():
            setattr(conversation, name, value)
    run.mend(HERE)
    items = run.in_order(run.read(QUESTIONS))
    client = run.Client(answering.make_client(env_file).with_options(max_retries=0), HERE, cap)
    done = {r["id"] for r in run.read(path_of(arm))}
    if why := run.probe(client):
        raise SystemExit(f"문항을 보내지 않고 멈춘다: {why}")
    if arm == "simple":
        searcher, titles = run.load_searcher(run.SIMPLE["strategy"]), answering.load_titles()
        answer = lambda item, watch: run.take_simple(item, watch, searcher, titles, frozenset())
    else:
        searcher = run.load_searcher()
        chunks, tools = {c["chunk_id"]: c for c in searcher.bm25.chunks}, {"catalog": run.Catalog(as_of=run.AS_OF), "searcher": searcher, "hide": frozenset()}
        answer = lambda item, watch: run.take(item, None, watch, tools, chunks)

    def work(item):
        row = {"id": item["id"], "group": item["group"], "method": arm, "question": item["question"], **answer(item, client.watch(arm, item["id"])), "at": run.now()}
        with client.lock:
            client.keep(path_of(arm), row)
        print(row["id"], row.get("action", row.get("error")), f"{row['seconds']}초", f"{client.spent:,}", flush=True)

    start, saved = client.spent, len(client.saved)
    stops = run.go([(i["id"], i) for i in items if i["id"] not in done], work, client, WORKERS)
    run.append(HERE / run.RUNS, {"what": arm, "model": answering.MODEL, "head": run.git("rev-parse", "HEAD").decode().strip()[:10], "at": run.now(), "stopped": stops, "calls": len(client.saved) - saved, "tokens": client.spent - start})
    print(f"{arm}: 멈춘 것 {len(stops)}, 새로 부른 것 {len(client.saved) - saved}번 {client.spent - start:,}토큰. 모두 {client.spent:,}/{cap:,}")


def answers_of(*_):
    items = {q["id"]: q for q in run.read(QUESTIONS)}
    rows = {arm: run.read(path_of(arm)) for arm in ARMS}
    assert all({r["id"] for r in some} == set(items) for some in rows.values()), "답이 모자란 방법이 있다"
    return {"문항": [(items[r["id"]], r) for some in rows.values() for r in some]}


def show():
    pairs = answers_of()["문항"]
    items, rows = {i["id"]: i for i, _ in pairs}, {arm: {r["id"]: r for _, r in pairs if r["method"] == arm} for arm in ARMS}
    judged = {(j["id"], j["method"]): j for j in run.read(HERE / "judged.jsonl")}
    right = {arm: {i for i in items if judged.get((i, arm), {}).get("correct")} for arm in ARMS}          # 답이 나오지 않은 것은 판정이 없고 틀림이다
    count = lambda arm, flag: sum(judged.get((i, arm), {}).get(flag, False) for i in items)
    calls = {r["key"]: r for r in run.read(HERE / run.CALLS)}
    lines = ["| 재는 것 | " + " | ".join(ARMS.values()) + " |", "|---|" + "---:|" * len(ARMS)]
    add = lambda name, f: lines.append(f"| {name} | " + " | ".join(str(f(arm)) for arm in ARMS) + " |")
    for g in "ABCD":
        some = {i for i in items if items[i]["group"] == g}
        add(f"맞음 {g}({report.MEANING[g]})", lambda arm: f"{len(right[arm] & some)}/{len(some)}")
    add("**맞음 모두**", lambda arm: f"**{report.share(len(right[arm]), len(items))}**")
    add("95% 신뢰구간", lambda arm: "{:.0%}~{:.0%}".format(*report.wilson(len(right[arm]), len(items))))
    add("되묻거나 답하거나 없다고 한 것이 맞음", lambda arm: sum(r.get("action") == report.STATUS[r["group"]] for r in rows[arm].values()))
    add("정답 근거가 모두 넘어감(A, B, D에서 답까지 간 것)", lambda arm: "{}/{}".format(sum(all(r["reached"]) and not r["not_given"] for r in some), len(some)) if (some := [r for r in rows[arm].values() if r["group"] != "C" and r.get("reached") and r["not_given"] is not None]) else "0/0")
    add("원문과 다른 말이 있는 답", lambda arm: count(arm, "wrong_claim"))
    add("원문에 없는 것을 지어낸 답", lambda arm: count(arm, "invented"))
    add("다른 공고의 값으로 답함", lambda arm: count(arm, "other_notice"))
    sources = lambda arm: [s for i, r in rows[arm].items() if (s := report.source_ok(items[i], r)) is not None]
    add("댄 공고와 쪽이 맞음", lambda arm: f"{sum(sources(arm))}/{len(sources(arm))}")
    seconds = lambda arm: [r["seconds"] for r in rows[arm].values() if not r.get("cached")]
    add("응답 시간(초): 중앙값 / 95% / 최대", lambda arm: f"{statistics.median(seconds(arm)):.1f} / {report.rank(seconds(arm), 0.95):.1f} / {max(seconds(arm)):.1f} ({len(seconds(arm))}개)")
    add("한 문항의 토큰(평균)", lambda arm: f"{sum(calls[c['key']]['input_tokens'] + calls[c['key']]['output_tokens'] for r in rows[arm].values() for c in r['calls']) / len(items):,.0f}")
    lines += ["", "| 견줌 | 좋아짐 | 나빠짐 | 차이 | p(양쪽, McNemar) |", "|---|---|---|---:|---:|"]
    for a, b in PAIRS:
        better, worse = sorted(right[b] - right[a]), sorted(right[a] - right[b])
        lines.append(f"| {ARMS[a]} → {ARMS[b]} | {len(better)}: {', '.join(better)} | {len(worse)}: {', '.join(worse)} | {len(better) - len(worse):+d} | {report.mcnemar(len(better), len(worse)):.2f} |")
    lines += ["", "| 문항 | 묶음 | " + " | ".join(ARMS.values()) + " |", "|---|---|" + "---|" * len(ARMS)]
    lines += [f"| {i} | {items[i]['group']} | " + " | ".join(("맞음" if i in right[arm] else "틀림") + f" ({rows[arm][i].get('action', '오류')})" for arm in ARMS) + " |" for i in sorted(items)]
    text = "\n".join(lines) + "\n"
    (HERE / "report.md").write_text("# 낸 그대로 (fresh.py report)\n\n채점은 AI가 했고 사람의 확인은 `NOT_RUN`이다.\n\n" + text, encoding="utf-8", newline="\n")
    print(text)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("what", choices=("ask", "make", "compare", "join", "report"))
    parser.add_argument("target", nargs="?", help="ask는 방법의 이름, make·compare·join은 저장소 밖의 폴더")
    parser.add_argument("--env-file", type=Path)
    parser.add_argument("--cap", type=int, default=CAP)
    args = parser.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    grade.answers_of = answers_of
    if args.what == "ask":
        if args.target not in ARMS:
            parser.error(f"방법은 {', '.join(ARMS)} 가운데 하나다")
        ask(args.target, args.env_file, args.cap)
    elif args.what == "make":
        grade.make(place, Path(args.target), None, None)
    elif args.what == "compare":
        grade.compare(Path(args.target))
    elif args.what == "join":
        if (HERE / "judged.jsonl").exists():
            raise SystemExit("이미 합친 판정이 있다. 덮어쓰지 않는다")
        grade.join(place, Path(args.target), "")
    else:
        show()


if __name__ == "__main__":
    main()
