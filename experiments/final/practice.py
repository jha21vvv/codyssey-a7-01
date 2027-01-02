"""가짜 클라이언트로 처음부터 끝까지 돌려 본다. LLM을 부르지 않는다. 최종 문항도, 떼어 둔 공고도, check도 열지 않는다.

    python experiments/final/practice.py 저장소_밖의_빈_폴더
    python experiments/final/practice.py 저장소_밖의_빈_폴더 --sealed          # 저장소를 복제해 가짜 봉인 가지로 고정, 열기, 돌리기, 채점, 다시 채점을 차례대로 해 본다. 이 도구가 커밋돼 있어야 한다

tune 문항은 재시도 실험이 저장한 진짜 답이 있으면 그것을 쓰고, 없으면 지어낸다. 개발 대화는 대화 기억 실험이 뽑아 둔 조건에 지어낸 답을 붙인다. 판정도 지어낸 것이다. 그래서 여기서 나온 수는 성능이 아니다.
끝까지 돌면 도구의 수를, 이 파일에서 따로 센 값과 손으로 센 값에 맞춰 본다. 하나라도 다르면 멈춘다.
"""
import contextlib
import csv
import io
import json
import os
import shutil
import subprocess
import sys
from collections import Counter
from pathlib import Path
from threading import Lock
from types import SimpleNamespace

import grade
import report
import run
from run import DEV, ROOT, key_of, open_items, read, write
from notice_rag import conversation
from notice_rag.understand import PROMPT, SETTINGS

QUESTIONS, DIALOGUES = open_items(ROOT / DEV["questions"]), open_items(ROOT / DEV["dialogues"])


SAVED_BY = OTHER = "claude-opus-4-8"          # 저장한 답을 쓴 모델. 지금 서비스는 Haiku라서(D-033) 부르지 않은 모델의 보기로도 쓴다


def saved_calls():
    """앞의 작업이 저장한 답 → {열쇠: 줄}. 되묻기 실험이 tune에서 뽑은 조건도 같은 꼴로 넣는다."""
    out = {r["key"]: r for name in ("memory", "retry") for r in read(ROOT / f"experiments/{name}/calls.jsonl")}
    for r in read(ROOT / "experiments/asking/conditions_tune.jsonl"):
        if not r["retried"]:
            key = key_of(SAVED_BY, SETTINGS, [{"role": "user", "content": PROMPT.replace("{question}", r["question"])}])
            out.setdefault(key, {"stop": "end_turn", "text": json.dumps(r["first"], ensure_ascii=False), "input_tokens": r["input_tokens"], "output_tokens": r["output_tokens"]})
    return out


def reply(model, text, used, wrote, stop="end_turn"):
    return SimpleNamespace(model=model, stop_reason=stop, content=[SimpleNamespace(type="text", text=text)], usage=SimpleNamespace(input_tokens=used, output_tokens=wrote))


class Fake:
    """진짜 답이 있으면 그것을, 없으면 지어낸 답을 준다. swap번째에는 다른 모델의 이름으로 답하고, fail번째에는 오류를 낸다. 모델을 보는 글은 세지 않는다.
    act는 {몇 번째: 그때 돌려줄 응답이나 낼 오류를 만드는 함수}. "늘"이면 번호가 없는 모든 것에 쓰고, 함수가 None을 주면 보통대로 답한다. other가 참이면 모델을 보는 글에 다른 모델이 답한다."""

    def __init__(self, swap=0, fail=(), act=None, other=False):
        self.messages, self.swap, self.fail, self.count, self.saved, self.real, self.act, self.other = self, swap, fail, 0, saved_calls(), 0, act or {}, other
        self.lock = Lock()
        self.heard = {r["user"]: r["heard"] for r in read(ROOT / "experiments/memory/turns_fixed.jsonl") if "heard" in r}

    def create(self, model, messages, **settings):
        if messages[0]["content"].startswith(run.PROBE.split("{at}")[0]):
            return reply(OTHER if self.other else model, '{"answer": "네", "used": [], "status": "answered"}', 200, 20)
        with self.lock:                                               # 두 일꾼이 함께 불러도 번호가 겹치거나 건너뛰지 않는다
            self.count += 1
            count = self.count
        if count in self.fail:
            raise ConnectionError("https://주소가.드러나면.안.된다")
        if (made := (self.act.get(count) or self.act.get("늘") or (lambda *_: None))(model, messages, settings)) is not None:
            if isinstance(made, Exception):
                raise made
            return made
        fields = settings["output_config"]["format"]["schema"]["properties"]
        row = self.saved.get(key_of(SAVED_BY, settings, messages))
        self.real += bool(row)
        text = row["text"] if row else json.dumps(self.make_up(messages[0]["content"], fields), ensure_ascii=False)
        used = (row["input_tokens"], row["output_tokens"]) if row else (1000, 50)
        return reply(OTHER if count == self.swap else model, text, *used, row["stop"] if row else "end_turn")

    def make_up(self, prompt, fields):
        if "used" not in fields:                                      # 조건 뽑기. 대화에서 대화 기억 실험이 뽑은 것
            heard = next((h for said, h in self.heard.items() if prompt.count(said)), None)
            raw = {k: (heard or {}).get(k) or d for k, d in (("intent", "notice_content"), ("asked", ["일정"]), ("search", []), ("applicant", []), ("question", "물음"), ("who", "본인"), ("about", "same"), ("picked", []), ("more", []), ("drop", []))}
            raw["more"] = [" ".join(m) if isinstance(m, list) else m for m in raw["more"]]
            return {k: v for k, v in raw.items() if k in fields}
        kind = len(prompt) % 5
        answer = {0: "지어낸 답입니다. 보증금은 98,765,432원입니다.", 1: "공고에 없습니다.", 2: "나이를 알려 주세요.", 3: "지어낸 답입니다.", 4: "신청할 수 있습니다."}[kind]          # 0의 값은 근거에 없어 다시 찾게 한다
        out = {"answer": answer, "used": [1, 99], "status": {1: "not_found", 2: "need_info"}.get(kind, "answered"), "need": ["나이"] if kind == 2 else [], "look_for": ""}
        return {k: v for k, v in out.items() if k in fields}


def same(name, got, want):
    if got != want:
        raise SystemExit(f"다르다: {name}\n  나온 것 {got}\n  맞는 것 {want}")
    print(f"맞음: {name} = {str(want)[:110]}")


def stopped(words, tool=run):
    try:
        code = tool.main(words)
    except SystemExit as stop:
        return str(stop).splitlines()[0]
    return code


