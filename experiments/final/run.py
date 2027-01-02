"""최종 평가를 돌린다. 규칙은 rules.md, 차례는 README.md에 있다.

    python experiments/final/run.py prepare                          # 고정할 것의 해시를 frozen.json에 적는다. 적은 것을 커밋한 뒤에만 다음으로 간다
    python experiments/final/run.py open                             # 봉인한 문항을 꺼내 해시를 맞춰 본다. 수만 보인다
    python experiments/final/run.py questions --env-file 설정_파일     # 우리 방법 50문항. NOTICE_RAG_OPEN_HELD_OUT=1을 이 명령에만 준다
    python experiments/final/run.py dialogues --env-file 설정_파일     # 대화 5개
    python experiments/final/run.py baseline --env-file 설정_파일      # 가장 단순한 RAG 50문항
    python experiments/final/run.py status                           # 어디까지 했는지와 쓴 토큰
    python experiments/final/run.py questions --practice 저장소_밖의_폴더   # tune 문항과 개발 대화로 해 본다. 결과는 그 폴더에만 남는다

다 받은 문항은 다시 부르지 않는다. 멈춘 것만 같은 명령으로 이어서 받는다. 받은 답은 바로 calls.jsonl에, 끝난 문항은 바로 answers_*.jsonl이나 turns.jsonl에 남긴다.
답을 받는 명령은 문항을 보내기 전에 짧은 글로 어느 모델이 답하는지부터 본다. API가 부른 것과 다른 모델로 답하면 그 답을 버리고 모두 멈춘다.
"""
import argparse
import contextlib
import hashlib
import json
import os
import platform
import random
import subprocess
import sys
import threading
import time
import traceback
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime
from importlib import import_module
from importlib.metadata import version
from pathlib import Path
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "eval")]
import notice_rag  # noqa: E402
from notice_rag import answering, conversation  # noqa: E402
from notice_rag.asking import day  # noqa: E402
from notice_rag.held import SWITCH, held_out, listed  # noqa: E402
from notice_rag.notices import Catalog  # noqa: E402
from notice_rag.values import unexplained, unsupported  # noqa: E402
from score_search import holds  # noqa: E402

assert Path(notice_rag.__file__).resolve().is_relative_to(ROOT / "src"), f"다른 폴더의 코드가 불렸다: {notice_rag.__file__}"
AS_OF, SEED = date(2027, 1, 1), 20270101
CAP, WORKERS = 740_000, 2
LEAST = 580_000          # 우리 방법 50문항의 어림에 여유를 더한 것. 한도가 이보다 작으면 시작하지 않는다 (rules.md 9절)
BIGGEST, PER_TURN, PER_SIMPLE = 15_000, 12_500, 3_200          # 한 번 부를 때의 가장 많은 토큰, 대화 한 차례와 단순한 RAG 한 문항의 어림 (rules.md 9절)
SIMPLE = {"strategy": "S0", "method": "vector", "k": 5}          # 견줄 가장 단순한 RAG
KNOWN = f"- 오늘: {day(AS_OF.isoformat())}\n- 나머지는 따로 뽑지 않았다. 질문에서 읽는다."          # 단순한 RAG에도 기준일은 알린다. 우리 방법의 글에 늘 들기 때문이다
SEALED = ROOT / "eval/final_questions.sha256.json"
FINAL = {"questions": "eval/final_questions.jsonl", "dialogues": "eval/final_dialogues.jsonl"}
DEV = {"questions": "eval/dev_questions_2.jsonl", "dialogues": "eval/dev_dialogues.jsonl"}
OURS, PLAIN, TURNS = "answers_ours.jsonl", "answers_simple.jsonl", "turns.jsonl"
FROZEN = "frozen.json"
CALLS, OTHER, FAILS, RUNS = "calls.jsonl", "calls_other_model.jsonl", "calls_failed.jsonl", "runs.jsonl"
STAGES = ("확인", "문항", "대화", "단순")
PROBE = "## 질문\n최종 평가를 시작하기 전에 어느 모델이 답하는지 보는 글이다. 보낸 때 {at}.\n\n## 할 일\nanswer에 `네`를, used에 빈 목록을, status에 answered를 적는다."          # 평가와 상관없는 글. 때를 넣어 저장된 답이 돌아오지 않게 한다
SLOW = 5          # 이만큼(초) 넘게 기다리다 끊겼으면 오류의 이름과 상관없이 버린 시간을 응답 시간에 더한다. 504와 끊긴 연결은 이름에 Timeout이 없다
WAITS = (0.2, 0.5, 1, 3, 10, 20)          # 파일이 막혔을 때 다시 써 보기까지 기다리는 초
TREES = ("src", "data/processed/tables", "data/processed/blocks")
FILES = ("data/processed/index.csv", "data/metadata.jsonl", "data/index_skips.csv", "data/confirmed_tables.csv", "eval/final_notices.json", "eval/final_questions.sha256.json",
         "eval/score_search.py", "eval/score_conditions.py", "experiments/memory/measure.py", *(f"experiments/final/{n}" for n in ("rules.md", "judge.md", "run.py", "grade.py", "report.py")))
# 고정할 설정 → (모듈, 이름). 이름이 바뀌어 없으면 `없음`으로 적고 알린다
SETTINGS = {"처음 넘기는 글": ("conversation", "FIRST"), "표가 있을 때 넘기는 글": ("conversation", "WITH_TABLE"), "다시 찾을 때 넘기는 글": ("conversation", "AGAIN"), "되묻는 횟수": ("asking", "MAX_ASKS"),
            "기준 표에서 보일 줄": ("limits", "SHOW"), "임대조건 표에서 보일 줄": ("lookup", "SHOW"), "뽑는 모델": ("understand", "MODEL"), "답하는 모델": ("answering", "MODEL"),
            "청킹": ("chunking", "DEFAULT_STRATEGY"), "임베딩": ("embedding", "MODEL"), "임베딩의 판": ("embedding", "REVISION"), "RRF": ("search", "RRF_K"), "합치기 전의 수": ("search", "DEPTH"), "단순한 RAG가 넘기는 글": ("answering", "TOP_K")}
