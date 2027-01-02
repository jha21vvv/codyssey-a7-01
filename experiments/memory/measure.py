"""이어지는 대화를 돌리고 상태를 센다. 세는 법은 rules.md에 있다.

    python experiments/memory/measure.py merge                                       # 가. 정답의 said로 합치기만 잰다. LLM을 부르지 않는다
    python experiments/memory/measure.py size                                        # 지어낸 30번짜리 대화 둘의 상태 크기
    python experiments/memory/measure.py count --env-file 설정_파일                    # 부르지 않고 입력 토큰만 센다
    python experiments/memory/measure.py run turns.jsonl --env-file 설정_파일          # 나와 다. 말에서 답까지 돌리고 차례마다 적는다
    python experiments/memory/measure.py run again.jsonl --reuse turns_first.jsonl [--live dlg-05 --live-answers dlg-07/1 --env-file …]          # 저장한 답이 없는 차례는 앞에서 뽑은 것을 다시 쓴다
    python experiments/memory/measure.py report turns.jsonl                          # 적어 둔 것을 센다
    python experiments/memory/measure.py show turns.jsonl dlg-01                     # 대화를 본다

--dialogues로 다른 대화를 준다. 답은 --answers에 적은 대화만 받고(기본은 rules.md에서 정한 6개), 나머지는 답했다고 치고 상태만 잇는다. LLM의 답은 calls.jsonl에 저장하고 같은 입력은 다시 부르지 않는다.
떼어 둔 공고 13개는 LLM에 넘기지 않는다.
"""
import argparse
import hashlib
import json
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "eval")]
from notice_rag import conversation  # noqa: E402
from notice_rag.asking import MAX_ASKS, NOTICE, SHOW, Decision  # noqa: E402
from notice_rag.memory import LIMIT, empty, next_state, read_state, remember, size, view  # noqa: E402
from notice_rag.notices import Catalog  # noqa: E402
from notice_rag.understand import APPLICANT, FOLLOW, FOLLOW_SETTINGS, MODEL, PROMPT, SETTINGS, make_client, normalize  # noqa: E402
from score_conditions import as_list, grade, match, owners, same_value  # noqa: E402

AS_OF, WORKERS, CAP = date(2027, 1, 1), 3, 500_000
ANSWERED = ("dlg-03", "dlg-04", "dlg-05", "dlg-06", "dlg-07", "dlg-10")          # 답까지 받을 대화. 결과를 보기 전에 정했다
CALLS, DIALOGUES = HERE / "calls.jsonl", ROOT / "eval/dev_dialogues.jsonl"
FINAL = json.loads((ROOT / "eval/final_notices.json").read_text(encoding="utf-8"))
HELD = set(FINAL["final"].values()) | set(FINAL["held_out_with_them"])
MISSING = {"단지(공릉 행복주택 또는 공릉 신혼희망타운)": "공고", "Ⅰ인지 Ⅱ(전세형)인지": "공고", "자녀의 나이(또는 임신 여부)": "자녀", "자녀가 태어난 때": "자녀", "무주택 여부": "무주택 여부",
           "배우자의 소득": "배우자의 소득", "가구원 수(자녀 수)": "가구원 수"}
WIDER = {"배우자의 소득": "소득", "가구원 수": "소득"}          # `소득`을 묻는 말에 함께 들어 있다
FIELDS = {"age": "나이", "group": "계층", "housing": "무주택 여부", "residence": "거주지", "marital": "혼인 여부", "married_for": "혼인신고일", "children": "자녀", "child_age": "자녀",
          "income": "소득", "savings": "청약통장"}
read = lambda path: [json.loads(line) for line in Path(path).read_text(encoding="utf-8").splitlines() if line.strip()] if Path(path).exists() else []


def write(path, rows):
    Path(path).write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8", newline="\n")