def spoiling():
    """일부러 틀리게 고치기의 모서리"""
    flip = lambda text: grade.spoil_conclusion({}, {"text": text, "action": "answer"})
    same("결론 뒤집기", [flip(t) for t in ("신청이 불가능합니다.", "네, 가능합니다.", "신청할 수 없습니다.", "신청하면 안 됩니다.", "소득 제한은 없습니다.")], ["신청이 가능합니다.", "네, 불가능합니다.", "신청할 수 있습니다.", "신청하면 됩니다.", "소득 제한은 있습니다."])
    same("  첫 문장만 뒤집음", [flip(t) for t in ("**신청할 수 있습니다.** 소득 제한은 없습니다.\n- 끝.", "포기하지 않으셔도 됩니다. 지금은 신청할 수 없습니다.", "보증금은 1.5배까지\n신청할 수 없습니다.")], ["**신청할 수 없습니다.** 소득 제한은 없습니다.\n- 끝.", None, None])
    item = {"id": "x", "must_include": [], "missing": []}
    pair = [(item, {"action": "answer", "text": "신청할 수 있습니다."}), (item, {"action": "answer", "text": "신청할 수 없습니다."})]
    same("고친 글이 다른 방법의 진짜 답과 같으면 쓰지 않음", (grade.plant(pair, ("결론",), grade.random.Random(1)), len(grade.plant(pair[:1], ("결론",), grade.random.Random(1)))), ([], 1))
    same("글 속의 줄 나눔 글자(U+2028, U+0085)에서 줄이 갈리지 않음", [json.loads(line) for line in json.dumps({"글": "가\u2028나\x85다"}, ensure_ascii=False).split("\n")], [{"글": "가\u2028나\x85다"}])


def by_hand():
    """손으로 센 값. Wilson은 z=1.96으로 식을 풀었고, McNemar는 이항계수를 더했다."""
    # 9/9: 아래 끝은 n / (n + z²) = 9 / 12.8416 = 0.7008, 위 끝은 1
    same("Wilson 9/9", [round(x, 3) for x in report.wilson(9, 9)], [0.701, 1.0])
    # 45/50: 가운데 (0.9 + 3.8416/100) / 1.076832 = 0.87146, 반폭 1.96·√(0.0018 + 0.00038416) / 1.076832 = 0.08506. docs/kjs83036/DESIGN.md의 79~96%와 같다
    same("Wilson 45/50", [round(x, 3) for x in report.wilson(45, 50)], [0.786, 0.957])
    # 1/2: 가운데 0.5, 반폭 1.96·√(0.125 + 0.2401) / 2.9208 = 0.4055
    same("Wilson 1/2", [round(x, 3) for x in report.wilson(1, 2)], [0.095, 0.905])
    same("McNemar 8:0 = 2·1/256", report.mcnemar(8, 0), 2 / 256)
    same("McNemar 5:1 = 2·(1+6)/64", report.mcnemar(5, 1), 14 / 64)
    same("McNemar 2:9 = 2·(1+11+55)/2048", report.mcnemar(2, 9), 134 / 2048)
    same("McNemar 3:3은 1을 넘지 않음", report.mcnemar(3, 3), 1.0)
    same("McNemar 0:0", report.mcnemar(0, 0), 1.0)
    same("50개의 95%는 48번째", report.rank(range(1, 51), 0.95), 48)
    same("답이 나오지 않은 문항의 시간도 응답 시간에 들고, 저장된 답은 빠짐", report.times([{"error": "x", "cached": False, "seconds": 40.0, "calls": []}, {"cached": False, "seconds": 10.0, "calls": []}, {"cached": True, "seconds": 0.1, "calls": []}])["모두"], (2, 25.0, 40.0, 40.0, 1))
    listed_too = {"group": "A", "evidence": [{"doc_id": "가", "file": "목록.xlsx", "row": 3}, {"doc_id": "가", "page": 1}]}          # 정답의 근거가 주택목록의 줄과 1쪽이다
    cited = lambda pages, no_page=(): report.source_ok(listed_too, {"sources": [{"doc_id": "가", "pages": pages}], "no_page": list(no_page)})
    same("출처: 주택목록만, 주택목록과 다른 쪽, 다른 쪽만, 맞는 쪽", [cited([], "가"), cited([12], "가"), cited([12]), cited([1])], [True, True, False, True])
    names = {m for q in QUESTIONS for m in q["missing"]} | {m for d in DIALOGUES for t in d["turns"] for m in t["missing"]} | {m for d in read(ROOT / "eval/new_dialogues.jsonl") for t in d["turns"] for m in t["missing"]}
    same("되물을 것의 이름을 모두 읽음", sorted(m for m in names if not grade.item_of(m)), [])
    old = report.talks().MISSING
    same("대화 기억 실험의 표에 있는 이름은 표와 같게 읽음", {m: grade.item_of(m) for m in old}, old)


def replay(folder):
    """재시도 실험의 34문항을 저장한 답으로 다시 돌려 그때의 글, 수, 판정과 맞춘다. 재시도 실험 뒤에 src/를 고쳤으면 글이 다를 수 있다. 그러면 다른 문항만 알리고 넘어간다."""
    then = {r["id"]: r for r in read(ROOT / "experiments/retry/turns_after_4.jsonl") if "error" not in r}
    place = run.place_of(folder)
    fake = Fake()
    same("34문항이 끝까지 돎", run.main(["questions", "--practice", str(folder), "--ids", *then], api=fake), 0)
    rows = {r["id"]: r for r in read(place.out / run.OURS)}
    if moved := [i for i in then if rows[i].get("text") != then[i]["text"]]:
        return print(f"**글이 재시도 실험과 다른 문항 {len(moved)}개: {', '.join(moved)}. 지어낸 답으로 채운 것 {fake.count - fake.real}번. 재시도 실험의 수와 맞춰 보는 것은 건너뛴다. 코드를 고친 적이 없으면 잘못된 것이다**")
    same("모두 저장한 진짜 답이고 글이 재시도 실험과 같음(지어낸 것의 수)", fake.count - fake.real, 0)
    same("근거가 넘어간 것이 재시도 실험과 다른 문항", [i for i in then if rows[i]["reached"] != then[i]["reached"] or rows[i]["not_given"] != then[i]["not_given"]], [])
    before = {r["id"]: r for r in read(ROOT / "experiments/retry/turns_before.jsonl") if r["id"] in then}
    write(place.out / run.PLAIN, [{**r, "method": "simple", "cached": False, "blocked": []} for r in before.values()])          # 고치기 전의 답을 단순한 RAG의 자리에 넣어 짝지어 센다
    judged = []
    for name, method in (("judged_after", "ours"), ("judged_before", "simple")):
        judged += [{"kind": "문항", "id": j["id"], "turn": None, "method": method, "left_out": [], "why": [], **dict.fromkeys(grade.FLAGS, False), "correct": j["correct"]} for j in read(ROOT / f"experiments/retry/{name}.jsonl") if j["id"] in then]
    write(place.out / "judged.jsonl", judged)
    n = report.main(["--practice", str(folder)])
    print("\n--- 재시도 실험의 34문항으로 맞춰 봄 ---")
    same("묶음마다의 맞음(재시도 실험 README)", {g: n[f"ours.{g}"] for g in ("A", "B", "C", "D", "모두")}, {"A": [11, 15], "B": [6, 7], "C": [4, 6], "D": [3, 6], "모두": [24, 34]})
    same("출처: 재시도 실험 README의 24/26에 주택목록에서 온 dev-67을 더함", n["ours.source"], [25, 26])
    same("좋아짐 8, 나빠짐 0", n["pair.모두"], [8, 0, 2 / 256])
    same("다시 찾음 7문항", n["ours.retry"], 7)
    same("(가) 접수 중인 하나로 봄", n["가"], ["dev-27"])
    same("(나) 나눠 답함", n["나"], ["dev-80"])