CALLS_WITH = {"뽑기": ("understand", "SETTINGS"), "이어지는 말 뽑기": ("understand", "FOLLOW_SETTINGS"), "답": ("conversation", "ANSWER"), "단순한 RAG의 답": ("answering", "SETTINGS")}
PROMPTS = (("understand", "PROMPT"), ("understand", "FOLLOW"), ("conversation", "PROMPT"), ("conversation", "AGAIN_NOTE"), ("answering", "PROMPT"))
ACTIONS = {"answered": "answer", "need_info": "ask", "not_found": "not_found"}


def read(path):
    return [json.loads(line) for line in Path(path).read_text(encoding="utf-8").split("\n") if line.strip()] if Path(path).exists() else []          # splitlines는 글 속의 U+2028에서도 끊는다


def write(path, rows):
    Path(path).write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8", errors="backslashreplace", newline="\n")          # 짝 없는 대리 문자는 \ud83d로 적는다. 읽으면 그대로 돌아온다


def append(path, row):
    """한 줄을 더한다. 동기화 프로그램이 파일을 잡고 있을 수 있어 몇 번 더 써 본다. 쓰다 만 것은 지우고 다시 쓴다."""
    data, size = (json.dumps(row, ensure_ascii=False) + "\n").encode(errors="backslashreplace"), Path(path).stat().st_size if Path(path).exists() else 0
    for n, wait in enumerate((*WAITS, None)):
        try:
            with open(path, "ab") as f:
                if n:
                    f.truncate(size)
                f.write(data)
            return
        except OSError:
            if wait is None:
                with contextlib.suppress(OSError), open(path, "r+b") as f:          # 쓰다 만 것이 남으면 다음 줄이 거기에 이어 붙는다
                    f.truncate(size)
                raise
            time.sleep(wait)


def mend(out):
    """강제로 꺼져 쓰다 만 마지막 줄이 있으면 broken_lines.txt로 옮긴다. 받은 답(calls.jsonl)이 온전하면 그 문항은 다시 부르지 않고 이어진다."""
    for name in (CALLS, OTHER, FAILS, RUNS, OURS, PLAIN, TURNS):
        data = (out / name).read_bytes() if (out / name).exists() else b""
        kept, _, last = data.rpartition(b"\n")
        if not last:
            continue
        try:
            json.loads(last)
            data += b"\n"
        except ValueError:
            with open(out / "broken_lines.txt", "ab") as f:
                f.write(f"{now()} {name}: ".encode() + last + b"\n")
            data = kept + b"\n" * bool(kept)
            print(f"{name}의 마지막 줄이 쓰다 만 것이라 broken_lines.txt로 옮겼다({len(last)}바이트)")
        (out / name).write_bytes(data)


sha = lambda data: hashlib.sha256(data).hexdigest()
lf = lambda data: data.replace(b"\r\n", b"\n")
now = lambda: datetime.now().astimezone().isoformat(timespec="seconds")
tokens = lambda rows: sum(r["input_tokens"] + r["output_tokens"] for r in rows)


def git(*args):
    return subprocess.run(["git", "-C", str(ROOT), "-c", "core.quotepath=false", *args], capture_output=True, check=True).stdout


# ---- 문항

def open_items(path, ids=None):
    """문항이나 대화. `split`이 있는 개발 문항은 tune만 읽는다. check는 여기서 버린다."""
    return [r for r in read(path) if r.get("split", "tune") == "tune" and (not ids or r["id"] in ids)]


def in_order(items):
    """미리 정한 차례. 묶음마다 섞고, 어디서 끊겨도 네 묶음이 고루 들게 끼워 넣는다."""
    rng, placed = random.Random(SEED), []
    for g in sorted({i["group"] for i in items}):
        some = sorted((i for i in items if i["group"] == g), key=lambda i: i["id"])
        rng.shuffle(some)
        placed += [((n + 0.5) / len(some), g, i) for n, i in enumerate(some)]
    return [i for *_, i in sorted(placed, key=lambda p: p[:2])]


def sealed_problems():
    """작업 폴더의 최종 문항이 봉인할 때의 것과 다르면 그 까닭들"""
    want = json.loads(SEALED.read_text(encoding="utf-8"))["files"]
    out = []
    for name in FINAL.values():
        path = ROOT / name
        if not path.exists():
            out.append(f"{name}이 없다. open을 먼저 돌린다")
        elif want[name]["sha256"] not in (sha(path.read_bytes()), sha(lf(path.read_bytes()))):          # Git이 줄바꿈을 바꿨을 수 있다
            out.append(f"{name}의 해시가 봉인할 때와 다르다")
    return out


# ---- LLM

class Halt(BaseException):
    """끊겼거나, 다른 모델이 답했거나, 한도에 닿았거나, 이 PC에서 막혔다. take_turn이 삼키고 처음 답으로 넘어가지 않게 Exception이 아닌 것으로 둔다. 이 문항은 남기지 않고 나중에 이어서 받는다."""


def key_of(model, settings, messages):
    return hashlib.sha256(json.dumps([model, settings, messages], ensure_ascii=False, sort_keys=True).encode()).hexdigest()[:16]


class BadReply(ValueError):
    """200으로 왔으나 답이 아니다: 오류의 글, HTML, usage가 없는 것"""