class SavedClient:
    """같은 입력이면 저장해 둔 답을 돌려준다. 쓴 토큰이 한도를 넘으면 더 부르지 않는다. 입력의 글은 저장하지 않고 열쇠만 둔다."""

    def __init__(self, client=None, path=CALLS, workers=WORKERS):
        self.client, self.path, self.messages, self.lock, self.workers = client, path, self, threading.Lock(), workers
        self.saved = {r["key"]: r for r in read(path)}
        self.new = []

    def total(self):
        return sum(r["input_tokens"] + r["output_tokens"] for r in self.saved.values())

    def create(self, model, messages, **settings):
        key = hashlib.sha256(json.dumps([model, settings, messages], ensure_ascii=False, sort_keys=True).encode()).hexdigest()[:16]
        if key not in self.saved:
            if self.client is None:
                raise LookupError("저장해 둔 답이 없다. --env-file을 준다")
            if self.total() > CAP - 6_000 * self.workers:
                raise RuntimeError(f"토큰 한도에 닿았다: {self.total():,}")
            start = time.perf_counter()
            m = self.client.messages.create(model=model, messages=messages, **settings)
            row = {"key": key, "kind": "답" if "need" in json.dumps(settings) else "뽑기", "stop": m.stop_reason, "text": next((b.text for b in m.content if b.type == "text"), ""),
                   "input_tokens": m.usage.input_tokens, "output_tokens": m.usage.output_tokens, "seconds": round(time.perf_counter() - start, 2)}
            with self.lock:
                self.saved[key] = row
                self.new.append(row)
                with open(self.path, "a", encoding="utf-8", newline="\n") as f:
                    f.write(json.dumps(row, ensure_ascii=False) + "\n")
        r = self.saved[key]
        return SimpleNamespace(stop_reason=r["stop"], content=[SimpleNamespace(type="text", text=r["text"])], usage=SimpleNamespace(input_tokens=r["input_tokens"], output_tokens=r["output_tokens"]))


class ReusingClient:
    """대화 하나를 이을 때 쓴다. 같은 입력의 답이 있으면 그것을, 없으면 앞의 실행에서 그 차례에 뽑은 것을 돌려준다. LLM은 live(뽑기)와 wanted(답을 새로 받을 차례의 번호)에 든 것만 부른다.

    앞의 실행에서 뽑은 것은 지금과 다른 상태를 보고 뽑은 것이라, 이렇게 이은 수는 합치는 코드를 고친 효과만 보여 준다.
    """

    def __init__(self, saved, rows, live, wanted=()):
        self.saved, self.rows, self.live, self.wanted, self.messages, self.turn, self.how = saved, rows, live, wanted, self, -1, []

    def create(self, model, messages, **settings):
        answering = "need" in settings["output_config"]["format"]["schema"]["properties"]
        self.turn += not answering
        name = "답" if answering else "뽑기"
        try:
            message = self.saved.create(model, messages, **settings) if (self.turn + 1 in self.wanted if answering else self.live) else SavedClient.create(SimpleNamespace(client=None, saved=self.saved.saved), model, messages, **settings)
            self.how.append(name + ": 받은 것")
            return message
        except LookupError:
            pass
        self.how.append(name + ": " + ("없음" if answering else "앞의 것을 다시 씀"))
        if answering:
            raw = {"answer": "", "used": [], "status": "answered", "need": []}
        else:
            h = self.rows[self.turn]["heard"]
            raw = {k: h[k] for k in ("intent", "asked", "search", "applicant")}
            raw |= {"question": h.get("question") or "", "who": h.get("who") or "본인", "about": h.get("about") or "same", "picked": h.get("picked") or [], "more": [" ".join(m) for m in h.get("more") or []], "drop": []}
        return SimpleNamespace(stop_reason="end_turn", content=[SimpleNamespace(type="text", text=json.dumps(raw, ensure_ascii=False))], usage=SimpleNamespace(input_tokens=0, output_tokens=0))


# ---- 정답에서 칸 나누기

def loose(state, extra):
    """틀린 것으로 세지 않는 칸 (rules.md 3절)"""
    people = {(w, f) for w, f, _ in state["applicant"]}
    out = [[w, "gender", ["남", "여"]] for w in ("본인", "배우자", "부모", "자녀", "기타")] + list(extra)
    if any(f == "married_for" for _, f in people) or any(f == "group" and v == "신혼부부" for _, f, v in state["applicant"]):
        out.append(["본인", "marital", "기혼"])
    if any(f == "child_age" for _, f in people):
        out.append(["본인", "children", [f"{n}명" for n in range(1, 6)]])
    return out


