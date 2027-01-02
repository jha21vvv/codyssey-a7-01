"""모델마다 조건 뽑기와 답 쓰기를 재어 calls.jsonl에 남긴다. 규칙은 rules.md에 있다.

    python experiments/llm_choice/run.py prelim  --env-file 저장소_밖의_설정_파일       # 예선
    python experiments/llm_choice/run.py extract --env-file 설정_파일 --models claude-opus-4-8 …
    python experiments/llm_choice/run.py answer  --env-file 설정_파일 --models claude-opus-4-8 …
    python experiments/llm_choice/run.py answer --dry                                 # 부르지 않고 무엇을 물을지만 본다
    python experiments/llm_choice/run.py check --models claude-opus-4-8 --env-file 설정_파일      # 짧게 물어 요청한 모델이 답하는지만 본다

이미 받은 것은 다시 부르지 않는다. 쓴 토큰이 CAP을 넘으면 멈춘다. API가 요청과 다른 모델로 답하면 그 답을 쓰지 않고 멈춘다. src의 코드는 고치지 않고 모델 이름만 바꿔 넘긴다.
"""
import argparse
import hashlib
import json
import random
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "eval"), str(ROOT / "experiments/asking")]
from measure import load_conditions, read, tune_items  # noqa: E402
from notice_rag import conversation  # noqa: E402
from notice_rag.answering import TOP_K, make_client, write_answer  # noqa: E402
from notice_rag.asking import decide  # noqa: E402
from notice_rag.notices import Catalog  # noqa: E402
from notice_rag.understand import understand  # noqa: E402
from score_conditions import load_items  # noqa: E402

OPUS, OTHERS = "claude-opus-4-8", ("claude-opus-4-7", "claude-sonnet-4", "claude-haiku-4")
CALLS, PROMPTS = HERE / "calls.jsonl", HERE / "evidence.jsonl"
ANSWERS_AS = {"claude-haiku-4": "claude-haiku-4-5", "claude-sonnet-4": "claude-sonnet-4-6"}          # 요청한 이름과 응답의 model이 다른 것. 뒤에 날짜가 붙기도 한다
AS_OF, SEED, WORKERS, CAP, PINGS = date(2027, 1, 1), 18, 2, 897_000, 5_000          # PINGS: 형식을 확인하느라 먼저 쓴 어림
FINAL = json.loads((ROOT / "eval/final_notices.json").read_text(encoding="utf-8"))
HELD = set(FINAL["final"].values()) | set(FINAL["held_out_with_them"])
OPUS_TIMED = 12


def right_model(asked, answered):
    """응답의 model이 요청한 모델인지. 2027-01-01에 API가 알리지 않고 Opus 대신 Haiku로 답했다."""
    name = ANSWERS_AS.get(asked, asked)
    return answered == name or answered.startswith(name + "-20")


class Recorder:
    """부른 것마다 시간과 토큰을 적는다. tail은 저장된 답이 돌아오지 않게 글의 끝에 붙이는 줄바꿈이다."""

    def __init__(self, client, tail=""):
        self.client, self.tail, self.messages, self.calls = client, tail, self, []

    def create(self, model, messages, **settings):
        messages = [{**messages[0], "content": messages[0]["content"] + self.tail}]
        errors = []
        for attempt in range(3):
            if STOPPED:
                raise SystemExit(STOPPED[0])
            if spent() > CAP - 7_000 * WORKERS:
                raise SystemExit("토큰 한도에 닿았다")
            start = time.perf_counter()
            try:
                m = self.client.messages.create(model=model, messages=messages, **settings)
                break
            except Exception as error:                                # 붐비거나 끊긴 것은 두 번까지 다시 부르고 수를 적는다
                errors.append(f"{type(error).__name__} {getattr(error, 'status_code', '')}".strip())
                if attempt == 2 or getattr(error, "status_code", 500) in (400, 401, 403, 404):
                    raise
                time.sleep(3 * (attempt + 1))
        seconds = time.perf_counter() - start
        self.calls.append({"model_id": m.model, "stop": m.stop_reason, "seconds": round(seconds, 2), "input_tokens": m.usage.input_tokens, "output_tokens": m.usage.output_tokens,
                           "text": next((b.text for b in m.content if b.type == "text"), ""), "errors": errors,
                           "at": datetime.now().isoformat(timespec="seconds")})
        with LOCK:
            TOTAL[0] += m.usage.input_tokens + m.usage.output_tokens
        if not right_model(model, m.model):                           # 요청과 다른 모델의 답은 결과가 아니다. 나머지도 부르지 않는다
            STOPPED.append(f"{model}을 요청했는데 {m.model}이 답했다")
            raise SystemExit(STOPPED[-1])
        return m


LOCK, TOTAL, STOPPED = threading.Lock(), [0], []
spent = lambda: TOTAL[0] + PINGS