def opened(m):
    """응답 → (모델의 이름, 토큰, 멈춘 까닭, 글). 하나라도 없으면 답이 아니라 API 오류로 본다. 글이 빈 것은 모델이 그렇게 답한 것이라 여기서 거르지 않는다."""
    usage, content, stop = (getattr(m, name, None) for name in ("usage", "content", "stop_reason"))
    used = {k: getattr(usage, k, None) for k in ("input_tokens", "output_tokens")}
    if not all(isinstance(n, int) for n in used.values()) or not isinstance(content, list) or not isinstance(stop, str):
        raise BadReply
    return str(getattr(m, "model", None) or ""), used, stop, next((b.text for b in content if b.type == "text"), "")


def varied(messages, settings, n):
    """저장된 다른 모델의 답만 돌아올 때 돌아가는 길. 1은 가장 긴 출력을 하나 줄인다(모델이 보는 글은 그대로다). 2는 글 끝에 줄바꿈 하나를 더한다."""
    if n == 1:
        settings = {**settings, "max_tokens": settings["max_tokens"] - 1}
    if n == 2:
        messages = [*messages[:-1], {**messages[-1], "content": messages[-1]["content"] + "\n"}]
    return {"messages": messages, **settings}


class Client:
    """받은 답을 바로 calls.jsonl에 남기고, 같은 입력은 다시 부르지 않는다. 쓴 토큰이 한도에 닿거나 다른 모델이 답하면 더 부르지 않는다."""

    def __init__(self, client, out, cap):
        self.client, self.path, self.other, self.fails, self.cap = client, out / CALLS, out / OTHER, out / FAILS, cap
        self.saved = {r["key"]: r for r in read(self.path)}
        self.spent = tokens(self.saved.values()) + tokens(read(self.other))
        self.crashed = {why for r in read(out / RUNS) for why in r["stopped"].values() if why.startswith("코드가 멈춤")}          # 앞에 돌릴 때 코드가 멈춘 자리
        self.late = {}                                                # 열쇠 → 오래 기다리다 끊겨 버린 초
        for r in read(self.fails):
            self.note(r)
        self.flying, self.errors, self.stopped, self.lock = 0, 0, "", threading.Lock()

    def note(self, failed):
        if "Timeout" in failed["error"] or failed["seconds"] >= SLOW:
            self.late[failed["key"]] = self.late.get(failed["key"], 0) + failed["seconds"]

    def watch(self, stage, label=""):
        return Watch(self, stage, label)

    def keep(self, path, row):
        """결과를 남긴다. 끝내 쓰지 못하면 틀림으로 굳히지 않고 모두 멈춘다."""
        try:
            append(path, row)
        except OSError as error:
            self.stopped = f"{Path(path).name}에 쓰지 못했다: {type(error).__name__}"
            raise Halt(self.stopped) from None

    def left(self):
        return self.cap - self.spent


class Watch:
    """문항이나 차례 하나가 부른 것을 모은다. take_turn과 write_answer에 client로 넘긴다."""

    def __init__(self, whole, stage, label):
        self.whole, self.stage, self.label, self.messages, self.calls, self.waited = whole, stage, label, self, [], 0.0

    def create(self, model, messages, **settings):
        w, key, start = self.whole, key_of(model, settings, messages), time.perf_counter()
        try:
            row = w.saved.get(key) or self.call(key, model, messages, settings)
        finally:
            self.waited += time.perf_counter() - start                # 파일이 막혀 다시 써 보거나 다른 문항이 쓰기를 기다린 시간도 든다. API의 시간은 row의 seconds에 따로 있다
        self.calls.append({k: row[k] for k in ("key", "kind", "input_tokens", "output_tokens", "seconds", "model", "at")})
        return SimpleNamespace(stop_reason=row["stop"], content=[SimpleNamespace(type="text", text=row["text"])], model=row["model"],
                               usage=SimpleNamespace(input_tokens=row["input_tokens"], output_tokens=row["output_tokens"]))

    def call(self, key, model, messages, settings):
        w = self.whole
        for detour in range(3):
            with w.lock:
                if not w.stopped and w.client is None:
                    w.stopped = "저장해 둔 답이 없다. --env-file을 준다"
                if not w.stopped and w.spent + BIGGEST * (w.flying + 1) > w.cap:
                    w.stopped = f"토큰 한도: 쓴 것 {w.spent:,}, 한도 {w.cap:,}"
                if w.stopped:
                    raise Halt(w.stopped)
                w.flying += 1
            start, failed = time.perf_counter(), None
            try:
                name, used, stop, text = opened(w.client.messages.create(model=model, **varied(messages, settings, detour)))
            except Exception as error:                                 # 오류의 글에는 주소가 들어 있을 수 있어 이름과 번호만 남긴다
                failed = f"{type(error).__name__} {getattr(error, 'status_code', '')}".strip()
            finally:
                seconds = time.perf_counter() - start
                with w.lock:
                    w.flying -= 1
            with w.lock:
                if failed:
                    w.errors += 1
                    w.stopped = w.stopped or ("API 오류가 이어서 세 번 났다" if w.errors >= 3 else "")
                    row = {"key": key, "stage": self.stage, "error": failed, "seconds": round(seconds, 2), "at": now()}
                    w.note(row)
                    w.keep(w.fails, row)
                    raise Halt(f"API 오류: {failed}")
                w.errors, w.spent = 0, w.spent + sum(used.values())
                if not answering.same_model(model, name):              # 이름을 알 수 없는 답도 쓰지 않는다
                    w.keep(w.other, {"key": key, "stage": self.stage, "model": name, "at": now(), **used})
                    if name and not used["input_tokens"] and detour < 2:          # 지금 다른 모델이 답한 것이 아니라 API가 저장해 둔 것이다. 그대로는 끝없이 돌아온다 (rules.md 3절)
                        continue
                    w.stopped = f"{model}을 불렀는데 {name or '이름 없는 모델'}이 답했다"
                    raise Halt(w.stopped)
                row = {"key": key, "stage": self.stage, "kind": "답" if "used" in json.dumps(settings) else "뽑기", "model": name, "stop": stop, "text": text, **used, "seconds": round(seconds, 2), "at": now()} | ({"detour": detour} if detour else {})
                w.saved[key] = row
                w.keep(w.path, row)
                return row