def same_cell(a, b):
    """같은 사람(같은 공고)의 같은 필드인지"""
    return a[1] == b[1] and (b[0] in owners(a[1], a[0]) if not isinstance(a[0], int) else a[0] == b[0])


same = lambda a, b: same_cell(a, b) and bool({same_value(a[1], v) for v in as_list(a[2])} & {same_value(b[1], v) for v in as_list(b[2])})
cells = lambda state: [tuple(c) for c in state["search"] + state["applicant"]]


def parts_of(dialogue):
    """차례마다 어느 칸이 어느 재기에 드는지 정답에서 정한다."""
    out, before, extra = [], None, []
    for t in dialogue["turns"]:
        said, now, old = cells(t["said"]), cells(t["state"]), cells(before["state"]) if before else []
        extra = extra + (t.get("maybe") or [])
        reply = bool(before) and before["expect"] == "need_info"
        away = bool(before) and not reply and set(t["doc_ids"]) != set(before["doc_ids"])
        out.append({"carried": [c for c in now if not any(same(c, s) for s in said)], "away": away, "reply": reply, "maybe": loose(t["state"], extra),
                    "changed": [] if away else [(s, o) for s in said for o in old if same_cell(s, o) and not same(s, o) and not any(same(o, c) for c in now)],
                    "drop": [o for o in old if not any(same(o, c) for c in now)] if away else [],
                    "stay": [c for c in now if any(same(c, o) for o in old) and not any(same(c, s) for s in said)] if away else []})
        before = t
    return out


def state_cells(state):
    return [(r["notice"], r["field"], r["value"]) for r in state["search"]] + [(r["whose"], r["field"], r["value"]) for r in state["applicant"]]


def grade_state(turn, part, state):
    """→ {marks: 틀린 것 [종류, 정답, 나온 것], …}. 공고의 번호는 가장 잘 맞는 순서로 견준다."""
    gold = {"intent": ["x"], "asked": [], "search": turn["state"]["search"], "applicant": turn["state"]["applicant"], "maybe": part["maybe"]}
    marks = grade(gold, {"intent": "x", "asked": [], "search": state["search"], "applicant": state["applicant"]})["marks"]
    right = [m[1] for m in marks if m[0] == "맞음"]
    ours = state_cells(state)
    has = lambda c: any(list(c) == list(r) for r in right)
    mixed = [o for o in ours if o[0] == "본인" and any(same_value(o[1], o[2]) == same_value(g[1], g[2]) and g[1] == o[1] for g in cells(turn["state"]) if g[0] in ("부모", "자녀", "배우자", "기타"))
             and not any(same(g, o) for g in cells(turn["state"]))]
    wrong = [["남음" if m[0] == "지어냄" else m[0], m[1], m[2]] for m in marks if m[0] != "맞음"]
    return {"right": len(right), "wrong": wrong, "carried": [sum(map(has, part["carried"])), len(part["carried"])],
            "changed": [sum(has(s) and not any(same(o, x) for x in ours) for s, o in part["changed"]), len(part["changed"])],
            "drop": [sum(not any(same(o, x) for x in ours) for o in part["drop"]), len(part["drop"])], "stay": [sum(map(has, part["stay"])), len(part["stay"])], "mixed": len(mixed)}


# ---- 가. 합치기만

def as_heard(turn, part, before):
    """정답의 said를 뽑은 것처럼 만든다. 화제가 바뀌었는지는 정답 공고로 정한다."""
    return {"intent": "notice_content", "asked": ["일정"], "search": [{"notice": n, "field": f, "value": v, "source_text": ""} for n, f, v in turn["said"]["search"]],
            "applicant": [{"whose": w, "field": f, "value": v, "source_text": ""} for w, f, v in turn["said"]["applicant"]], "question": "물음", "who": before["question"]["who"],
            "about": "other" if part["away"] else "same", "picked": [], "more": [], "drop": []}