def sheet_rows(folder):
    return [r for part in (1, 2) for r in read(folder / f"items_{part}.jsonl")]


def judge_files(folder):
    """지어낸 판정. 번호를 3으로 나눠떨어지면 틀림, 섞은 것은 모두 틀림. 둘째는 7의 배수에서 첫째와 다르게 본다."""
    key = {k["no"]: k for k in read(folder / "key.jsonl")}
    first = {n: bool(n % 3) and not k["planted"] for n, k in key.items()}
    second = {n: v if k["planted"] or n % 7 else not v for (n, v), k in zip(first.items(), key.values())}
    for who, some in ((1, first), (2, second)):
        write(folder / f"judge_{who}.jsonl", [{"no": n, **dict.fromkeys(grade.FLAGS, False), "correct": v, "said_absent": True, "left_out": [], "why": "지어낸 판정"} for n, v in some.items()])
    return key, first, second


def rehearse(folder):
    """tune 40문항과 개발 대화 10개로 끊김, 다른 모델, 한도, 이어서 받기, 채점, 세기까지 해 본다."""
    place, p = run.place_of(folder), ["--practice", str(folder)]
    print("\n--- 끊김과 이어서 받기 ---")
    same("우리 방법을 끝내기 전에는 단순한 RAG를 돌리지 않음", stopped(["baseline", *p]), "멈춘다: 우리 방법의 문항을 먼저 끝낸다")
    fake = Fake(swap=20, fail=(5,))
    same("오류와 다른 모델에서 멈춤", run.main(["questions", *p], api=fake), 1)
    calls, other, runs = read(place.out / "calls.jsonl"), read(place.out / "calls_other_model.jsonl"), read(place.out / "runs.jsonl")
    same("다른 모델의 답은 버리고 토큰만 셈", ([o["model"] for o in other], "claude-opus-4-8" in {c["model"] for c in calls}), (["claude-opus-4-8"], False))
    same("오류의 글(주소)을 남기지 않음", "주소가" in json.dumps(runs, ensure_ascii=False), False)
    first = {r["id"]: r for r in read(place.out / run.OURS)}
    same("멈춘 뒤에는 새로 부르지 않음", fake.count <= 20 + run.WORKERS, True)
    same("한도에 닿으면 멈춤", run.main(["questions", *p, "--cap", str(run.tokens(calls) + run.tokens(other) + 40_000)], api=Fake()), 1)
    spent = run.tokens(read(place.out / "calls.jsonl")) + run.tokens(other)
    same("쓴 것이 한도를 넘지 않음", spent <= run.tokens(calls) + run.tokens(other) + 40_000, True)
    same("이어서 끝까지", run.main(["questions", *p], api=Fake()), 0)
    rows = read(place.out / run.OURS)
    same("문항마다 한 줄, 앞서 받은 줄은 그대로", (len(rows), len({r["id"] for r in rows}), [r for r in rows if r["id"] in first] == list(first.values())), (40, 40, True))
    keys = [c["key"] for c in read(place.out / "calls.jsonl")]
    same("같은 입력을 두 번 부르지 않음", len(keys), len(set(keys)))
    same("다시 돌리지 않음", stopped(["questions", *p]), "이미 끝까지 돌렸다. 한 번만 돌리므로 다시 받지 않는다")
    same("미리 섞은 차례의 앞 20개에 네 묶음이 고루 듦", Counter(i["group"] for i in run.in_order(QUESTIONS)[:20]), Counter({"A": 9, "B": 5, "C": 3, "D": 3}))
    print("\n--- 대화와 단순한 RAG ---")
    same("대화가 오류에서 멈춤", run.main(["dialogues", *p], api=Fake(fail=(9, 10))), 1)
    half = read(place.out / run.TURNS)
    same("대화를 이어서 끝까지", run.main(["dialogues", *p], api=Fake()), 0)
    turns = read(place.out / run.TURNS)
    same("차례마다 한 줄, 앞의 줄은 그대로, 차례대로", (len({(r["id"], r["turn"]) for r in turns}), turns[:len(half)] == half, all([r["turn"] for r in turns if r["id"] == d["id"]] == list(range(1, len(d["turns"]) + 1)) for d in DIALOGUES)), (45, True, True))
    same("단순한 RAG", run.main(["baseline", *p], api=Fake()), 0)
    plain = read(place.out / run.PLAIN)
    same("단순한 RAG는 문항마다 한 번만 부르고 S0의 글 5개를 씀", ({len(r["calls"]) for r in plain}, {len(r["evidence"]) for r in plain}, {e["chunk_id"].split("-")[1] for r in plain for e in r["evidence"]}), ({1}, {5}, {"S0"}))
    held = run.listed()
    same("떼어 둔 공고의 글이 넘어간 문항", [r["id"] for r in [*rows, *turns, *plain] if any(e["doc_id"] in held for e in r.get("evidence", []))], [])
    print("\n--- 채점 ---")
    sheets = folder / "sheets"
    grade.main(["make", str(sheets), *p])
    items, (key, one, two) = sheet_rows(sheets / "judge"), judge_files(sheets)
    same("채점지에 방법과 섞은 것의 이름이 없음", [w for w in ("ours", "simple", "planted", "methods", "우리 방법", "단순한 RAG") if w in json.dumps(items, ensure_ascii=False)], [])
    same("섞은 틀린 답 8개", sum(bool(k["planted"]) for k in key.values()), 8)
    twins = [(k["part"], {o["part"] for o in key.values() if (o["kind"], o["id"], o["turn"]) == (k["kind"], k["id"], k["turn"]) and o is not k}) for k in key.values() if k["planted"]]
    same("고친 답과 원래 답이 한 파일에 들지 않음", [t for t in twins if t[0] in t[1] or not t[1]], [])
    same("채점지의 줄이 이름표와 같고 두 파일의 수가 비슷함", ([i["no"] for i in items] == list(key), abs(sum(3 - 2 * k["part"] for k in key.values())) <= 12), (True, True))
    print("섞은 꼴(지어낸 대화의 답에는 바꿀 값이 없다):", dict(Counter((k["kind"], k["planted"]) for k in key.values() if k["planted"])))
    grade.main(["compare", str(sheets), *p])
    third = sheet_rows(sheets / "third")
    same("셋째에게는 갈린 것만", [i["no"] for i in third], [i["no"] for i in items if one[i["no"]] != two[i["no"]]])
    write(sheets / "judge_3.jsonl", [{"no": i["no"], **dict.fromkeys(grade.FLAGS, False), "correct": i["no"] % 2 == 0, "said_absent": True, "why": "지어낸 판정"} for i in third])
    good, planted = read(sheets / "judge_2.jsonl"), [no for no, k in key.items() if k["planted"] == "값"][:2]
    write(sheets / "judge_2.jsonl", [{**r, "correct": r["correct"] or r["no"] in planted} for r in good])
    third_kept = read(sheets / "judge_3.jsonl")
    grade.main(["compare", str(sheets), *p])
    write(sheets / "judge_3.jsonl", [{"no": i["no"], "correct": False} for i in sheet_rows(sheets / "third")])
    same("섞은 답을 둘 놓친 채점자의 판정은 버리고 합치지 않음", (stopped(["join", str(sheets), *p], grade).startswith("**채점자 2이"), (place.out / "judged.jsonl").exists(), [r["who"] for r in read(place.out / "verdicts_discarded.jsonl")], stopped(["join", str(sheets), *p], grade)[:22]),
         (True, False, [2, 3], "judge_2.jsonl: 빠진 번호 ["))
    write(sheets / "judge_2.jsonl", good)
    grade.main(["compare", str(sheets), *p])
    write(sheets / "judge_3.jsonl", third_kept)
    grade.main(["join", str(sheets), *p])
    grade.main(["causes", str(sheets), *p])
    n = report.main(p)
    same("버린 판정이 표에 나옴", "버린 판정이 있다: 2번 채점자" in (place.out / "report.md").read_text(encoding="utf-8"), True)
    write(place.out / "judged_redo.jsonl", [{**j, "correct": True} for j in read(place.out / "judged.jsonl")])
    for words, want in ((["--tag", "_redo"], 0), (["--judged", "judged.jsonl"], sum(not j["correct"] for j in read(place.out / "judged.jsonl"))), (["--judged", "judged.jsonl", "judged_redo.jsonl"], 0)):
        grade.main(["causes", str(folder / "causes"), *p, *words])
        same(f"틀린 까닭은 그 판정으로 고름({' '.join(words)})", len(read(folder / "causes/wrong.jsonl")), want)
    (place.out / "judged_redo.jsonl").unlink()
    wrong = next(j for j in read(place.out / "judged.jsonl") if j["kind"] == "문항" and not j["correct"])
    for cause, want in (("근거를 찾지 못함", "멈춘다: causes.jsonl에 정하지 않은 까닭이 있다"), ("", None), ("표를 잘못 읽음", None)):
        write(place.out / "causes.jsonl", [{k: wrong[k] for k in ("kind", "id", "turn", "method")} | {"cause": cause, "why": "", "by": "시험"}])
        try:
            got = report.main(p) and None
        except SystemExit as stop:
            got = str(stop).split(":")[0] + ":" + str(stop).split(":")[1]
        same(f"까닭의 이름이 `{cause}`일 때", got, want)
    (place.out / "causes.jsonl").unlink()
    n = report.main(p)
    print("\n--- 따로 센 것과 맞춰 봄 ---")
    final = {no: one[no] if one[no] == two[no] else no % 2 == 0 for no in key}
    ok = {(m, k["kind"], k["id"], k["turn"]): final[no] for no, k in key.items() for m in k["methods"]}
    group = {q["id"]: q["group"] for q in QUESTIONS}
    for m in ("ours", "simple"):
        same(f"{m}의 맞음", {g: n[f"{m}.{g}"] for g in "ABCD"}, {g: [sum(ok.get((m, "문항", i, None), False) for i in group if group[i] == g), sum(v == g for v in group.values())] for g in "ABCD"})
    up, down = (sum(ok.get((a, "문항", i, None), False) and not ok.get((b, "문항", i, None), False) for i in group) for a, b in (("ours", "simple"), ("simple", "ours")))
    same("짝지어 센 것", n["pair.모두"][:2], [up, down])
    same("대화에서 맞은 차례", n["talk.right"], [sum(v for (m, kind, *_), v in ok.items() if kind == "대화"), 45])
    same("(다) D에서 말이 빠져 틀림", sorted(n["다"]), sorted(i for i in group if group[i] == "D" and not ok["ours", "문항", i, None]))
    same("틀린 까닭의 합", sum(n["바"]["ours"].values()), 40 - sum(n[f"ours.{g}"][0] for g in "ABCD"))
    same("대화의 칸(앞에 말한 조건)의 수가 대화 기억 실험과 같음", n["talk.carried"][1], 194)
    same("채점자 둘이 섞은 틀린 답을 모두 찾음", n["judges"]["redo"], [])


