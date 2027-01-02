"""받아 둔 것을 모델마다 센다. API를 부르지 않는다. 기준은 rules.md에 있다.

    python experiments/llm_choice/score.py extract [--detail]
    python experiments/llm_choice/score.py sheet 폴더        # 모델을 가린 채점지를 만든다. 열쇠는 key.json에 따로 둔다
    python experiments/llm_choice/score.py answer [--detail]
"""
import argparse
import json
import math
import random
import statistics
import sys
from datetime import date
from pathlib import Path

from run import AS_OF, CALLS, HERE, OPUS, ROOT, prompts, read, tune_items
from notice_rag import conversation
from preprocessing.chunking import passage
from notice_rag.memory_index import MemoryIndex
from notice_rag.notices import Catalog
from notice_rag.understand import tidy
from notice_rag.values import unsupported
from score_answers import STATUS
from score_conditions import KINDS, grade, load_items, stolen

MODELS = (OPUS, "claude-opus-4-7", "claude-haiku-4")
FINAL = HERE / "judged.jsonl"          # 두 채점자와 셋째가 정한 판정


def times(rows):
    """→ (중앙값, 95%, 최대, 개수). 저장된 답(입력 0)은 뺀다. 뽑기를 다시 시킨 것은 합친다."""
    some = sorted(sum(c["seconds"] for c in r["calls"]) for r in rows if r["calls"] and all(c["input_tokens"] for c in r["calls"]))
    return (statistics.median(some), some[math.ceil(0.95 * len(some)) - 1], some[-1], len(some)) if some else (0, 0, 0, 0)


def cost_rows(line, by):
    line("응답 시간 중앙값(초)", lambda m: f"{times(by[m])[0]:.1f}")
    line("응답 시간 95%(초)", lambda m: f"{times(by[m])[1]:.1f}")
    line("응답 시간 최대(초) / 잰 수", lambda m: f"{times(by[m])[2]:.1f} / {times(by[m])[3]}")
    line("부르다 난 오류", lambda m: sum(len(c["errors"]) for r in by[m] for c in r["calls"]))
    line("형식 오류", lambda m: sum("error" in r for r in by[m]))
    line("토큰 입력 / 출력", lambda m: f"{sum(c['input_tokens'] for r in by[m] for c in r['calls']):,} / {sum(c['output_tokens'] for r in by[m] for c in r['calls']):,}")
    line("한 번의 출력 토큰 중앙값", lambda m: f"{statistics.median(c['output_tokens'] for r in by[m] for c in r['calls']):.0f}")


def table(models):
    print("| 재는 것 | " + " | ".join(models) + " |\n|---|" + "---:|" * len(models))
    return lambda name, cell: print(f"| {name} | " + " | ".join(str(cell(m)) for m in models) + " |")


def extract(detail):
    items = {i["id"]: i for i in load_items() if i["set"] == "new-check"}
    rows = [r for r in read(CALLS) if r["stage"] == "extract"]
    by = {m: [r for r in rows if r["model"] == m] for m in MODELS}

    def clean(item, r):                                              # 저장해 둔 첫 답을 지금의 코드로 거른다. 버릴 것이 있으면 다시 시켜 받은 것을 쓴다
        kept, dropped = tidy(item["question"], r["first"])
        return kept if not dropped else {k: r[k] for k in ("intent", "asked", "search", "applicant")}

    old = {r["id"]: r for r in read(ROOT / "experiments/understanding/check.jsonl")}
    graded = {m: {r["id"]: grade(items[r["id"]], r["result"]) for r in by[m] if "error" not in r} for m in MODELS}
    fresh, graded[OPUS] = graded[OPUS], {i: grade(items[i], clean(items[i], r)) for i, r in old.items()}
    line = table(MODELS)
    line("온전히 맞은 문항", lambda m: f"{sum(g['whole'] for g in graded[m].values())}/{len(items)}")
    line("의도가 맞음 / 물은 항목이 다 있음", lambda m: f"{sum(g['intent_ok'] for g in graded[m].values())} / {sum(g['asked_ok'] for g in graded[m].values())}")
    for kind in KINDS:
        line(f"조건: {kind}", lambda m: sum(x[0] == kind for g in graded[m].values() for x in g["marks"]))
    line("가족의 값을 본인 것으로 적음", lambda m: sum(len(stolen(items[i], g["marks"])) for i, g in graded[m].items()))
    line("다시 시킨 문항", lambda m: sum(r["result"]["retried"] for r in by[m] if "error" not in r))
    cost_rows(line, by)
    base = graded[OPUS]
    for m in MODELS[1:]:
        print(f"{m}: Opus 4.8보다 좋아짐 {[i for i in items if graded[m][i]['whole'] and not base[i]['whole']]} 나빠짐 {[i for i in items if base[i]['whole'] and not graded[m][i]['whole']]}")
    print(f"Opus 4.8을 다시 물은 {len(fresh)}개: 온전히 맞음 {sum(g['whole'] for g in fresh.values())}, 앞의 실행에서는 {sum(base[i]['whole'] for i in fresh)}, 갈린 문항 {[i for i, g in fresh.items() if g['whole'] != base[i]['whole']]}")
    if detail:
        for m in MODELS:
            for i, g in graded[m].items():
                if not g["whole"]:
                    print(f"\n### {m} {i} {items[i]['question']}\n의도 {g['intent_ok']} 항목 {g['asked_ok']} (정답 {items[i]['asked']})")
                    print("\n".join(f"- {k}: 정답 {a} / 나온 것 {b}" for k, a, b in g["marks"] if k != "맞음"))