def probe(client):
    """최종 문항을 보내기 전에 어느 모델이 답하는지 짧은 글로 본다 → 멈춘 까닭. 다른 모델이 답한 것이 최종 문항의 답으로 API에 저장되는 것을 막는다."""
    try:
        for model in sorted({answering.MODEL, setting("understand", "MODEL")}):
            client.watch("확인").create(model=model, messages=[{"role": "user", "content": PROBE.format(at=datetime.now().isoformat())}], **answering.SETTINGS)
    except Halt as halt:
        return str(halt)
    return ""


# ---- 한 문항, 한 차례

def reached(evidence_of_gold, given, chunks):
    """정답의 근거마다 넘긴 글에 인용문이 들었는지. 주택목록 파일의 근거는 뺀다. 표에서 찾은 줄은 not_given으로 본다."""
    texts = [chunks[e["chunk_id"]] for e in given if e.get("chunk_id") in chunks]
    return [any(holds(c, e) for c in texts) for e in evidence_of_gold if "file" not in e]


def values_lost(item, text):
    """꼭 들어야 하는 금액, 날짜, 비율 가운데 글에 없는 것"""
    return unsupported("\n".join(item["must_include"]), [text])


def timing(watch, wall):
    """→ 응답 시간. 이어서 받은 문항은 앞에서 받은 답의 시간까지 더한다. API가 저장해 둔 답(입력 0)이 있으면 cached로 적어 시간에서 뺀다.
    오래 기다리다 끊겨 버린 시간(late)도 더한다. 그 뒤에 저장된 답이 돌아와도 빼지 않는다. 빼면 가장 느린 문항이 사라진다."""
    late = watch.whole.late
    return {"seconds": round(sum(c["seconds"] + late.get(c["key"], 0) for c in watch.calls) + max(0.0, wall - watch.waited), 2), "cached": any(not c["input_tokens"] and c["key"] not in late for c in watch.calls),
            "late": round(sum(late.get(c["key"], 0) for c in watch.calls), 2)}


def place_in(error):
    """→ `KeyError conversation.py:210`. 오류의 글과 폴더는 적지 않는다."""
    at = traceback.extract_tb(error.__traceback__)[-1]
    return f"{type(error).__name__} {Path(at.filename).name}:{at.lineno}"


def settle(error, watch, wall):
    """답을 만들다 난 오류 → 틀림으로 남길 줄. 답의 형식이 깨진 것은 바로 틀림이다. 이 PC의 오류는 굳히지 않고 멈춘다.
    코드가 멈춘 것은 한 번은 멈추기만 한다. 같은 명령을 다시 돌려, 저장한 답으로 같은 자리에서 또 멈추면 틀림으로 센다. 서비스에서도 답이 나오지 않기 때문이다."""
    broken = isinstance(error, json.JSONDecodeError) or type(error) is RuntimeError and str(error).startswith("답이 끝나지 않음")
    if not broken:
        if isinstance(error, (OSError, MemoryError)) or type(error) is RuntimeError:          # torch는 메모리가 모자라면 RuntimeError를 낸다
            raise Halt(f"이 PC의 오류: {place_in(error)}") from None
        why = f"코드가 멈춤({watch.stage} {watch.label}): {place_in(error)}"
        if why not in watch.whole.crashed:
            raise Halt(why) from None
    return {"error": f"{type(error).__name__}: {str(error)[:200]}", "calls": watch.calls, **timing(watch, wall)}


def take(item, state, watch, tools, chunks):
    """take_turn 한 번 → 남길 줄. 돌려주는 것의 이름이 조금 바뀌어도 멈추지 않게 없는 칸은 비워 둔다."""
    start = time.perf_counter()
    try:
        r = conversation.take_turn(item["question"], state, client=watch, **tools)
    except Exception as error:
        return settle(error, watch, time.perf_counter() - start)
    spent, log = timing(watch, time.perf_counter() - start), r.log
    if r.action == "held":
        raise Halt(f"떼어 둔 공고가 막혀 있다. {SWITCH}=1을 준다")
    evidence, prompt = log.get("evidence") or [], log.get("prompt") or ""
    get = lambda name: getattr(r, name, None) or []
    used = [evidence[n - 1] for n in (log.get("answer") or {}).get("used") or [] if 1 <= n <= len(evidence)]
    return {"action": r.action, "text": r.text, "ask": get("ask"), "doc_ids": get("doc_ids"), "sources": get("sources"), "no_page": sorted({e["doc_id"] for e in used if not e["pages"]}), "warnings": get("warnings"), "blocked": log.get("blocked") or [], "notes": get("notes"),
            "intent": log.get("intent"), "asked": (log.get("conditions") or {}).get("asked") or [], "heard": log.get("heard") or {}, "read_as": log.get("question"), "state": r.state,
            "evidence": [{k: v for k, v in e.items() if k != "text"} for e in evidence], "reached": reached(item["evidence"], evidence, chunks), "not_given": values_lost(item, prompt) if prompt else None,
            "statuses": [a.get("status") for a in log.get("answers") or []], "retry": log.get("retry"), "calls": watch.calls, **spent}