def prompts(items, catalog, searcher):
    """→ [{id, group, action, prompt, evidence}]. 코드가 답으로 보내지 않는 문항은 prompt가 없다."""
    conditions, out = load_conditions(), []
    for q in items:
        c = conditions[q["id"]]
        d = decide(q["question"], c, catalog)
        ids = [i for i in dict.fromkeys(x for some in d.doc_ids.values() for x in some)]
        row = {"id": q["id"], "group": q["group"], "action": d.action, "doc_ids": ids}
        if d.action == "answer":
            if set(ids) & HELD:
                raise SystemExit(f"{q['id']}: 떼어 둔 공고가 들어 있다")
            evidence = [{**e, "name": catalog.notices[e["doc_id"]].name} for e in conversation.text_evidence(q["question"], ids, searcher, TOP_K)]
            row |= {"evidence": evidence, "prompt": conversation.build_prompt(q["question"], q["question"], c, d, evidence, catalog)}
        out.append(row)
    return out


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("stage", choices=("prelim", "extract", "answer", "check"))
    parser.add_argument("--models", nargs="+", default=[OPUS])
    parser.add_argument("--env-file", type=Path)
    parser.add_argument("--dry", action="store_true")
    args = parser.parse_args()
    if args.stage == "check":
        now = datetime.now()                                          # 때를 적어 저장된 답이 돌아오지 않게 한다
        for m in args.models:
            got = make_client(args.env_file).messages.create(model=m, max_tokens=50, messages=[{"role": "user", "content": f"{now:%H시 %M분 %S초}입니다. `네`라고만 답하세요."}])
            print(f"{now:%Y-%m-%d %H:%M:%S} 요청 {m} · 응답 {got.model} · {'맞음' if right_model(m, got.model) else '다름'} · 입력 {got.usage.input_tokens} 출력 {got.usage.output_tokens}")
        return
    done = read(CALLS) if CALLS.exists() else []
    TOTAL[0] = sum(c["input_tokens"] + c["output_tokens"] for r in done for c in r["calls"])
    have, jobs = {(r["stage"], r["kind"], r["id"], r["model"]) for r in done if "error" not in r}, []

    if args.stage in ("prelim", "answer"):
        from notice_rag.search import Searcher
        items = tune_items() if args.stage == "answer" else [q for q in read(ROOT / "eval/dev_questions.jsonl") if q["group"] == "A"]
        ready = [p for p in prompts(items, Catalog(as_of=AS_OF), Searcher.load()) if args.stage == "answer" or p["action"] == "answer" and not set(p["doc_ids"]) & HELD]
        if args.stage == "answer":
            PROMPTS.write_text("".join(json.dumps({**{k: v for k, v in p.items() if k not in ("prompt", "evidence")}, "sha256": hashlib.sha256(p.get("prompt", "").encode()).hexdigest()[:16],
                                                   "evidence": [{k: e[k] for k in ("doc_id", "pages", "chunk_id", "score")} for e in p.get("evidence", [])]}, ensure_ascii=False) + "\n" for p in ready), encoding="utf-8", newline="\n")
        ready = [p for p in ready if "prompt" in p][:2 if args.stage == "prelim" else None]
        jobs += [{"kind": "답", "id": p["id"], "prompt": p["prompt"]} for p in ready]
    if args.stage in ("prelim", "extract"):
        some = [i for i in load_items() if i["set"] == ("new-check" if args.stage == "extract" else "new-fix")][:None if args.stage == "extract" else 3]
        jobs += [{"kind": "뽑기", "id": i["id"], "question": i["question"]} for i in some]
    dice, order = random.Random(SEED), []
    dice.shuffle(jobs)
    timed = {j["id"] for j in jobs[:OPUS_TIMED]}
    for j in jobs:
        models = list(OTHERS if args.stage == "prelim" else args.models)
        dice.shuffle(models)
        order += [{**j, "model": m} for m in models if not (args.stage == "extract" and m == OPUS and j["id"] not in timed)]
    todo = [j for j in order if (args.stage, j["kind"], j["id"], j["model"]) not in have]
    print(f"물을 것 {len(todo)}개, 받은 것 {len(order) - len(todo)}개, 지금까지 {spent():,}토큰")
    if args.dry:
        return print(", ".join(f"{j['id']}/{j['model']}" for j in todo))
    client = make_client(args.env_file).with_options(max_retries=0)

    def ask(job):
        recorder = Recorder(client, "\n" if args.stage == "extract" and job["model"] == OPUS else "")
        row = {"stage": args.stage, "kind": job["kind"], "id": job["id"], "model": job["model"]}
        try:
            result = understand(recorder, job["question"], job["model"]) if job["kind"] == "뽑기" else write_answer(recorder, job["prompt"], job["model"], conversation.ANSWER)
            row["result"] = {k: v for k, v in result.items() if k not in ("seconds", "input_tokens", "output_tokens")}
        except SystemExit as stop:
            return print(f"- 멈춤: {job['id']} {job['model']} {stop}")
        except Exception as error:                                    # 형식대로 끝나지 않은 것도 결과다. 글과 까닭을 남긴다
            row["error"] = f"{type(error).__name__}: {str(error)[:200]}"
            print(f"- 실패: {job['id']} {job['model']} {row['error']}")
        row["calls"] = recorder.calls
        with LOCK, open(CALLS, "a", encoding="utf-8", newline="\n") as f:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")

    with ThreadPoolExecutor(WORKERS) as pool:
        list(pool.map(ask, todo))
    print(f"끝. 지금까지 {spent():,}토큰")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
