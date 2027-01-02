"""두 채점자의 판정과 갈린 것을 가린 셋째의 판정을 합치고 모델을 드러낸다.

    python experiments/llm_choice/merge.py 채점_폴더        # result_a·b·c.jsonl → judges.jsonl(판정 그대로), judged.jsonl(정한 판정)
    python experiments/llm_choice/merge.py                 # judges.jsonl에서 judged.jsonl을 다시 만든다
    python experiments/llm_choice/merge.py --at experiments/llm_choice/effort [채점_폴더]        # 강도를 견준 것
"""
import argparse
import json
import sys
from pathlib import Path

parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
parser.add_argument("folder", type=Path, nargs="?")
parser.add_argument("--at", type=Path, default=Path(__file__).resolve().parent, help="key.json이 있는 곳")
args = parser.parse_args()
HERE, FIELDS = args.at, ("correct", "invented", "family")
read = lambda path: [json.loads(line) for line in Path(path).read_text(encoding="utf-8").splitlines() if line.strip()]
write = lambda name, rows: (HERE / name).write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8", newline="\n")
sys.stdout.reconfigure(encoding="utf-8")
if args.folder:
    write("judges.jsonl", [{"by": who, **r} for who in "abc" for r in read(args.folder / f"result_{who}.jsonl")])
key, rows = json.loads((HERE / "key.json").read_text(encoding="utf-8")), read(HERE / "judges.jsonl")
a, b = ({(r["id"], r["label"]): r for r in rows if r["by"] == who} for who in "ab")
third, out, split = {(r["id"], r["label"], r["field"]): r for r in rows if r["by"] == "c"}, [], {f: 0 for f in FIELDS}
for i, letters in key.items():
    for letter, model in letters.items():
        one, two, final, notes = a[i, letter], b[i, letter], {}, []
        for f in FIELDS:
            final[f] = one[f]
            if one[f] != two[f]:
                split[f] += 1
                final[f] = third[i, letter, f]["value"]
                notes.append(f"{f}: {third[i, letter, f]['why']}")
        why = next(r["why"] for r in (one, two) if r["correct"] == final["correct"])
        out.append({"id": i, "label": letter, "model": model, **final, "doubt": one["doubt"] or two["doubt"], "why": why, **({"third": notes} if notes else {})})
write("judged.jsonl", out)
planted = [r for r in out if r["model"] == "planted"]
print(f"판정 {len(out)}개, 갈림 {split}, 섞은 틀린 답을 찾음 {sum(not r['correct'] for r in planted)}/{len(planted)}")
