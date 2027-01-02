"""대조한 AI의 판정을 섞은 값의 답과 맞춰 본다.

    python experiments/normalization/score_values.py 작업폴더 [기록할 파일]

섞은 값을 10개 가운데 9개 이상 찾아야 그 대조를 믿는다(check_rules.md의 3절).
"""
import json
import sys
from collections import Counter
from pathlib import Path


def main():
    work = Path(sys.argv[1])
    key = {k["no"]: k for k in json.loads((work / "key.json").read_text(encoding="utf-8"))}
    said = {}
    for path in sorted(work.glob("batch*/result.jsonl")):
        for line in path.read_text(encoding="utf-8-sig").splitlines():
            if line.strip():
                r = json.loads(line)
                said[int(r["no"])] = r
    print("답한 문항", len(said), "/", len(key), "없는 번호", sorted(set(key) - set(said))[:30])
    planted = [k for k in key.values() if k["planted"] and k["no"] in said]
    found = [k for k in planted if said[k["no"]]["verdict"] == "틀림"]
    print(f"섞은 값 {len(planted)}개 가운데 찾은 것 {len(found)}개")
    for k in planted:
        if k not in found:
            print("  못 찾음", k["no"], k["planted"], said[k["no"]])
    real = [k for k in key.values() if not k["planted"] and k["no"] in said]
    print("뽑은 값", len(real), dict(Counter((k["file"], said[k["no"]]["verdict"]) for k in real)))
    for k in real:
        if said[k["no"]]["verdict"] != "맞음":
            print(" ", said[k["no"]]["verdict"], k["no"], k["table_id"], k["page"] or k["source_row"], k["column"], k["value"], "|", said[k["no"]]["read"], "|", said[k["no"]]["note"])
    if len(sys.argv) > 2:
        with open(sys.argv[2], "w", encoding="utf-8", newline="\n") as f:
            for n, k in sorted(key.items()):
                f.write(json.dumps({x: k[x] for x in k if x not in ("batch",)} | {x: said[n][x] for x in ("read", "verdict", "note")}, ensure_ascii=False) + "\n")


if __name__ == "__main__":
    main()
