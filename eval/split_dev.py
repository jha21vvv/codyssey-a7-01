"""새 개발 60문항을 tune 40개와 check 20개로 나눈다. 확인이 끝난 뒤 한 번만 돌렸다. 규칙은 question_rules.md의 2절.

python eval/split_dev.py            # 파일에 적힌 split이 이 뽑기와 같은지 본다
python eval/split_dev.py --write    # 파일에 적는다
"""

import json
import random
import sys
from collections import Counter
from pathlib import Path

SEED = 20270101
CHECK = {"A": 9, "B": 5, "C": 3, "D": 3}
PATH = Path(__file__).with_name("dev_questions_2.jsonl")


def assign(questions):
    """묶음마다 번호 순서로 놓고 씨앗값으로 섞어, 앞에서부터 정한 수만큼 check로 고른다."""
    chosen = set()
    for group, count in CHECK.items():
        ids = sorted(q["id"] for q in questions if q["group"] == group)
        random.Random(SEED).shuffle(ids)
        chosen |= set(ids[:count])
    return {q["id"]: "check" if q["id"] in chosen else "tune" for q in questions}


def main():
    questions = [
        json.loads(line) for line in PATH.read_text(encoding="utf-8").splitlines() if line.strip()
    ]
    split = assign(questions)
    if "--write" in sys.argv[1:]:
        for q in questions:
            q["split"] = split[q["id"]]
        PATH.write_text(
            "".join(json.dumps(q, ensure_ascii=False) + "\n" for q in questions),
            encoding="utf-8",
            newline="\n",
        )
    different = [q["id"] for q in questions if q["split"] != split[q["id"]]]
    counts = Counter((q["group"], q["split"]) for q in questions)
    print(
        {f"{g} {s}": n for (g, s), n in sorted(counts.items())},
        "뽑은 것과 같음" if not different else f"다름: {different}",
    )
    return 1 if different else 0


if __name__ == "__main__":
    sys.exit(main())