def troubles(folder):
    """최종 평가의 검토에서 나온 경우: 200으로 온 이상한 응답, 막힌 파일, 저장된 다른 모델의 답, 쓰다 만 줄, 멈춘 코드, 시간 초과, 돌지 못한 차례"""
    print("\n--- 이상한 응답과 막힌 파일 ---")
    loaded, load = {}, run.load_searcher
    run.load_searcher = lambda strategy=None: loaded.get(strategy) or loaded.setdefault(strategy, load(strategy))          # 여러 번 돌리므로 모델은 한 번만 읽는다
    ids = [i["id"] for i in run.in_order(QUESTIONS)[:6]]

    def go(name, api, what="questions", some=ids):
        """→ (끝난 값, 남은 줄, 그 가운데 오류, 그 폴더)"""
        out = folder / name
        with contextlib.redirect_stdout(io.TextIOWrapper(io.BytesIO(), encoding="utf-8")) as text:
            code = run.main([what, "--practice", str(out), "--workers", "1", "--ids", *some], api=api)
        rows = read(out / {"questions": run.OURS, "baseline": run.PLAIN, "dialogues": run.TURNS}[what])
        text.flush()
        return code, len(rows), [r["error"].split(":")[0] for r in rows if "error" in r], text.buffer.getvalue().decode("utf-8")

    first = lambda got: got[:3]
    empty = lambda *_: SimpleNamespace(model=None, stop_reason=None, content=None, usage=None)
    for kind, bad in (("usage가 없음", empty), ("글자만 옴(HTML)", lambda *_: "<html>점검</html>"), ("usage의 수가 비었음", lambda model, *_: reply(model, "{}", None, None))):
        name, api = f"odd_{len(kind)}", Fake(act={"늘": bad})
        same(f"200으로 온 이상한 응답({kind})만 이어지면 세 번 뒤에 멈추고 틀림으로 남기지 않음", (*first(go(name, api)), api.count), (1, 0, [], 3))
        same("  API가 돌아오면 이어서 끝남", first(go(name, Fake())), (0, 6, []))
    same("이상한 응답이 한 번이면 그 문항만 멈춤", first(go("odd_once", Fake(act={2: empty}))), (1, 5, []))
    api = Fake(act={1: lambda model, *_: reply(model, "", 10, 0), 4: lambda model, *_: reply(model, '{"answ', 10, 16000, "max_tokens")})
    same("답의 형식이 깨진 것은 전처럼 틀림(빈 글, 최대 출력)", first(go("form", api)), (0, 6, ["JSONDecodeError", "RuntimeError"]))
    same("단순한 RAG도 이상한 응답에서 멈춤", first(go("form", Fake(act={"늘": empty}), "baseline")), (1, 0, []))
    same("단순한 RAG의 답에 칸이 빠지면 한 번은 멈추고", first(go("form", Fake(act={1: lambda model, *_: reply(model, "{}", 10, 5)}), "baseline")), (1, 5, []))
    same("  다시 돌려 또 그러면 틀림", first(go("form", Fake(), "baseline")), (0, 6, ["KeyError"]))

    asked, real = [], run.answering.build_prompt
    run.answering.build_prompt = lambda *a: asked.append(real(*a)) or asked[-1]
    go("form_2", Fake())
    go("form_2", Fake(), "baseline")
    run.answering.build_prompt = real
    same("단순한 RAG에도 기준일이 넘어감", (len(asked), all("오늘: 2027년 1월 1일" in a for a in asked)), (6, True))

    locks, waits = {"left": 0}, run.WAITS
    def guarded(path, mode="r", **more):
        if Path(path).name == run.CALLS and "a" in mode and Path(path).stat().st_size if Path(path).exists() else 0:
            if locks["left"]:
                locks["left"] -= 1
                raise PermissionError(13, "막힘", str(path))
        return open(path, mode, **more)
    run.open, run.WAITS = guarded, (0.01, 0.01, 0.01)
    locks["left"] = 2
    same("파일이 두 번 막혀도 다시 써서 끝남", first(go("lock", Fake())), (0, 6, []))
    locks["left"] = 99
    code, lines, errors, text = go("lock_2", Fake())
    same("끝내 막히면 틀림으로 남기지 않고 모두 멈춤", (code, lines, errors, "calls.jsonl에 쓰지 못했다: PermissionError" in text, str(folder) in json.dumps(read(folder / "lock_2/runs.jsonl"))), (1, 0, [], True, False))
    locks["left"] = 0
    same("  풀리면 이어서 끝남", first(go("lock_2", Fake())), (0, 6, []))
    whole, run.WAITS = run.Client(Fake(), folder / "lock", run.CAP), (0.4,)
    watch, locks["left"] = whole.watch("문항", "x"), 1
    watch.create(run.answering.MODEL, [{"role": "user", "content": "처음 보는 글"}], **run.answering.SETTINGS)
    same("파일을 기다린 시간은 응답 시간에 들지 않음", (watch.waited >= 0.4, watch.calls[0]["seconds"] < 0.4), (True, True))
    del run.open

    class Full:
        """다섯 바이트만 쓰고 디스크가 찼다고 한다"""
        def __init__(self, path, mode):
            self.path, self.mode = path, mode

        def __enter__(self):
            return self if self.mode == "ab" else open(self.path, self.mode)

        def __exit__(self, *_):
            pass

        def truncate(self, size):
            pass

        def write(self, data):
            with open(self.path, "ab") as f:
                f.write(data[:5])
            raise OSError(28, "가득 참")
    path, run.open, run.WAITS = folder / "full.jsonl", Full, (0.01,)
    write(path, [{"가": "앞"}])
    try:
        run.append(path, {"나": 1})
    except OSError:
        pass
    del run.open
    run.append(path, {"다": "\ud83d"})
    same("끝내 쓰지 못해도 쓰다 만 글이 남지 않고, 짝 없는 대리 문자도 적힘", read(path), [{"가": "앞"}, {"다": "\ud83d"}])
    write(path, read(path))
    same("  통째로 다시 적어도 같음", read(path)[1], {"다": "\ud83d"})
    run.WAITS = waits

    print("\n--- 다른 모델 ---")
    same("앞에 회사 이름이 붙은 것은 같은 모델", first(go("company", Fake(act={"늘": lambda model, *_: reply("anthropic/" + model, '{"answ', 10, 16000, "max_tokens")}))), (0, 6, ["RuntimeError"] * 6))
    api = Fake(other=True)
    code, lines, errors, text = go("model", api)
    same("시작할 때 다른 모델이 답하면 문항을 하나도 보내지 않음", (code, lines, errors, api.count, len(read(folder / "model/calls_other_model.jsonl")), "문항을 하나도 보내지 않고 멈춘다" in text), (1, 0, [], 0, 1, True))
    stuck = {}

    def cached(detours):
        """한 번 다른 모델이 답한 글에는 저장해 둔 그 답(입력 0)을 준다. detours는 돌아가는 길 가운데 저장된 답이 돌아오는 것의 수"""
        def act(model, messages, settings):
            text = messages[-1]["content"]
            if stuck and text.rstrip("\n") == stuck["text"] and (detours > 1 or settings["max_tokens"] == stuck["max"]) and (detours > 2 or not text.endswith("\n")):
                return reply(OTHER, "{}", 0, 20)
        return act

    def swap(model, messages, settings):
        stuck.update(text=messages[-1]["content"], max=settings["max_tokens"])
        return reply(OTHER, "{}", 1000, 20)
    for detours, want in ((1, (0, 6, [])), (2, (0, 6, [])), (3, (1, None, []))):
        stuck.clear()
        name = f"stuck_{detours}"
        same("도중에 다른 모델이 답하면 멈춤", first(go(name, Fake(act={3: swap}))), (1, 1, []))
        got = first(go(name, Fake(act={"늘": cached(detours)})))
        same(f"저장된 다른 모델의 답이 돌아오면 돌아서 받음(막힌 길 {detours}개)", got if want[1] else (got[0], None, got[2]), want)
        same("  돌아서 받은 것이 적힘", [c["detour"] for c in read(folder / name / "calls.jsonl") if "detour" in c], [detours] if detours < 3 else [])

    print("\n--- 쓰다 만 줄, 멈춘 코드, 시간 초과 ---")
    go("torn", Fake(fail=(9, 10, 11)))
    path = folder / "torn/calls.jsonl"
    path.write_bytes(path.read_bytes()[:-40])
    code, lines, errors, text = go("torn", Fake())
    same("쓰다 만 마지막 줄은 옮기고 이어서 끝남", (code, lines, errors, "calls.jsonl의 마지막 줄이 쓰다 만 것" in text, (folder / "torn/broken_lines.txt").exists()), (0, 6, [], True, True))
    real, crash = run.conversation.gather, {"on": True}

    def gather(text, *rest):
        if crash["on"] and text == next(q["question"] for q in QUESTIONS if q["id"] == crash["id"]):
            raise crash.get("error", KeyError)("시험")
        return real(text, *rest)
    run.conversation.gather = gather
    crash["id"] = next(r["id"] for r in read(folder / "torn" / run.OURS) if r["statuses"])          # 답까지 가는 문항
    same("코드가 멈추면 한 번은 굳히지 않음", first(go("crash", Fake())), (1, 5, []))
    api = Fake()
    same("  다시 돌려 같은 자리에서 또 멈추면 틀림. 새로 부르지 않음", (*first(go("crash", api)), api.count), (0, 6, ["KeyError"], 0))
    go("crash_2", Fake())
    crash["on"] = False
    same("  고쳐졌으면 저장한 답으로 이어짐", first(go("crash_2", Fake())), (0, 6, []))
    crash |= {"on": True, "error": MemoryError}
    same("이 PC의 오류는 몇 번이든 틀림으로 굳히지 않음", [first(go("memory", Fake())) for _ in range(3)], [(1, 5, [])] * 3)
    same("  멈춘 자리가 적힘", "이 PC의 오류: MemoryError practice.py:" in json.dumps(read(folder / "memory/runs.jsonl"), ensure_ascii=False), True)
    run.conversation.gather = real
    kept, run.reached = run.reached, lambda *_: 1 / 0
    code, lines, errors, text = go("tool", Fake())
    run.reached = kept
    same("이 도구가 잘못해도 통째로 죽지 않고 받은 답이 남음", (code, lines, "도구의 오류: ZeroDivisionError practice.py:" in text, bool(read(folder / "tool/calls.jsonl"))), (1, 0, True, True))
    same("  고치면 새로 부르지 않고 끝남", (first(go("tool", api := Fake())), api.count), ((0, 6, []), 0))

    class APITimeoutError(Exception):
        """진짜 SDK의 것과 이름이 같다"""

    def slow(*_):
        run.time.sleep(0.5)
        return APITimeoutError()
    go("late", Fake(act={2: slow}))
    same("시간 초과로 버린 시간이 응답 시간에 더해짐", (first(go("late", Fake())), [(r["cached"], r["late"] >= 0.5, r["seconds"] >= r["late"]) for r in read(folder / "late" / run.OURS) if r["late"]]), ((0, 6, []), [(False, True, True)]))
    same("끊긴 부름이 적히고 오류의 글은 없음", [(f["error"], sorted(f)) for f in read(folder / "late/calls_failed.jsonl")], [("APITimeoutError", ["at", "error", "key", "seconds", "stage"])])

    class InternalServerError(Exception):
        """게이트웨이의 504. 이름에 Timeout이 없다"""
        status_code = 504
    SLOW, run.SLOW = run.SLOW, 0.4
    go("late_2", Fake(act={2: lambda *_: slow() and InternalServerError()}))
    same("이름에 Timeout이 없어도 오래 기다리다 끊겼으면 더함", (first(go("late_2", Fake())), [f["error"] for f in read(folder / "late_2/calls_failed.jsonl")], [r["late"] >= 0.5 for r in read(folder / "late_2" / run.OURS) if r["late"]]), ((0, 6, []), ["InternalServerError 504"], [True]))
    run.SLOW = SLOW
    go("quick", Fake(act={2: lambda *_: InternalServerError()}))
    same("  바로 끊긴 것은 더하지 않음", (first(go("quick", Fake())), [r["late"] for r in read(folder / "quick" / run.OURS)]), ((0, 6, []), [0] * 6))
    whole = run.Client(None, folder / "late", 1)
    whole.late["가"] = 180.0
    watch = whole.watch("문항", "x")
    watch.calls = [{"key": "가", "seconds": 0.03, "input_tokens": 0}]
    same("시간 초과 뒤에 저장된 답(입력 0)이 와도 응답 시간에서 빠지지 않음", run.timing(watch, 0.0), {"seconds": 180.03, "cached": False, "late": 180.0})
    same("시간 초과가 없었던 저장된 답은 전처럼 뺌", run.timing(SimpleNamespace(whole=whole, waited=0, calls=[{"key": "나", "seconds": 0.03, "input_tokens": 0}]), 0.0)["cached"], True)
    same("한도와 함께 부르는 수가 적힘", {(r["cap"], r["workers"]) for r in read(folder / "late/runs.jsonl")}, {(run.CAP, 1)})

    print("\n--- 돌지 못한 차례와 채점하지 않은 차례 ---")
    talks = [d["id"] for d in DIALOGUES]
    code, lines, errors, _ = go("talk", Fake(act={n: (lambda model, *_: reply(model, '{"answ', 10, 16000, "max_tokens")) for n in (1, 6)}), "dialogues", talks)
    same("대화 둘이 도중에 끝남", (code, errors), (0, ["RuntimeError"] * 2))
    turns = read(folder / "talk" / run.TURNS)
    judged = {("ours", r["id"], r["turn"]): dict.fromkeys(grade.FLAGS, False) | {"correct": True} for r in turns if "error" not in r}

    def tally(some):
        numbers, text = {}, io.StringIO()
        with contextlib.redirect_stdout(text):
            report.dialogue_part(DIALOGUES, turns, some, numbers)
        return numbers, text.getvalue()
    numbers, text = tally(judged)
    same("돌지 못한 차례의 칸도 분모에 들고, 그 수가 적힘", (numbers["talk.carried"][1], numbers["talk.lost"], f"{45 - len(judged)}/45차례를 돌지 못했다" in text), (194, 45 - len(judged), True))
    same("  그 차례는 답도 틀림", numbers["talk.right"], [len(judged), 45])
    numbers, text = tally(dict(list(judged.items())[3:]))
    same("채점하지 않은 차례가 있으면 알리고 맞음의 표를 내지 않음", ("채점하지 않은 차례가 3개 있다" in text, "talk.right" in numbers, "답이 맞음" in text), (True, False, False))
    run.load_searcher = load


