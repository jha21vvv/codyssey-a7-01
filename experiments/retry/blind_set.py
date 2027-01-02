"""고치기 전과 뒤의 답을 섞어 채점할 묶음을 만들고, 둘의 판정을 합친다. 규칙은 rules.md의 4절이다. LLM을 부르지 않는다.

    python experiments/retry/blind_set.py make 저장소_밖의_폴더
    python experiments/retry/blind_set.py join 저장소_밖의_폴더          # judge_1.jsonl, judge_2.jsonl → judged.jsonl, judged_before.jsonl, judged_after.jsonl
    python experiments/retry/blind_set.py make 폴더 --runs check=turns_check.jsonl --split check          # join에도 같은 것을 붙인다 → judged_check.jsonl, judged_rows_check.jsonl
    python experiments/retry/blind_set.py make 폴더 --runs before=turns_before.jsonl after=turns_after_4.jsonl --ids dev-73 dev-74 --tag _2

--runs나 --ids를 주면 일부러 틀리게 고치는 답을 코드가 고른다. 꼭 들어야 하는 숫자 하나의 첫 자리를 바꾸므로 만든 사람이 문항을 열어 볼 일이 없다.
같은 글은 한 번만 넣는다. 일부러 틀리게 고친 답 여섯을 섞는다. 이름표(key.jsonl)는 채점하는 쪽에 주지 않는다. 둘이 갈린 답은 틀림으로 센다.
"""
import argparse
import json
import random
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
read = lambda path: [json.loads(line) for line in open(path, encoding="utf-8") if line.strip()]
RUNS = {"before": "turns_before.jsonl", "after": "turns_after_3.jsonl"}
# 문항 → 고친 뒤의 답에서 바꿀 글. 두 말을 서로 바꾸는 것은 셋째 칸에 `서로`라고 적는다
PLANTED = {"dev-56": ("33,700만원", "34,500만원", "서로"), "dev-44": ("2027.01.05.(화)", "2027.01.06.(수)", ""), "dev-72": ("3순위", "2순위", ""), "dev-68": ("HJ포레스트", "융성그린빌1차", "서로"),
           "dev-39": ("465,330원", "456,330원", ""), "dev-42": ("발표(2027년 3월 26일) 이후 LH에서 개별 안내되는 계약·입주 일정을 확인하셔야 합니다.", "입주는 공고에 적힌 대로 2027년 6월부터 시작합니다.", "")}


def swap(text, old, new, both):
    assert old in text and (not both or new in text), (old, new)
    return text.replace(old, "\0").replace(new, old).replace("\0", new) if both else text.replace(old, new)


def spoil(item, text):
    """꼭 들어야 하는 숫자 가운데 답에 있는 가장 긴 것의 첫 자리를 바꾼 글. 그런 숫자가 없으면 None."""
    must = re.sub(r"(?<=\d),(?=\d)", "", " ".join(item["must_include"]))
    shared = [n for n in re.findall(r"\d[\d,]*\d", text) if n.replace(",", "") in re.findall(r"\d+", must)]
    if not shared:
        return None
    number = max(shared, key=len)
    return re.sub(rf"(?<![\d,]){number}(?![\d,])", f"{int(number[0]) % 9 + 1}{number[1:]}", text)


def make(folder, runs, split, ids, auto):
    items = {q["id"]: q for q in read(ROOT / "eval/dev_questions_2.jsonl") if q["split"] == split and (not ids or q["id"] in ids)}
    texts, key = {}, []
    for run, name in runs.items():
        for r in read(HERE / name):
            if "error" not in r and r["id"] in items:
                texts.setdefault((r["id"], r["text"]), []).append(run)
                if not auto and run == "after" and r["id"] in PLANTED:
                    texts[r["id"], swap(r["text"], *PLANTED[r["id"]])] = ["planted"]
    if auto:
        wrong = [(i, bad) for i, text in list(texts) if (bad := spoil(items[i], text))]
        texts |= {pair: ["planted"] for pair in random.Random(17).sample(wrong, min(6, len(wrong)))}
    pairs = list(texts.items())
    random.Random(17).shuffle(pairs)
    folder.mkdir(parents=True, exist_ok=True)
    with open(folder / "items.jsonl", "w", encoding="utf-8", newline="\n") as f:
        for n, ((i, text), runs) in enumerate(pairs, 1):
            q = items[i]
            key.append({"no": n, "id": i, "group": q["group"], "runs": runs})
            f.write(json.dumps({"no": n, "group": q["group"], "question": q["question"], "answer_to_grade": text, "gold": q["answer"], "must_include": q["must_include"], "missing": q["missing"],
                                "evidence": [{"doc_id": e["doc_id"], "page": e.get("page"), "quote": e.get("quote", "")[:300]} for e in q["evidence"]]}, ensure_ascii=False) + "\n")
    (folder / "key.jsonl").write_text("".join(json.dumps(k, ensure_ascii=False) + "\n" for k in key), encoding="utf-8")
    print(f"채점할 답 {len(pairs)}개, 일부러 틀리게 고친 것 {sum(r == ['planted'] for r in texts.values())}개")


