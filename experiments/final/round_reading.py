"""물음에 나온 회차(`52차`, `상반기`)를 조건으로 옮겼는지 모델마다 센다. 결과를 본 뒤에 더한 것이라 점수에는 쓰지 않는다.

저장한 답만 읽는다. LLM을 부르지 않는다.
python experiments/final/round_reading.py
"""
import json
import re
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
ROUND = re.compile(r"\d+\s*차(?!상위)|상반기|하반기")


def rows(path):
    return [json.loads(line) for line in (ROOT / path).read_text(encoding="utf-8").splitlines() if line.strip()]


def kept(question, search):
    """물음에 나온 회차가 모두 round에 있으면 True, 하나라도 없으면 False, 회차를 말하지 않았으면 None."""
    said = [re.sub(r"\s", "", m) for m in ROUND.findall(question)]
    if not said:
        return None
    got = " ".join(str(c["value"]) for c in search if c["field"] == "round")
    numbers = re.findall(r"\d+", got)
    return all(s[:-1] in numbers if s[0].isdigit() else s in got for s in said)


def main():
    dev = {q["id"]: q["question"] for q in rows("eval/dev_questions.jsonl")}
    dev |= {q["id"]: q["question"] for q in rows("eval/dev_questions_2.jsonl") if q["split"] == "tune"}      # check는 읽지 않는다
    cond = {q["id"]: q["question"] for path in sorted((ROOT / "eval").glob("condition*.jsonl")) for q in rows(path) if "question" in q}
    count = defaultdict(lambda: [0, 0])

    def add(name, question, search):
        ok = kept(question, search)
        if ok is not None:
            count[name][0] += ok
            count[name][1] += 1
        return ok

    for r in rows("experiments/asking/conditions_tune.jsonl"):
        add(f"개발 tune, {r['model']}", r["question"], r["search"])
    for r in rows("experiments/understanding/conditions.jsonl"):
        add(f"개발 조건 20문항, {r['model']}", r.get("question") or dev.get(r["id"], ""), r["search"])
    for r in rows("experiments/llm_choice/calls.jsonl"):
        if r["kind"] == "뽑기" and r["result"] and r["id"] in cond:
            add(f"모델 비교({r['stage']}), {r['model']}", cond[r["id"]], r["result"]["search"])

    right = {r["id"]: r["correct"] for r in rows("experiments/final/judged.jsonl") if r["kind"] == "문항" and r["method"] == "ours"}
    split, missed = defaultdict(lambda: [0, 0]), []
    for r in rows("experiments/final/answers_ours.jsonl"):
        ok = add("최종 50문항, claude-haiku-4", r["question"], r["heard"]["search"])
        split[ok][0] += right[r["id"]]
        split[ok][1] += 1
        if ok is False:
            missed.append(r["id"])

    print("회차를 조건으로 옮긴 물음 / 회차를 말한 물음")
    for name, (ok, n) in count.items():
        print(f"  {name}: {ok}/{n}")
    print("최종 50문항에서 맞은 답")
    for ok, name in ((True, "회차를 옮김"), (False, "회차를 놓침"), (None, "회차를 말하지 않음")):
        print(f"  {name}: {split[ok][0]}/{split[ok][1]}")
    print("놓친 문항:", " ".join(sorted(missed)))


if __name__ == "__main__":
    main()