def take_simple(item, watch, searcher, titles, hide):
    """공고를 좁히지 않고 벡터 검색 상위 5개로 답 한 번. 되묻는 코드, 표, 기억, 다시 찾기가 없다."""
    start = time.perf_counter()
    allowed = [d for d in titles if d not in hide] if hide else None
    found = searcher.search(item["question"], SIMPLE["k"], allowed, SIMPLE["method"])
    prompt = answering.build_prompt(item["question"], found, titles, KNOWN)
    try:
        r = answering.write_answer(watch, prompt)
        used, _, _ = [found[n - 1][1] for n in dict.fromkeys(r["used"]) if 1 <= n <= len(found)], r["answer"], r["status"]
    except Exception as error:
        return settle(error, watch, time.perf_counter() - start)
    spent = timing(watch, time.perf_counter() - start)
    pages = {}
    for c in used:
        pages.setdefault(c["doc_id"], set()).update(c["pages"])
    evidence = [{"doc_id": c["doc_id"], "pages": c["pages"], "table": "", "chunk_id": c["chunk_id"]} for _, c in found]
    return {"action": ACTIONS.get(r["status"], r["status"]), "text": r["answer"], "ask": [], "doc_ids": list(pages), "sources": [{"doc_id": d, "name": titles[d], "pages": sorted(p)} for d, p in pages.items()],
            "warnings": unexplained(r["answer"], [prompt]), "blocked": [], "notes": [], "evidence": evidence, "reached": reached(item["evidence"], evidence, {c["chunk_id"]: c for _, c in found}),
            "not_given": values_lost(item, prompt), "statuses": [r["status"]], "retry": None, "calls": watch.calls, **spent}


# ---- 돌리기

def go(todo, work, client, workers):
    """todo를 차례대로 나눠 돌린다. 멈춘 까닭이 생기면 아직 시작하지 않은 것은 시작하지 않는다 → {번호: 멈춘 까닭}"""
    stops = {}

    def one(name_and_job):
        name, job = name_and_job
        if client.stopped:
            stops[name] = f"시작하지 않음: {client.stopped}"
            return
        try:
            work(job)
        except Halt as halt:
            stops[name] = str(halt)
            print(f"{name} 멈춤: {halt}", flush=True)
        except Exception as error:                                    # 이 도구의 잘못이다. 받은 답은 calls.jsonl에 있으니 나머지는 이어 간다
            stops[name] = f"도구의 오류: {place_in(error)}"
            print(f"{name} 멈춤: {stops[name]}", flush=True)

    with ThreadPoolExecutor(workers) as pool:
        list(pool.map(one, todo))
    return stops


def load_searcher(strategy=None):
    from notice_rag.search import Searcher
    searcher = Searcher.load(strategy) if strategy else Searcher.load()
    searcher.search("준비", 1)                                          # 모델을 읽는 시간은 응답 시간에 넣지 않는다
    return searcher


def run_questions(items, client, out, workers):
    path, done = out / OURS, {r["id"] for r in read(out / OURS)}
    searcher = load_searcher()
    chunks, tools = {c["chunk_id"]: c for c in searcher.bm25.chunks}, {"catalog": Catalog(as_of=AS_OF), "searcher": searcher, "hide": held_out()}
    order = in_order(items)

    def work(item):
        row = {"id": item["id"], "group": item["group"], "method": "ours", "order": order.index(item) + 1, "question": item["question"], **take(item, None, client.watch("문항", item["id"]), tools, chunks), "at": now()}
        with client.lock:
            client.keep(path, row)
        print(row["order"], row["id"], row.get("action", row.get("error")), f"{row['seconds']}초", f"{client.spent:,}", flush=True)

    return go([(i["id"], i) for i in order if i["id"] not in done], work, client, workers)


def run_baseline(items, client, out, workers):
    path, done = out / PLAIN, {r["id"] for r in read(out / PLAIN)}
    searcher, titles, hide = load_searcher(SIMPLE["strategy"]), answering.load_titles(), held_out()
    order = in_order(items)

    def work(item):
        row = {"id": item["id"], "group": item["group"], "method": "simple", "order": order.index(item) + 1, "question": item["question"], **take_simple(item, client.watch("단순", item["id"]), searcher, titles, hide), "at": now()}
        with client.lock:
            client.keep(path, row)
        print(row["order"], row["id"], row.get("action", row.get("error")), f"{row['seconds']}초", f"{client.spent:,}", flush=True)

    return go([(i["id"], i) for i in order if i["id"] not in done], work, client, workers)


def over(dialogue, rows):
    """그 대화를 끝까지 돌았는지. 코드가 멈춘 차례에서 대화는 끝나고, 남은 차례는 틀림으로 센다."""
    mine = [r for r in rows if r["id"] == dialogue["id"]]
    return len(mine) == len(dialogue["turns"]) or any("error" in r for r in mine)


