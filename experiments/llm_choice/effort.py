"""답 쓰기에서 Opus 4.8의 강도 low와 medium을 견준다 (rules.md의 8절). 34문항의 글은 본선과 한 글자도 다르지 않다.

    python experiments/llm_choice/effort.py run --env-file 저장소_밖의_설정_파일      # low 34번, medium 4번 가운데 아직 없는 것만
    python experiments/llm_choice/effort.py sheet 폴더                              # 강도를 가린 채점지
    python experiments/llm_choice/merge.py --at experiments/llm_choice/effort 폴더   # 판정을 합친다
    python experiments/llm_choice/effort.py score [--detail]                        # API 없이 센다

2027-01-01에 API가 Opus 대신 Haiku로 답해 멈췄다(README). 그때 받은 38개는 effort/stopped/에 그대로 두고, 요청한 모델이 답한 4개만 calls.jsonl에 남겼다.
"""
import argparse
import copy
import hashlib
import json
import random
import statistics
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import run as base
from notice_rag import conversation
from notice_rag.answering import make_client, write_answer
from notice_rag.values import unsupported
from run import CALLS, HERE, OPUS, PROMPTS, Recorder, read, tune_items
from score import cost_rows, full_prompts, table, write_sheets
from score_answers import STATUS

AT, LIMIT, SEED, AGAIN = HERE / "effort", 220_000, 1801, 4
NEW, OLD = AT / "calls.jsonl", AT / "stopped/calls.jsonl"
LOW = copy.deepcopy(conversation.ANSWER)
LOW["output_config"]["effort"] = "low"
ARMS = ("low", "medium")


def saved():
    """→ {강도: {문항: 기록}}. medium은 본선에서 받아 둔 것이다."""
    new = read(NEW) if NEW.exists() else []
    return {"low": {r["id"]: r for r in new if r["arm"] == "low"}, "medium": {r["id"]: r for r in read(CALLS) if r["stage"] == "answer" and r["model"] == OPUS},
            "medium 다시": {r["id"]: r for r in new if r["arm"] == "medium 다시"}}


def ready():
    """본선에 넘긴 글과 해시가 같은지 확인한 글"""
    found, keys = full_prompts(), {r["id"]: r["sha256"] for r in read(PROMPTS)}
    wrong = [i for i, p in found.items() if hashlib.sha256(p["prompt"].encode()).hexdigest()[:16] != keys[i]]
    if wrong:
        raise SystemExit(f"본선과 글이 다르다: {wrong}")
    return found


def ask_all(env_file):
    AT.mkdir(exist_ok=True)
    texts, old, dice = ready(), saved(), random.Random(SEED)
    # 다시 물을 medium은 길지 않은 것에서 뽑는다. 토큰을 아끼고, 유난히 긴 답이 때의 차이를 덮지 않게 한다
    short = [i for i in texts if (c := old["medium"][i]["calls"][0])["input_tokens"] <= 5_000 and c["output_tokens"] <= 800]
    again, order = dice.sample(short, AGAIN), list(texts)
    dice.shuffle(order)
    jobs = [("low", i) for i in order]
    for n, i in enumerate(again):                                     # low 사이에 고르게 끼운다
        jobs.insert(3 + n * 8, ("medium 다시", i))
    jobs = [(arm, i) for arm, i in jobs if i not in old[arm]]
    base.TOTAL[0], base.PINGS, base.CAP = 0, 0, LIMIT + 2_000          # 이번에 새로 쓰는 것만 센다
    lost = {(r["arm"], r["id"]) for r in read(OLD) if any(not base.right_model(r["model"], c["model_id"]) for c in r["calls"])}
    print(f"물을 것 {len(jobs)}개, medium을 다시 물을 문항 {again}")
    client = make_client(env_file).with_options(max_retries=0)

    def ask(job):
        arm, i = job
        # medium을 다시 부를 때와 전에 다른 모델이 답했을 때는 줄바꿈을 붙여, 저장된 답이 돌아오지 않게 한다
        recorder, row = Recorder(client, "\n" * ((arm != "low") + (job in lost))), {"arm": arm, "id": i, "model": OPUS}
        try:
            result = write_answer(recorder, texts[i]["prompt"], OPUS, LOW if arm == "low" else conversation.ANSWER)
            row["result"] = {k: v for k, v in result.items() if k not in ("seconds", "input_tokens", "output_tokens")}
        except SystemExit as stop:
            return print(f"- 멈춤: {i} {arm} {stop}")
        except Exception as error:
            row["error"] = f"{type(error).__name__}: {str(error)[:200]}"
            print(f"- 실패: {i} {arm} {row['error']}")
        row["calls"] = recorder.calls
        with base.LOCK, open(NEW, "a", encoding="utf-8", newline="\n") as f:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")

    with ThreadPoolExecutor(base.WORKERS) as pool:
        list(pool.map(ask, jobs))
    print(f"끝. 이번 몫에서 쓴 토큰 {base.TOTAL[0]:,}")