def as_decided(turn):
    if turn["expect"] == "need_info":
        ask = list(dict.fromkeys(MISSING[m] for m in turn["missing"]))
        return Decision("ask", {1: turn["doc_ids"]}, ask=ask, ask_count=1, asked_fields=ask, focus=[] if NOTICE in ask else turn["doc_ids"], intent="notice_content")
    return Decision("answer", {1: turn["doc_ids"]}, focus=turn["doc_ids"], intent="notice_content")


def merge_only(dialogues, catalog):
    rows = []
    for d in dialogues:
        state = empty()
        for n, (turn, part) in enumerate(zip(d["turns"], parts_of(d)), 1):
            memory = remember(state, as_heard(turn, part, state), turn["user"], catalog)
            state, _ = next_state(state, memory, as_decided(turn))
            state, lost = read_state(json.dumps(state), catalog)
            rows.append({"id": d["id"], "turn": n, "state": state, "size": size(state), "lost": lost, "prompt": view(state, catalog), **grade_state(turn, part, state)})
    return rows


# ---- 나와 다

def run_dialogue(d, tools, answers):
    state, rows = None, []
    client = tools["client"]
    for n, (turn, part) in enumerate(zip(d["turns"], parts_of(d)), 1):
        row = {"id": d["id"], "turn": n, "user": turn["user"], "answered": answers}
        before = len(getattr(client, "how", []))
        try:
            r = conversation.take_turn(turn["user"], state, hide=HELD, write=answers, **tools)
        except Exception as error:                                     # 한 차례가 멈추면 그 대화는 거기서 끝난다. 남은 차례는 모두 틀린 것으로 센다
            rows.append({**row, "error": f"{type(error).__name__}: {str(error)[:200]}"})
            break
        heard = r.log["heard"]
        if hasattr(client, "how"):
            row["how"] = client.how[before:]
        again = rows[-1] if rows and "error" not in rows[-1] else None
        rows.append({**row, "action": r.action, "text": r.text, "ask": r.ask, "doc_ids": r.doc_ids, "sources": r.sources, "warnings": r.warnings, "notes": r.notes, "question": r.log["question"],
                     "intent": r.log["intent"], "asked": r.log["conditions"]["asked"], "heard": {k: heard[k] for k in ("intent", "asked", "search", "applicant", "question", "who", "about", "picked", "more", "drop", "dropped", "retried") if k in heard},
                     "evidence": r.log.get("evidence", []), "state": r.state, "size": size(r.state), "raw_in_state": turn["user"] in json.dumps(r.state, ensure_ascii=False),
                     "tokens": [heard["input_tokens"] + r.log.get("answer", {}).get("input_tokens", 0), heard["output_tokens"] + r.log.get("answer", {}).get("output_tokens", 0)],
                     "calls": 1 + heard["retried"] + ("answer" in r.log), "resumed": again and again["intent"] == r.log["intent"] and set(again["asked"]) <= set(r.log["conditions"]["asked"]),
                     **grade_state(turn, part, r.state)})
        state = json.loads(json.dumps(r.state))
    return rows


def asked_right(turn, row):
    """→ 되묻기의 이름. 답을 쓰는 LLM이 물은 것은 항목의 이름만으로는 다 알 수 없어 채점하는 AI가 다시 본다."""
    want, got = {MISSING.get(m, "모름:" + m) for m in turn["missing"]}, set(row["ask"])
    if turn["expect"] != "need_info":
        return "쓸데없이 되물음" if row["action"] == "ask" else "바르게 답으로 감"
    return "안 물음" if row["action"] != "ask" else "바르게 되물음" if all(w in got or WIDER.get(w) in got for w in want) else "모자라게 물음"


def repeats(turn, row):
    """정답의 상태에 이미 있는데 물은 것. 신청하는 사람의 것만 본다."""
    who = row["state"]["question"]["who"]
    have = {FIELDS[f] for w, f, _ in turn["state"]["applicant"] if f in FIELDS and w in ({who, "가구"} if who != "배우자" else {"본인", "배우자", "가구"})}
    wanted = {MISSING.get(m) for m in turn["missing"]}
    return sorted(set(row["ask"]) & have - wanted) if row["action"] == "ask" else []


