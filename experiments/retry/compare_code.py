"""고치기 전과 뒤의 코드를 저장된 말, 뽑기, 답으로 견준다. LLM을 부르지 않는다.

python experiments/retry/compare_code.py collect 저장소_밖의_answers.json          # 저장한 답으로 tune을 다시 돌려 (답, 근거, 사용자의 말)을 모은다. 임베딩 모델을 쓴다
python experiments/retry/compare_code.py compare 옛_코드의_폴더 answers.json       # 옛 코드는 git archive로 저장소 밖에 푼다

보는 것: 신청하는 사람, 총자산을 막는지, 뽑은 공고의 조건, 답의 금액 하나를 바꿨을 때 근거에 없는 값으로 막는지. dev_questions_2의 check 문항은 읽지 않는다.
"""
import importlib.util
import inspect
import json
import random
import re
import subprocess
import sys
from datetime import date
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
DAY = date(2027, 1, 1)
QUESTIONS = ("dev_questions", "table_questions", "condition_questions", "dev_questions_2")
CALLS = ("memory/calls.jsonl", "retry/calls.jsonl")
FIRSTS = ("understanding/conditions.jsonl", "understanding/check.jsonl", "notices_50/conditions.jsonl", "asking/conditions_tune.jsonl")


def read(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def said_in(value):
    """대화의 기록에서 사람이 한 말과 에이전트가 넘긴 질문"""
    if isinstance(value, dict):
        for key, inner in value.items():
            if key in ("question", "user") and isinstance(inner, str):
                yield inner
            else:
                yield from said_in(inner)
    elif isinstance(value, list):
        for inner in value:
            yield from said_in(inner)


def saved():
    """→ (저장된 말, 저장된 뽑기)"""
    texts = [q["question"] for name in QUESTIONS for q in read(REPO / f"eval/{name}.jsonl") if q.get("split") != "check"]
    texts += [t["user"] for path in sorted((REPO / "eval").glob("*dialog*.jsonl")) for talk in read(path) for t in talk["turns"]]
    texts += [t for row in read(REPO / "experiments/agent/runs/first.jsonl") for t in said_in(row)]
    found = [r["first"] for name in FIRSTS for r in read(REPO / "experiments" / name)]
    for row in (r for name in CALLS for r in read(REPO / "experiments" / name) if r["kind"] == "뽑기"):
        try:
            found.append(json.loads(row["text"]))
        except ValueError:          # 끊긴 답
            pass
    return list(dict.fromkeys(t for t in texts if len(t) < 400)), found


def results(answers):
    """이 과정이 불러온 notice_rag로 센 것. 부르는 쪽이 어느 폴더의 코드인지 정한다"""
    import notice_rag
    from notice_rag.asking import who_applies
    from notice_rag.memory import one_notice
    from notice_rag.notices import Catalog
    from notice_rag.understand import problems
    from notice_rag.values import AMOUNT, amounts, unexplained

    texts, found = saved()
    squeeze, catalog = lambda t: re.sub(r"\s", "", t), Catalog(as_of=DAY)
    whole = lambda part: next((t for t in texts if squeeze(part) in squeeze(t)), part)
    assets = [(a["value"], a["source_text"]) for r in found for a in r["applicant"] if a["field"] == "assets"]
    knows_said, dice = "said" in inspect.signature(unexplained).parameters, random.Random(7)
    check = lambda answer, sources, said: unexplained(answer, sources, said) if knows_said else unexplained(answer, sources)
    clean = tried = passed = 0
    for answer, sources, said in answers:
        clean += not check(answer, sources, said)
        if not any(amounts(t) for t in said):
            continue
        for m in AMOUNT.finditer(answer):
            won = amounts(m[0])[0][0]
            for turn in range(12):
                other = round(won * dice.choice((.5, .7, .8, .9, 1.1, 1.2, 1.5, 2)) / 10**4 + dice.choice((0, 1, -1, 10, -10, 50))) * 10**4 if turn else 2 * won
                if other > 0 and other != won:
                    tried += 1
                    passed += f"{other:,}원" not in check(answer[:m.start()] + f"{other:,}원" + answer[m.end():], sources, said)
    return {"코드": str(Path(list(notice_rag.__path__)[0])), "신청하는 사람": [[t, who_applies(t, [], DAY)] for t in texts], "총자산": [[value, part, problems(whole(part), "assets", value, part)] for value, part in assets],
            "공고의 조건": [[[r["notice"], r["field"], r["value"]] for r in one_notice(catalog, f)] for f in found], "그대로 지나간 온전한 답": [clean, len(answers)], "바꾼 금액 가운데 막지 못한 것": [passed, tried]}


def collect(path):
    spec = importlib.util.spec_from_file_location("retry_measure", HERE / "measure.py")          # memory 폴더에도 measure.py가 있어 이름을 달리해 읽는다
    measure = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(measure)
    from notice_rag.search import Searcher
    kept, real = [], measure.conversation.drop_unsupported
    measure.conversation.drop_unsupported = lambda answer, sources, said=(): kept.append([answer, list(sources), list(said)]) or real(answer, sources, said)
    searcher = Searcher.load()
    client, tools = measure.Client(None, measure.CAP, 1), {"catalog": measure.Catalog(as_of=DAY), "searcher": searcher}
    for q in read(measure.QUESTIONS):
        if q["split"] == "tune":
            measure.run_one(q, client, tools, {c["chunk_id"]: c for c in searcher.bm25.chunks})
    kept = list({json.dumps(k, ensure_ascii=False): k for k in kept}.values())
    path.write_text(json.dumps(kept, ensure_ascii=False), encoding="utf-8")
    print(f"답 {len(kept)}개, 새로 부른 것 {len(client.new)}")


def compare(old, answers):
    before, after = (json.loads(subprocess.run([sys.executable, __file__, "one", str(folder), str(answers)], capture_output=True, check=True).stdout.decode("utf-8")) for folder in (old, REPO))
    for name, value in after.items():
        if name in ("신청하는 사람", "총자산", "공고의 조건"):
            changed = [(a, b) for a, b in zip(before[name], value, strict=True) if a != b]
            print(f"{name}: {len(value)}개 가운데 바뀐 것 {len(changed)}", *changed, sep="\n  ")
        else:
            print(f"{name}: {before[name]} → {value}")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    what, first, *rest = sys.argv[1:]
    if what == "collect":
        collect(Path(first))
    elif what == "compare":
        compare(Path(first).resolve(), Path(rest[0]).resolve())
    else:
        sys.path.insert(0, str(Path(first) / "src"))
        print(json.dumps(results(json.loads(Path(rest[0]).read_text(encoding="utf-8"))), ensure_ascii=False))