def run_dialogues(dialogues, client, out, workers):
    """대화마다 앞 차례에서 코드가 만든 상태로 잇는다. 정답의 상태로 바로잡지 않는다. 멈춘 대화는 멈춘 차례부터 잇는다."""
    path, rows = out / TURNS, read(out / TURNS)
    searcher = load_searcher()
    chunks, tools = {c["chunk_id"]: c for c in searcher.bm25.chunks}, {"catalog": Catalog(as_of=AS_OF), "searcher": searcher, "hide": held_out()}
    promised = {}                                                     # 돌고 있는 대화가 더 쓸 어림. 통째로 들어갈 대화만 시작한다

    def work(d):
        mine = [r for r in rows if r["id"] == d["id"]]
        need = (len(d["turns"]) - len(mine)) * PER_TURN
        with client.lock:
            if client.left() - sum(promised.values()) < need:
                raise Halt(f"남은 토큰 {client.left():,}으로는 이 대화(어림 {need:,})가 통째로 들어가지 않는다")
            promised[d["id"]] = need
        try:
            state = mine[-1]["state"] if mine else None
            for n in range(len(mine) + 1, len(d["turns"]) + 1):
                t = d["turns"][n - 1]
                item = {"question": t["user"], "evidence": t.get("evidence") or [], "must_include": t["must_include"]}
                row = {"id": d["id"], "turn": n, "expect": t["expect"], "user": t["user"], **take(item, state, client.watch("대화", f"{d['id']}/{n}"), tools, chunks), "at": now()}
                with client.lock:
                    client.keep(path, row)
                    promised[d["id"]] -= PER_TURN
                print(f"{d['id']}/{n}", row.get("action", row.get("error")), f"{row['seconds']}초", f"{client.spent:,}", flush=True)
                if "error" in row:
                    return
                state = json.loads(json.dumps(row["state"], ensure_ascii=False))
        finally:
            promised.pop(d["id"], None)

    return go([(d["id"], d) for d in dialogues if not over(d, rows)], work, client, workers)


# ---- 고정

def setting(module, name):
    return getattr(import_module(f"{'preprocessing' if module == 'chunking' else 'notice_rag'}.{module}"), name, None)


def measured():
    """지금의 코드, 자료, 설정 → dict. 커밋된 것으로 센다. 색인은 git에 없어 기록(index.csv)과 견준다."""
    from notice_rag import index
    rows = {k: r for k, r in index.read_manifest().items() if k[0] in {setting("chunking", "DEFAULT_STRATEGY"), SIMPLE["strategy"]}}
    wrong, close = index.check(rows)
    calls = {name: {k: v for k, v in (setting(*at) or {}).items() if k != "output_config"} | {"effort": ((setting(*at) or {}).get("output_config") or {}).get("effort")} for name, at in CALLS_WITH.items()}
    return {"as_of": AS_OF.isoformat(), "trees": {t: git("rev-parse", f"HEAD:{t}").decode().strip() for t in TREES},
            "files": {f: sha(git("cat-file", "blob", f"HEAD:{f}")) for f in FILES}, "settings": {name: setting(*at) if setting(*at) is not None else "없음" for name, at in SETTINGS.items()}, "calls": calls,
            "prompts": {f"{m}.{n}": sha((setting(m, n) or "").encode()) for m, n in PROMPTS}, "simple": SIMPLE,
            "index": {"checked": f"{'·'.join(sorted({k[0] for k in rows}))} {len(rows)}개", "wrong": wrong, "vectors_differ": close},
            "environment": {"system": f"{platform.system()} {platform.machine()}", "python": platform.python_version(), **{p: version(p) for p in ("anthropic", "torch", "transformers", "sentence-transformers", "numpy")}}}


def not_committed():
    """고정할 자리에서 커밋한 것과 다른 파일과, git이 모르는 코드. 이 폴더에 생기는 결과 파일은 보지 않는다."""
    lines = git("status", "--porcelain", "--", *TREES, *FILES, "eval").decode().splitlines()
    return [f"커밋하지 않은 것: {line}" for line in lines if not line.startswith("??")] + [f"git이 모르는 코드: {line}" for line in lines if line.startswith("??") and line.endswith(".py") and "__pycache__" not in line]


def problems_of(found):
    """고정하기 전에 고쳐야 할 것"""
    out = not_committed() + [f"색인이 기록과 다르다: {w}" for w in found["index"]["wrong"]] + [f"설정의 이름이 바뀌었다: {k} {SETTINGS[k]}" for k, v in found["settings"].items() if v == "없음"]
    if not found["index"]["checked"].endswith(f" {2 * len(answering.load_titles())}개"):
        out.append(f"색인의 기록이 공고마다 두 벌이 아니다: {found['index']['checked']}")
    ours, plain = found["calls"]["답"], found["calls"]["단순한 RAG의 답"]
    out += [] if ours == plain else [f"두 방법의 답 쓰기 설정이 다르다: {ours} / {plain}"]
    return out + ([] if found["settings"]["단순한 RAG가 넘기는 글"] == SIMPLE["k"] else ["단순한 RAG가 넘기는 글이 5개가 아니다"])


def differences(a, b, at=""):
    if isinstance(a, dict) and isinstance(b, dict):
        return [d for k in sorted({*a, *b}) for d in differences(a.get(k), b.get(k), f"{at}.{k}" if at else k)]
    return [] if a == b else [f"{at}: 고정한 것 {str(a)[:80]}, 지금 {str(b)[:80]}"]


def frozen_problems(out, committed=True):
    """고정한 것과 지금이 다르면 그 까닭들"""
    path = out / FROZEN
    if not path.exists():
        return ["frozen.json이 없다. prepare를 먼저 돌린다"]
    if committed:
        try:
            if git("cat-file", "blob", f"HEAD:{path.relative_to(ROOT).as_posix()}") != lf(path.read_bytes()):
                return ["frozen.json이 커밋한 것과 다르다"]
        except subprocess.CalledProcessError:
            return ["frozen.json을 커밋하지 않았다. 고정한 커밋을 먼저 남긴다"]
    saved = json.loads(path.read_text(encoding="utf-8"))
    return (not_committed() if committed else []) + differences({k: v for k, v in saved.items() if k not in ("frozen_on", "code_commit", "cap", "workers", "tool_fixes")}, json.loads(json.dumps(measured(), ensure_ascii=False)))