def report(dialogues, rows):
    turns = {(d["id"], n): (t, p) for d in dialogues for n, (t, p) in enumerate(zip(d["turns"], parts_of(d)), 1)}
    done = {(r["id"], r["turn"]): r for r in rows if "error" not in r}
    missed = [k for k in turns if k not in done]
    total = lambda name: [sum(r[name][i] for r in done.values()) for i in (0, 1)]
    ratio = lambda pair: f"{pair[0]}/{pair[1]}" + (f" ({pair[0] / pair[1]:.0%})" if pair[1] else "")
    print(f"차례 {len(turns)}개, 돌지 못한 것 {len(missed)}개{': ' + str(missed) if missed else ''}\n")
    print("| 재는 것 | 수 |\n|---|---:|")
    print(f"| 온전한 차례 | {sum(not r['wrong'] for r in done.values())}/{len(turns)} |")
    kinds = lambda some: ", ".join(f"{k} {sum(w[0] == k for w in some)}" for k in ("값이 틀림", "놓침", "남음"))
    print(f"| 맞은 칸 | {sum(r['right'] for r in done.values())}/{sum(len(cells(t['state'])) for t, _ in turns.values())} |")
    print(f"| 틀린 칸(차례마다 셈) | {kinds([w for r in done.values() for w in r['wrong']])} |")
    first = [w for (i, n), r in done.items() for w in r["wrong"] if w not in (done[i, n - 1]["wrong"] if (i, n - 1) in done else [])]
    print(f"| 틀린 칸(처음 생긴 때만) | {kinds(first)} |")
    for name, label in (("carried", "앞에 말한 조건을 뒤에서 씀"), ("changed", "바꾼 조건"), ("drop", "화제를 바꿈: 버릴 것"), ("stay", "화제를 바꿈: 남길 것")):
        print(f"| {label} | {ratio(total(name))} |")
    print(f"| 가족의 값이 섞임 | {sum(r['mixed'] for r in done.values())} |")
    if any("action" in r for r in done.values()):
        both = [(turns[k][0], turns[k][1], r) for k, r in done.items()]
        resumed = [bool(r["resumed"]) and set(r["doc_ids"]) == set(t["doc_ids"]) and r["action"] != "chat" and "궁금한 것" not in r["ask"] for t, p, r in both if p["reply"]]
        print(f"| 되물음에 답한 것이 이어짐 | {ratio([sum(resumed), len(resumed)])} |")
        names = [asked_right(t, r) for t, _, r in both]
        for name in ("바르게 되물음", "모자라게 물음", "안 물음", "쓸데없이 되물음"):
            print(f"| {name} | {names.count(name)} |")
        print(f"| 또 물음 | {sum(bool(repeats(t, r)) for t, _, r in both)} |")
        print(f"| 공고를 잘못 정함(답으로 간 차례) | {sum(r['action'] != 'ask' and set(r['doc_ids']) != set(t['doc_ids']) for t, _, r in both)} |")
        got = [r for *_, r in both if r["evidence"] and "답: 없음" not in r.get("how", [])]          # 앞의 것을 다시 쓴 실행에는 받지 않은 답이 있다
        print(f"| 근거에 없는 값을 말한 답 | {sum(bool(r['warnings']) for r in got)}/{len(got)} |")
        if any("how" in r for *_, r in both):
            how = [h for *_, r in both for h in r.get("how", [])]
            print(f"| 앞의 실행에서 뽑은 것을 다시 쓴 차례 / 답을 새로 받지 않은 차례 | {how.count('뽑기: 앞의 것을 다시 씀')} / {how.count('답: 없음')} |")
        print(f"| 사용자의 말이 그대로 든 상태 | {sum(r['raw_in_state'] for *_, r in both)} |")
        print(f"| LLM을 부른 횟수: 한 차례에 가장 많이 | {max(r['calls'] for *_, r in both)} (다시 시킴 {sum(r['heard']['retried'] for *_, r in both)}) |")
        print(f"| 토큰(입력 / 출력) | {sum(r['tokens'][0] for *_, r in both):,} / {sum(r['tokens'][1] for *_, r in both):,} |")
    print(f"| 상태의 크기: 가장 큰 것 / 중앙 | {max(r['size'] for r in done.values()):,} / {sorted(r['size'] for r in done.values())[len(done) // 2]:,} (한도 {LIMIT:,}) |")
    print("\n### 어긋난 차례")
    for k, r in done.items():
        t, p = turns[k]
        bad = [f"{w[0]} 정답 {w[1]} 나온 것 {w[2]}" for w in r["wrong"]]
        if "action" in r:
            name = asked_right(t, r)
            bad += [f"{name}: {r['ask']} 빠진 것 {t['missing']}"] * (name not in ("바르게 되물음", "바르게 답으로 감")) + [f"또 물음 {repeats(t, r)}"] * bool(repeats(t, r))
            bad += [f"공고 {r['doc_ids'][:6]} 정답 {t['doc_ids']}"] * (r["action"] != "ask" and set(r["doc_ids"]) != set(t["doc_ids"])) + [f"근거에 없는 값 {r['warnings']}"] * bool(r["warnings"])
            bad += [f"되물음에 답했는데 이어지지 않음({r['intent']} {r['asked']})"] * (p["reply"] and not r["resumed"])
        if bad:
            print(f"- {k[0]} {k[1]}: " + "; ".join(bad))