# ---- 봉인을 여는 차례. 저장소를 복제해 가짜 봉인 가지를 만들고, 떼어 둔 공고 13개는 자료에서 모두 뺀다

DRIVER = "import sys; sys.path.insert(0, 'experiments/final'); import {tool}, practice; sys.exit({tool}.main({words}{api}) if {tool}.__name__ == 'run' else ({tool}.main({words}), 0)[1])"


def sealed(folder):
    repo, held = folder / "repo", run.listed()
    git = lambda *a: subprocess.run(["git", "-C", str(repo), "-c", "user.name=practice", "-c", "user.email=practice@example.invalid", "-c", "core.autocrlf=false", *a], check=True, capture_output=True).stdout.decode()
    folder.mkdir(parents=True)
    subprocess.run(["git", "clone", "-q", "--shared", "--no-tags", str(ROOT), str(repo)], check=True)
    git("remote", "remove", "origin")
    for kind in ("chunks", "vectors"):
        for path in (p for s in ("S0", "S3") for p in (ROOT / "data/processed" / kind / s).rglob("*") if p.is_file() and p.name.split(".")[0] not in held):
            to = repo / path.relative_to(ROOT)
            to.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(path, to)
    for path in (p for p in (repo / "data/processed/blocks").iterdir() if p.stem in held):
        path.unlink()
    for path in [*(repo / "data/processed/tables").glob("*.csv"), repo / "data/processed/index.csv", repo / "data/metadata.jsonl"]:          # 줄의 공고 번호만 보고 뺀다
        bom, text = path.read_bytes().startswith(b"\xef\xbb\xbf"), path.read_text(encoding="utf-8-sig")
        if path.suffix == ".jsonl":
            path.write_text("".join(line + "\n" for line in text.splitlines() if json.loads(line)["doc_id"] not in held), encoding="utf-8", newline="\n")
        elif "doc_id" in (rows := csv.DictReader(io.StringIO(text))).fieldnames:
            with open(path, "w", encoding="utf-8-sig" if bom else "utf-8", newline="") as f:
                writer = csv.DictWriter(f, rows.fieldnames, lineterminator="\n")
                writer.writeheader()
                writer.writerows(r for r in rows if r["doc_id"] not in held)
    same("복제한 자료에 떼어 둔 공고가 남지 않음", [f"{p.name} {n}" for p in [*(repo / "data/processed/tables").glob("*.csv"), repo / "data/processed/index.csv"] for r in csv.DictReader(io.StringIO(p.read_text(encoding="utf-8-sig"))) if (n := r.get("doc_id")) in held], [])
    info = json.loads((repo / "eval/final_questions.sha256.json").read_text(encoding="utf-8"))
    git("commit", "-qam", "떼어 둔 공고를 뺀 자료")
    git("checkout", "-q", "-b", info["branch"])
    for name, rows, counts in ((run.FINAL["questions"], QUESTIONS, {"questions": len(QUESTIONS)}), (run.FINAL["dialogues"], DIALOGUES, {"dialogues": len(DIALOGUES), "turns": 45})):
        write(repo / name, rows)
        info["files"][name] = {"sha256": run.sha((repo / name).read_bytes()), **counts}
    git("add", "eval")
    git("commit", "-qm", "가짜 봉인")
    git("checkout", "-q", "-")
    (repo / "eval/final_questions.sha256.json").write_text(json.dumps(info), encoding="utf-8", newline="\n")
    git("commit", "-qam", "가짜 해시")

    def do(tool, *words, on=False, api=None):
        env = {**os.environ, "PYTHONPATH": str(repo / "src"), "PYTHONUTF8": "1", "PYTHONDONTWRITEBYTECODE": "1"}
        env.pop(run.SWITCH, None)
        r = subprocess.run([sys.executable, "-c", DRIVER.format(tool=tool, words=repr(list(words)), api=f", api=practice.Fake({api})" if api is not None else "")], cwd=repo, env=env | ({run.SWITCH: "1"} if on else {}), capture_output=True, text=True, encoding="utf-8")
        return r.returncode, r.stdout + r.stderr

    def refuses(name, words, *call, **more):
        code, text = do(*call, **more)
        same(name, (code != 0, words in text), (True, True)) if code != 0 and words in text else sys.exit(f"막지 않았다: {name}\n{text[-1500:]}")

    def works(name, *call, **more):
        code, text = do(*call, **more)
        if code:
            sys.exit(f"멈췄다: {name}\n{text[-2500:]}")
        print("맞음:", name)
        return text

    refuses("고정하기 전에는 열지 않음", "prepare를 먼저 돌린다", "run", "open")
    works("고정", "run", "prepare", "--cap", "740000")
    refuses("고정한 것을 커밋하기 전에는 열지 않음", "frozen.json을 커밋하지 않았다", "run", "open")
    git("add", "experiments/final/frozen.json")
    git("commit", "-qm", "고정")
    refuses("열기 전에는 돌리지 않음", "open을 먼저 돌린다", "run", "questions", on=True, api="")
    git("branch", "-m", info["branch"], "elsewhere")
    refuses("봉인한 가지를 받지 않은 복제본이면 받는 명령을 알림", f"git fetch origin {info['branch']}:{info['branch']}", "run", "open")
    git("branch", "-m", "elsewhere", info["branch"])
    print(works("해시를 맞추고 엶", "run", "open").strip().splitlines()[-1])
    refuses("다시 고정하지 않음", "다시 고정하지 않는다", "run", "prepare")
    refuses("스위치 없이는 돌리지 않음", "NOTICE_RAG_OPEN_HELD_OUT=1을 이 명령에 준다", "run", "questions", api="")
    refuses("함께 부르는 수를 바꾸면 돌리지 않음", "함께 부르는 수가 고정한 것(2)과 다르다", "run", "questions", "--workers", "3", on=True, api="")
    refuses("골라서 돌리지 않음", "골라서 돌리지 않는다", "run", "questions", "--ids", "dev-21", on=True, api="")
    for name, path in (("커밋하지 않은 코드가 있으면 돌리지 않음", repo / "src/notice_rag/retry.py"), ("문항이 바뀌었으면 돌리지 않음", repo / run.FINAL["questions"])):
        kept = path.read_bytes()
        path.write_bytes(kept + b"\n")
        refuses(name, "커밋하지 않은 것" if path.suffix == ".py" else "해시가 봉인할 때와 다르다", "run", "questions", on=True, api="")
        path.write_bytes(kept)
    path = repo / "src/notice_rag/retry.py"
    path.write_bytes(path.read_bytes() + b"\n")
    git("commit", "-qam", "고정한 뒤에 고침")
    refuses("고정한 뒤에 코드를 고쳐 커밋했으면 돌리지 않음", "trees.src", "run", "questions", on=True, api="")
    refuses("서비스의 코드를 고친 것은 도구를 고친 것으로 받지 않음", "도구가 아닌 것이 달라졌다: trees.src", "run", "prepare", "--tool-fix", "시험")
    git("reset", "-q", "--hard", "HEAD~1")
    path = repo / "experiments/final/run.py"
    path.write_bytes(path.read_bytes() + b"\n")
    git("commit", "-qam", "도구를 고침")
    refuses("도구를 고쳐도 그냥은 돌리지 않음", "files.experiments/final/run.py", "run", "questions", on=True, api="")
    works("고친 까닭을 적음", "run", "prepare", "--tool-fix", "시험으로 고침")
    git("commit", "-qam", "고친 까닭")
    refuses("시작할 때 다른 모델이 답하면 최종 문항을 보내지 않음", "문항을 하나도 보내지 않고 멈춘다", "run", "questions", on=True, api="other=True")
    same("  받은 답이 없음", [(repo / "experiments/final" / name).exists() for name in (run.OURS, run.CALLS)], [False, False])
    refuses("다른 모델이 답하면 멈춤", "claude-opus-4-8이 답했다", "run", "questions", on=True, api="30")
    same("끝나기 전에는 성능의 표를 내지 않음", ("아직 끝나지 않았다" in (text := works("끝나기 전의 표", "report")), "## 1." in text), (True, False))
    refuses("우리 방법이 끝나기 전에는 대화를 돌리지 않음", "우리 방법의 문항을 먼저 끝낸다", "run", "dialogues", on=True, api="")
    works("이어서 끝까지", "run", "questions", on=True, api="")
    refuses("단순한 RAG가 남았으면 대화를 먼저 돌리지 않음", "단순한 RAG를 먼저 끝낸다", "run", "dialogues", on=True, api="")
    git("add", "experiments/final")
    git("commit", "-qm", "여기까지 받은 답")
    sheets, out = folder / "sheets", repo / "experiments/final"
    short = str(sum(run.tokens(read(out / name)) for name in ("calls.jsonl", "calls_other_model.jsonl")) + 45_000)
    refuses("단순한 RAG는 남은 만큼만", "토큰 한도", "run", "baseline", "--cap", short, on=True, api="")
    works("일부만 있는 채점지", "grade", "make", str(folder / "sheets_0"))
    judge_files(folder / "sheets_0")
    works("일부만 합치기", "grade", "join", str(folder / "sheets_0"), "--tag", "_part")
    text, part = works("일부만 있는 표", "report", "--judged", "judged_part.jsonl", "--tag", "_part"), len(read(out / run.PLAIN))
    same("단순한 RAG가 일부뿐이고 대화가 없다고 적음", (0 < part < 40, f"단순한 RAG는 {part}문항까지만 돌았다" in text, "아직 0/10개만 끝까지 돌았다" in text), (True, True, True))
    works("단순한 RAG를 이어서 끝까지", "run", "baseline", "--cap", "1400000", on=True, api="")
    used = lambda: sum(run.tokens(read(out / name)) for name in ("calls.jsonl", "calls_other_model.jsonl"))
    refuses("토큰이 모자라면 대화를 시작하지 않음", "통째로 들어가지 않는다", "run", "dialogues", "--cap", str(used() + 30_000), on=True, api="")
    refuses("대화가 도중에 끊김", "API 오류", "run", "dialogues", "--cap", "1400000", on=True, api="0, (13, 14, 15, 16, 17)")          # 두 대화가 한두 차례씩 끝난 뒤다
    turns = read(out / run.TURNS)
    rest = min(len(d["turns"]) - sum(r["id"] == d["id"] for r in turns) for d in DIALOGUES if not run.over(d, turns))
    same("도중에 끊긴 대화가 있음", 0 < rest < min(len(d["turns"]) for d in DIALOGUES), True)
    works("받은 것을 커밋한 뒤에도 이어서 돎: 대화", "run", "dialogues", "--cap", "1400000", on=True, api="")
    works("채점지", "grade", "make", str(sheets))
    judge_files(sheets)
    works("견주기", "grade", "compare", str(sheets))
    works("셋째 없이 합치기", "grade", "join", str(sheets))
    text = works("세기", "report")
    same("고정한 것과 같고 표가 나옴", ("고정한 것과 다르다" in text, "## 1. 묶음마다의 맞음" in text, "해 본 것이다" in text, "연 뒤에 도구를 고쳤다" in text, "토큰 한도를 고정한 값(740,000)과 다르게 준 적이 있다" in text), (False, True, False, True, True))
    fixed, one = folder / "fixed.jsonl", next(r for r in read(out / "judged.jsonl") if r["kind"] == "문항" and r["method"] == "ours" and not r["correct"])
    write(fixed, QUESTIONS)
    works("정답을 고친 문항만 다시 채점", "grade", "make", str(folder / "sheets_2"), "--gold", str(fixed), "--ids", one["id"])
    key = read(folder / "sheets_2/key.jsonl")
    for who in (1, 2):
        write(folder / f"sheets_2/judge_{who}.jsonl", [{"no": k["no"], "correct": True} for k in key])
    works("다시 채점한 것 합치기", "grade", "join", str(folder / "sheets_2"), "--tag", "_fixed")
    works("고친 뒤의 표", "report", "--judged", "judged.jsonl", "judged_fixed.jsonl", "--gold", str(fixed), "--tag", "_fixed")
    a, b = (json.loads((out / f"numbers{t}.json").read_text(encoding="utf-8"))["ours.모두"][0] for t in ("", "_fixed"))
    same("고친 문항 하나만 바뀌고 처음 수는 그대로 남음", b - a, 1)


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    folder, only = Path(sys.argv[1]).resolve(), sys.argv[2:] == ["--sealed"]
    if folder.exists() and any(folder.iterdir()):
        raise SystemExit("빈 폴더를 준다")
    if only:
        sealed(folder)
        return print("\n봉인을 여는 차례가 모두 맞는다.")
    run.CAP = 1_400_000                                               # 다시 찾는 길까지 켜면 서비스의 한도(74만)로는 연습이 끝나지 않는다
    conversation.AGAIN = 10                                           # 재시도 실험이 저장한 답과 맞춰 보고 다시 찾는 길도 보려고 그때의 값을 쓴다. --sealed는 서비스의 값(0) 그대로다
    by_hand()
    spoiling()
    troubles(folder / "troubles")
    replay(folder / "replay")
    rehearse(folder / "rehearse")
    print("\n모두 맞는다. 여기서 나온 수는 지어낸 답과 판정의 것이라 성능이 아니다.")


if __name__ == "__main__":
    main()