def answers():
    """→ {(문항, 모델): 기록}"""
    return {(r["id"], r["model"]): r for r in read(CALLS) if r["stage"] == "answer"}


def full_prompts():
    from notice_rag.search import Searcher
    return {p["id"]: p for p in prompts(tune_items(), Catalog(as_of=AS_OF), Searcher.load()) if "prompt" in p}


def sheet(folder):
    write_sheets(folder, answers(), MODELS, HERE, 181)


def write_sheets(folder, got, arms, at, seed):
    """문항마다 넘긴 글, 정답, 답을 누구의 것인지 가려 적고 열쇠를 at/key.json에 둔다. planted.jsonl의 틀리게 고친 답을 끼운다."""
    folder.mkdir(parents=True, exist_ok=True)
    items, dice, key = {q["id"]: q for q in tune_items()}, random.Random(seed), {}
    planted = {p["id"]: p for p in read(HERE / "planted.jsonl")} if (HERE / "planted.jsonl").exists() else {}
    blocks = []
    for i, p in full_prompts().items():
        q = items[i]
        some = [(m, got[i, m].get("result") or {"answer": f"(형식 오류) {got[i, m]['error']}", "status": "", "need": []}) for m in arms]
        if i in planted:
            some.append(("planted", {**planted[i], "need": []}))
        dice.shuffle(some)
        key[i] = {letter: m for letter, (m, _) in zip("가나다라", some)}
        head = {k: q[k] for k in ("group", "question", "missing", "answer", "must_include", "evidence")}
        given = p["prompt"].split("## 파악한 조건\n")[1].split("\n## 할 일\n")[0]
        blocks.append(f"# {i}\n" + "\n".join(f"{k}: {json.dumps(v, ensure_ascii=False)}" for k, v in head.items()) + f"\n\n## 답 쓰는 쪽에 넘긴 조건과 근거\n{given}\n\n## 채점할 답\n"
                      + "\n\n".join(f"### {i} {letter} (상태 {r['status']}, 되물은 것 {r['need']})\n{r['answer']}" for letter, (_, r) in zip("가나다라", some)))
    for n in range(0, len(blocks), 9):
        (folder / f"sheet_{n // 9 + 1}.md").write_text("\n\n\n".join(blocks[n:n + 9]), encoding="utf-8", newline="\n")
    (at / "key.json").write_text(json.dumps(key, ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n")
    print(f"문항 {len(blocks)}개, 답 {sum(map(len, key.values()))}개")


def answer(detail):
    items, got = {q["id"]: q for q in tune_items()}, answers()
    ids = list(dict.fromkeys(i for i, _ in got))
    by = {m: [got[i, m] for i in ids] for m in MODELS}
    judged = {(j["id"], j["model"]): j for j in read(FINAL)} if FINAL.exists() else {}
    chunks, said = {c["chunk_id"]: c for c in MemoryIndex.load("S3").chunks}, full_prompts()
    line = table(MODELS)
    if judged:
        line("**맞음** (LLM까지 간 34)", lambda m: f"{sum(judged[i, m]['correct'] for i in ids)}/{len(ids)}")
        for g in "ABCD":
            some = [i for i in ids if items[i]["group"] == g]
            line(f"맞음 {g}", lambda m: f"{sum(judged[i, m]['correct'] for i in some)}/{len(some)}")
        line("근거에 없는 것을 지어낸 답(채점자)", lambda m: sum(judged[i, m]["invented"] for i in ids))
        line("가족의 값을 섞은 답(채점자)", lambda m: sum(judged[i, m]["family"] for i in ids))
    # 넘긴 글 전체(질문, 조건, 근거)에 없는 금액·날짜·비율
    outside = {(i, m): unsupported(got[i, m]["result"]["answer"], [said[i]["prompt"]]) for i in ids for m in MODELS if "result" in got[i, m]}
    line("넘긴 글에 없는 값이 있는 답(코드)", lambda m: sum(bool(outside.get((i, m))) for i in ids))
    line("상태가 묶음과 맞음", lambda m: sum(got[i, m].get("result", {}).get("status") == STATUS[items[i]["group"]] for i in ids))
    line("되물은 답", lambda m: sum(got[i, m].get("result", {}).get("status") == "need_info" for i in ids))
    cost_rows(line, by)
    if judged:
        for m in MODELS[1:]:
            print(f"{m}: Opus 4.8보다 좋아짐 {[i for i in ids if judged[i, m]['correct'] and not judged[i, OPUS]['correct']]} 나빠짐 {[i for i in ids if judged[i, OPUS]['correct'] and not judged[i, m]['correct']]}")
    print("넘긴 글에 없는 값:", {f"{i}/{m}": v for (i, m), v in outside.items() if v})
    if detail:
        for i in ids:
            print(f"\n### {i} ({items[i]['group']}) {items[i]['question']}\n정답: {items[i]['answer']}")
            for m in MODELS:
                j = judged.get((i, m), {})
                print(f"- {m} [{got[i, m].get('result', {}).get('status')}] {'' if not j else '맞음' if j['correct'] else '틀림'} {j.get('why', '')}\n  {got[i, m].get('result', {}).get('answer')}")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("what", choices=("extract", "sheet", "answer"))
    parser.add_argument("folder", type=Path, nargs="?")
    parser.add_argument("--detail", action="store_true")
    args = parser.parse_args()
    sheet(args.folder) if args.what == "sheet" else {"extract": extract, "answer": answer}[args.what](args.detail)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