def stop_if(problems):
    if problems:
        raise SystemExit("멈춘다:\n" + "\n".join(f"- {p}" for p in problems))


def prepare(place, cap, workers):
    path = place.out / FROZEN
    if place.final and (any((place.out / n).exists() for n in (OURS, PLAIN, TURNS, CALLS, OTHER, FAILS)) or any((ROOT / n).exists() for n in FINAL.values())):
        raise SystemExit("멈춘다: 이미 문항을 열었거나 답을 받았다. 다시 고정하지 않는다")
    import grade  # noqa: F401  세는 코드까지 불리는지 답을 받기 전에 본다
    import report
    report.talks()
    found = measured()
    problems = problems_of(found) + ([f"한도 {cap:,}로는 우리 방법의 50문항을 끝낼 수 없다. {LEAST:,} 이상일 때 시작한다"] if cap < LEAST else [])
    if place.final:
        stop_if(problems)
    saved = {"frozen_on": now(), "code_commit": git("rev-parse", "HEAD").decode().strip(), "cap": cap, "workers": workers, **found}
    path.write_text(json.dumps(saved, ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n")
    print("\n".join([*(f"- 고정하기 전에 고칠 것: {p}" for p in problems), f"코드 커밋 {saved['code_commit'][:10]}, 색인 {found['index']['checked']} 기록과 같음 {not found['index']['wrong']}, 벡터의 해시만 다른 것 {len(found['index']['vectors_differ'])}개",
                     f"설정: {found['settings']}", f"답 쓰기: {found['calls']['답']}", f"적은 곳: {path}. 이 파일을 커밋해야 문항을 열 수 있다"]))


def fix_tool(place, why):
    """연 뒤에 도구가 멈춰 고쳤을 때만 쓴다. 이 폴더의 세 도구 말고 하나라도 달라졌으면 받지 않는다. 까닭과 바뀐 파일을 frozen.json에 남긴다."""
    path, tools = place.out / FROZEN, [f"files.experiments/final/{n}" for n in ("run.py", "grade.py", "report.py")]
    saved, found = json.loads(path.read_text(encoding="utf-8")), json.loads(json.dumps(measured(), ensure_ascii=False))
    changed = differences({k: saved.get(k) for k in found}, found)
    stop_if(not_committed() + [f"도구가 아닌 것이 달라졌다: {d}" for d in changed if d.split(": ")[0] not in tools] + ([] if changed else ["달라진 도구가 없다"]))
    note = {"at": now(), "why": why, "commit": git("rev-parse", "HEAD").decode().strip()[:10], "changed": [d.split(": ")[0].split("/")[-1] for d in changed], "answers_then": {n: len(read(place.out / n)) for n in (OURS, TURNS, PLAIN)}}
    path.write_text(json.dumps({**saved, **found, "tool_fixes": [*saved.get("tool_fixes", []), note]}, ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n")
    print(f"도구 {', '.join(note['changed'])}를 고친 것을 적었다. frozen.json을 커밋해야 이어서 돌릴 수 있다")


def open_sealed(place):
    """봉인한 가지에서 꺼내 해시를 먼저 맞추고, 같을 때만 파일로 둔다. 내용은 보이지 않는다."""
    if not place.final:
        raise SystemExit("--practice에서는 봉인한 문항을 열지 않는다")
    stop_if(frozen_problems(place.out))
    sealed = json.loads(SEALED.read_text(encoding="utf-8"))
    try:
        git("rev-parse", "--verify", "--quiet", f"refs/heads/{sealed['branch']}")
    except subprocess.CalledProcessError:                             # 가지 하나만 복제한 저장소다
        raise SystemExit(f"멈춘다: 봉인한 가지가 이 저장소에 없다. git fetch origin {sealed['branch']}:{sealed['branch']}를 먼저 돌린다") from None
    data = {name: git("show", f"{sealed['branch']}:{name}") for name in FINAL.values()}
    stop_if([f"{name}의 해시가 다르다" for name, d in data.items() if sha(d) != sealed["files"][name]["sha256"]])
    for name, d in data.items():
        (ROOT / name).write_bytes(d)
    questions, dialogues = (read(ROOT / FINAL[k]) for k in ("questions", "dialogues"))
    counts = {g: sum(q["group"] == g for q in questions) for g in "ABCD"}
    want = sealed["files"]
    stop_if([] if (len(questions), len(dialogues), sum(len(d["turns"]) for d in dialogues)) == (want[FINAL["questions"]]["questions"], want[FINAL["dialogues"]]["dialogues"], want[FINAL["dialogues"]]["turns"]) else ["문항의 수가 기록과 다르다"])
    print(f"해시가 같다. 문항 {len(questions)}개 {counts}, 대화 {len(dialogues)}개, 말 {sum(len(d['turns']) for d in dialogues)}번. {', '.join(FINAL.values())}에 두었다")


# ---- 명령

def place_of(practice):
    """→ 결과를 둘 곳과 문항. practice를 주면 개발 문항으로 돌고, 결과는 저장소 밖에만 둔다."""
    if practice is None:
        return SimpleNamespace(final=True, out=HERE, questions=ROOT / FINAL["questions"], dialogues=ROOT / FINAL["dialogues"])
    out = Path(practice).resolve()
    if out.is_relative_to(ROOT):
        raise SystemExit("--practice의 폴더는 저장소 밖에 둔다")
    out.mkdir(parents=True, exist_ok=True)
    return SimpleNamespace(final=False, out=out, questions=ROOT / DEV["questions"], dialogues=ROOT / DEV["dialogues"])


def status(place):
    items, dialogues = open_items(place.questions), open_items(place.dialogues)
    calls, other, turns = read(place.out / CALLS), read(place.out / OTHER), read(place.out / TURNS)
    print(f"우리 방법 {len(read(place.out / OURS))}/{len(items)}, 대화 {sum(over(d, turns) for d in dialogues)}/{len(dialogues)}(말 {len(turns)}번), 단순한 RAG {len(read(place.out / PLAIN))}/{len(items)}")
    print("쓴 토큰 " + ", ".join(f"{s} {tokens(c for c in calls if c['stage'] == s):,}" for s in STAGES) + f", 다른 모델의 답 {tokens(other):,}, 모두 {tokens(calls) + tokens(other):,}. 끊긴 부름 {len(read(place.out / FAILS))}번")


def main(argv=None, api=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("what", choices=("prepare", "open", "questions", "dialogues", "baseline", "status"))
    parser.add_argument("--env-file", type=Path)
    parser.add_argument("--cap", type=int, help=f"이 평가에서 쓸 토큰의 한도. 앞에 쓴 것도 센다. 기본은 고정한 값({CAP:,})")
    parser.add_argument("--workers", type=int)
    parser.add_argument("--practice", metavar="폴더", help="tune 문항과 개발 대화로 해 본다. 저장소 밖의 폴더")
    parser.add_argument("--ids", nargs="*", help="--practice에서만 쓴다")
    parser.add_argument("--tool-fix", metavar="까닭", help="prepare에서만. 연 뒤에 도구가 멈춰 고쳤으면 까닭과 함께 다시 적는다 (rules.md 3절)")
    args = parser.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8")
    place = place_of(args.practice)
    if args.what == "prepare":
        return fix_tool(place, args.tool_fix) if args.tool_fix else prepare(place, args.cap or CAP, args.workers or WORKERS)
    if args.what == "open":
        return open_sealed(place)
    if place.final:
        stop_if((["최종 문항은 골라서 돌리지 않는다"] if args.ids else []) + frozen_problems(place.out) + sealed_problems())
    mend(place.out)
    items, dialogues = open_items(place.questions, args.ids), open_items(place.dialogues, args.ids)
    if args.what == "status":
        return status(place)
    frozen = json.loads((place.out / FROZEN).read_text(encoding="utf-8")) if (place.out / FROZEN).exists() else {}
    cap, workers = args.cap or frozen.get("cap") or CAP, args.workers or frozen.get("workers") or WORKERS
    if place.final:
        stop_if([f"{SWITCH}=1을 이 명령에 준다"] if held_out() or os.environ.get(SWITCH) != "1" else [])
        stop_if([f"함께 부르는 수가 고정한 것({frozen['workers']})과 다르다. 응답 시간이 달라진다"] if workers != frozen["workers"] else [])
    elif held_out() != listed():
        raise SystemExit(f"--practice에서는 떼어 둔 공고를 열지 않는다. {SWITCH}를 지운다")
    # SDK가 스스로 두 번 더 보내는 것을 끈다. 다시 보내는 것은 이 도구의 이어 받기에만 맡기고 모두 센다
    client = Client(api or (answering.make_client(args.env_file).with_options(max_retries=0) if args.env_file else None), place.out, cap)
    ours, turns = {r["id"] for r in read(place.out / OURS)}, read(place.out / TURNS)
    if args.what != "questions" and {i["id"] for i in items} - ours and not (args.ids and not place.final):
        raise SystemExit("멈춘다: 우리 방법의 문항을 먼저 끝낸다")
    if args.what == "dialogues" and place.final and (rest := {i["id"] for i in items} - {r["id"] for r in read(place.out / PLAIN)}):
        raise SystemExit(f"멈춘다: 단순한 RAG를 먼저 끝낸다. 남은 문항 {len(rest)}개")
    left = {"questions": [i for i in items if i["id"] not in ours], "dialogues": [d for d in dialogues if not over(d, turns)], "baseline": [i for i in items if i["id"] not in {r["id"] for r in read(place.out / PLAIN)}]}[args.what]
    if not left:
        raise SystemExit("이미 끝까지 돌렸다. 한 번만 돌리므로 다시 받지 않는다")
    before, saved = client.spent, len(client.saved)
    started, runner = now(), {"questions": run_questions, "dialogues": run_dialogues, "baseline": run_baseline}[args.what]
    if client.client and (why := probe(client)):
        stops = {"확인": why}
        print(f"문항을 하나도 보내지 않고 멈춘다: {why}")
    else:
        stops = runner(dialogues if args.what == "dialogues" else items, client, place.out, workers)
    row = {"what": args.what, "from": started, "to": now(), "head": git("rev-parse", "HEAD").decode().strip()[:10], "cap": cap, "workers": workers, "todo": len(left), "stopped": stops, "calls": len(client.saved) - saved, "tokens": client.spent - before}
    try:
        append(place.out / RUNS, row)
    except OSError as error:
        print(f"**{RUNS}에 쓰지 못했다({type(error).__name__}). 이 줄을 손으로 더한다:** {json.dumps(row, ensure_ascii=False)}")
    why = client.stopped or "; ".join(sorted(set(stops.values()))[:5])
    print(f"\n{args.what}: 할 것 {len(left)}, 멈춘 것 {len(stops)}. 새로 부른 것 {len(client.saved) - saved}번, {client.spent - before:,}토큰. 모두 합쳐 {client.spent:,}/{client.cap:,}" + (f"\n멈춘 까닭: {why}\n같은 명령을 다시 돌리면 멈춘 것만 이어서 받는다. `코드가 멈춤`은 다시 돌려 같은 자리에서 또 멈추면 틀림으로 굳는다. 도구의 잘못이면 그 전에 고친다" if stops else ""))
    status(place)
    return 1 if stops else 0


if __name__ == "__main__":
    sys.exit(main())