def score(detail):
    got, texts, items = saved(), ready(), {q["id"]: q for q in tune_items()}
    ids = list(texts)
    if left := [i for i in ids if i not in got["low"]]:
        raise SystemExit(f"low의 답이 {len(ids) - len(left)}/{len(ids)}개뿐이다. run으로 나머지를 받은 뒤에 센다")
    judged = {(j["id"], j["model"]): j for j in read(AT / "judged.jsonl")} if (AT / "judged.jsonl").exists() else {}
    before = {j["id"]: j for j in read(HERE / "judged.jsonl") if j["model"] == OPUS}
    by, line = {a: [got[a][i] for i in ids] for a in ARMS}, table(ARMS)
    if judged:
        line("**맞음**", lambda a: f"{sum(judged[i, a]['correct'] for i in ids)}/{len(ids)}")
        for g in "ABCD":
            some = [i for i in ids if items[i]["group"] == g]
            line(f"맞음 {g}", lambda a: f"{sum(judged[i, a]['correct'] for i in some)}/{len(some)}")
        line("근거에 없는 것을 지어낸 답", lambda a: sum(judged[i, a]["invented"] for i in ids))
        line("가족의 값을 섞은 답", lambda a: sum(judged[i, a]["family"] for i in ids))
    outside = {(i, a): unsupported(got[a][i]["result"]["answer"], [texts[i]["prompt"]]) for i in ids for a in ARMS if "result" in got[a][i]}
    line("넘긴 글에 없는 값이 있는 답(코드)", lambda a: sum(bool(outside.get((i, a))) for i in ids))
    line("상태가 묶음과 맞음", lambda a: sum(got[a][i].get("result", {}).get("status") == STATUS[items[i]["group"]] for i in ids))
    cost_rows(line, by)
    first = lambda r: r["calls"][0]
    pairs = [first(got["low"][i])["seconds"] / first(got["medium"][i])["seconds"] for i in ids]
    print(f"\n같은 문항끼리 low/medium 시간의 비 중앙값 {statistics.median(pairs):.2f}, low가 빠른 문항 {sum(p < 1 for p in pairs)}/{len(pairs)}")
    again = got["medium 다시"]
    for i, r in again.items():
        a, b = first(got["medium"][i]), first(r)
        print(f"- medium 다시 {i}: {a['seconds']}초({a['output_tokens']}토큰) → {b['seconds']}초({b['output_tokens']}토큰), 입력 {b['input_tokens']}")
    if again:
        shift = statistics.median(first(r)["seconds"] / first(got["medium"][i])["seconds"] for i, r in again.items())
        medium, low = (statistics.median(first(r)["seconds"] for r in by[a]) for a in ("medium", "low"))
        print(f"때의 비 {shift:.2f}. medium의 중앙값 {medium:.2f}초, 때를 맞추면 {medium * shift:.2f}초. low {low:.2f}초는 그 {low / medium:.0%}, {low / medium / shift:.0%}")
    if judged:
        for name, other in (("이번에 채점한 medium", lambda i: judged[i, "medium"]), ("본선에서 채점한 medium", lambda i: before[i])):
            print(f"{name}과 견줘 low가 좋아짐 {[i for i in ids if judged[i, 'low']['correct'] and not other(i)['correct']]} 나빠짐 {[i for i in ids if other(i)['correct'] and not judged[i, 'low']['correct']]}")
        for f in ("correct", "invented", "family"):
            print(f"medium의 {f}: 본선 {sum(before[i][f] for i in ids)}, 이번 {sum(judged[i, 'medium'][f] for i in ids)}, 갈린 문항 {[i for i in ids if before[i][f] != judged[i, 'medium'][f]]}")
        print("low가 지어냄:", [(i, judged[i, "low"]["why"], judged[i, "low"].get("third")) for i in ids if judged[i, "low"]["invented"]])
    if detail:
        for i in ids:
            print(f"\n### {i} ({items[i]['group']}) {items[i]['question']}\n정답: {items[i]['answer']}")
            for a in ARMS:
                j, r = judged.get((i, a), {}), got[a][i]
                print(f"- {a} [{r.get('result', {}).get('status')}] {'' if not j else '맞음' if j['correct'] else '틀림'} {j.get('why', '')}\n  {r.get('result', {}).get('answer')}")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("what", choices=("run", "sheet", "score"))
    parser.add_argument("folder", type=Path, nargs="?")
    parser.add_argument("--env-file", type=Path)
    parser.add_argument("--detail", action="store_true")
    args = parser.parse_args()
    if args.what == "run":
        ask_all(args.env_file)
    elif args.what == "sheet":
        got = saved()
        write_sheets(args.folder, {(i, a): got[a][i] for a in ARMS for i in got[a]}, ARMS, AT, SEED)
    else:
        score(args.detail)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