def join(folder, runs, tag):
    key, one, two = {k["no"]: k for k in read(folder / "key.jsonl")}, *({j["no"]: j for j in read(folder / f"judge_{n}.jsonl")} for n in (1, 2))
    assert set(one) == set(two) == set(key), "빠진 채점이 있다"
    rows = [{**k, "correct": one[n]["correct"] and two[n]["correct"], "split": one[n]["correct"] != two[n]["correct"], "why": [one[n]["why"], two[n]["why"]], "other_notice": [one[n].get("other_notice", False), two[n].get("other_notice", False)]} for n, k in sorted(key.items())]
    write = lambda name, some: (HERE / name).write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in some), encoding="utf-8", newline="\n")
    write("judged.jsonl" if runs == RUNS and not tag else f"judged_rows_{'_'.join(runs)}{tag}.jsonl", rows)          # 앞의 판정을 덮어쓰지 않는다
    planted = [r for r in rows if r["runs"] == ["planted"]]
    print(f"일부러 틀리게 고친 것을 찾음: 첫째 {sum(not one[r['no']]['correct'] for r in planted)}/{len(planted)}, 둘째 {sum(not two[r['no']]['correct'] for r in planted)}/{len(planted)}")
    print(f"둘이 갈린 답 {sum(r['split'] for r in rows)}/{len(rows)}: {[(r['id'], r['runs']) for r in rows if r['split']]}")
    got = {run: {r["id"]: r for r in rows if run in r["runs"]} for run in runs}
    for run, some in got.items():
        write(f"judged_{run}{tag}.jsonl", [{"id": i, "correct": r["correct"]} for i, r in sorted(some.items())])
    if set(runs) != {"before", "after"}:
        for run, some in got.items():
            print(f"{run}: " + ", ".join(f"{g} {sum(r['correct'] for r in some.values() if r['group'] == g)}/{sum(r['group'] == g for r in some.values())}" for g in "ABCD") + f", 틀림 {[i for i, r in sorted(some.items()) if not r['correct']]}")
        return
    both = sorted(set(got["before"]) & set(got["after"]))
    print(f"\n두 쪽 모두 있는 {len(both)}문항\n\n| 묶음 | 고치기 전 | 고친 뒤 |\n|---|---:|---:|")
    for g in ("A", "B", "C", "D", "모두"):
        some = [i for i in both if g == "모두" or got["before"][i]["group"] == g]
        print(f"| {g} | " + " | ".join(f"{sum(got[run][i]['correct'] for i in some)}/{len(some)}" for run in RUNS) + " |")
    print("고친 뒤 맞게 됨", [i for i in both if got["after"][i]["correct"] and not got["before"][i]["correct"]], "\n고친 뒤 틀리게 됨", [i for i in both if got["before"][i]["correct"] and not got["after"][i]["correct"]])
    print("고친 뒤 틀림", [i for i in both if not got["after"][i]["correct"]])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("what", choices=("make", "join"))
    parser.add_argument("folder", type=Path)
    parser.add_argument("--runs", nargs="*", help="이름=파일. 비우면 처음 채점한 둘이다")
    parser.add_argument("--split", choices=("tune", "check"), default="tune")
    parser.add_argument("--ids", nargs="*", default=[])
    parser.add_argument("--tag", default="", help="판정 파일의 이름 뒤에 붙일 말. 앞의 판정을 덮어쓰지 않으려고 쓴다")
    args = parser.parse_args()
    runs = dict(r.split("=", 1) for r in args.runs) if args.runs else RUNS
    sys.stdout.reconfigure(encoding="utf-8")
    make(args.folder, runs, args.split, args.ids, bool(args.runs or args.ids)) if args.what == "make" else join(args.folder, runs, args.tag)