# ---- 크기

def long_talks(catalog):
    """지어낸 30번짜리 대화 둘 → {이름: [차례마다의 바이트]}. 사람의 조건을 계속 더하는 것과 공고를 계속 바꾸는 것"""
    sample = {"age": "29세", "housing": "무주택", "residence": "서울특별시 강서구 화곡동", "group": "신혼부부", "rank": "2순위", "income": "월 4500000원", "assets": "280000000원", "car": "35000000원", "household_size": "4명",
              "marital": "기혼", "married_for": "2023-03-15", "children": "2명", "child_age": "2024-05-11", "head": "세대주", "savings": "24회", "gender": "여"}
    facts = [("본인", f) for f in sample] + [(w, f) for w in ("배우자", "부모", "자녀", "기타") for f in ("age", "income", "housing", "residence", "assets")]
    base = {"asked": ["신청 자격과 예외"], "intent": "eligibility", "question": "이번 공고에 신청할 수 있는지와 몇 순위인지, 그리고 소득과 자산이 기준에 걸리는지 알려 달라는 물음이다 " * 2, "who": "본인", "picked": [], "more": [], "drop": []}
    pointer = lambda n: [{"notice": 1, "field": f, "value": v} for f, v in (("agency", n.agency), ("category", n.series[1]), ("round", n.round)) if v]
    out = {}
    for name in ("조건을 더함", "공고를 바꿈"):
        state, sizes, notices = empty(), [], sorted(catalog.notices.values(), key=lambda n: n.doc_id)
        for i in range(30):
            whose, f = facts[i % len(facts)]
            notice = notices[i if name == "공고를 바꿈" else 7]
            search = pointer(notice) + [{"notice": 1, "field": g, "value": v} for g, v in (("region", "서울특별시 강서구"), ("complex", "마곡엠밸리 9단지"), ("housing_type", "59㎡"), ("deposit_max", "150000000원"))]
            heard = {**base, "about": "other" if name == "공고를 바꿈" else "same", "search": search if i == 0 or name == "공고를 바꿈" else [], "applicant": [{"whose": whose, "field": f, "value": sample[f]}]}
            memory = remember(state, heard, "말", catalog)
            state, _ = next_state(state, memory, Decision("answer", {1: [notice.doc_id]}, focus=[notice.doc_id], asked_fields=["나이", "무주택 여부", "거주지", "계층"], intent="eligibility"))
            assert read_state(json.dumps(state), catalog)[0] == state
            sizes.append(size(state))
        out[name] = sizes
    return out


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("what", choices=("merge", "size", "count", "run", "report", "show"))
    parser.add_argument("out", nargs="?", type=Path)
    parser.add_argument("ids", nargs="*")
    parser.add_argument("--dialogues", type=Path, default=DIALOGUES)
    parser.add_argument("--answers", nargs="*", default=ANSWERED, metavar="대화")
    parser.add_argument("--workers", type=int, default=WORKERS)
    parser.add_argument("--reuse", type=Path, help="앞의 실행. 저장한 답이 없는 차례는 여기서 뽑은 것을 쓴다")
    parser.add_argument("--live", nargs="*", default=[], metavar="대화", help="--reuse를 줄 때 조건 뽑기를 LLM에 새로 물어도 되는 대화")
    parser.add_argument("--live-answers", nargs="*", default=[], metavar="대화/차례", help="--reuse를 줄 때 답을 새로 받을 차례. 예: dlg-07/1")
    parser.add_argument("--env-file", type=Path)
    args = parser.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    dialogues, catalog = read(args.dialogues), Catalog(as_of=AS_OF)
    out = args.out and (args.out if args.out.is_absolute() or args.out.exists() else HERE / args.out)
    if args.what == "size":
        for name, sizes in long_talks(catalog).items():
            print(f"{name}: 30번째 {sizes[-1]:,}바이트, 가장 큰 것 {max(sizes):,}바이트 (한도 {LIMIT:,})")
    elif args.what == "merge":
        report(dialogues, merge_only(dialogues, catalog))
    elif args.what == "report":
        report(dialogues, read(out))
    elif args.what == "show":
        for r in read(out):
            if not args.ids or r["id"] in args.ids:
                print(f"\n[{r['id']} {r['turn']}] {r['user']}\n  물음: {r.get('question')}\n  {r.get('action')} {r.get('ask')} 공고 {r.get('doc_ids')} {r.get('size')}바이트\n  {r.get('text', r.get('error'))}")
    elif args.what == "count":
        client, prompts = make_client(args.env_file), []
        merged = {(r["id"], r["turn"]): r["prompt"] for r in merge_only(dialogues, catalog)}
        for d in dialogues:
            for n, t in enumerate(d["turns"], 1):
                prompts.append((PROMPT.replace("{question}", t["user"]), SETTINGS) if n == 1 else (FOLLOW.replace("{memory}", merged[d["id"], n - 1]).replace("{question}", t["user"]), FOLLOW_SETTINGS))
        with ThreadPoolExecutor(WORKERS) as pool:
            counts = list(pool.map(lambda p: client.messages.count_tokens(model=MODEL, messages=[{"role": "user", "content": p[0]}], **{k: p[1][k] for k in ("thinking", "output_config")}).input_tokens, prompts))
        print(f"조건 뽑기 {len(counts)}번, 입력 {sum(counts):,}토큰, 가장 긴 것 {max(counts):,}. 지금까지 쓴 것 {SavedClient().total():,}")
    elif args.what == "run":
        from notice_rag.search import Searcher
        client = SavedClient(make_client(args.env_file) if args.env_file else None, workers=args.workers)
        searcher = Searcher.load() if set(args.answers) & {d["id"] for d in dialogues} else None
        if searcher:
            searcher.search("준비", 1)
        some = [d for d in dialogues if not args.ids or d["id"] in args.ids]
        earlier = {}
        for r in read(args.reuse if args.reuse.exists() else HERE / args.reuse) if args.reuse else []:
            earlier.setdefault(r["id"], []).append(r)
        client_of = lambda d: ReusingClient(client, earlier[d["id"]], d["id"] in args.live, [int(x.split("/")[1]) for x in args.live_answers if x.split("/")[0] == d["id"]]) if args.reuse else client
        with ThreadPoolExecutor(args.workers) as pool:
            rows = [r for part in pool.map(lambda d: run_dialogue(d, {"client": client_of(d), "catalog": catalog, "searcher": searcher}, d["id"] in args.answers), some) for r in part]
        write(out, rows)
        print(f"이번에 새로 부른 것 {len(client.new)}번, 입력 {sum(r['input_tokens'] for r in client.new):,} 출력 {sum(r['output_tokens'] for r in client.new):,}토큰. 모두 합쳐 {client.total():,}/{CAP:,}\n")
        report(some, rows)


if __name__ == "__main__":
    main()
