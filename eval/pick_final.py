"""최종 문항을 낼 공고 10개를 유형마다 하나씩 뽑는다. 한 번만 돌렸고 결과는 final_notices.json에 있다.

뺀 것: 개발용 5개(08, 13, 25, 27, 45), 추출 코드를 고치며 본 10개(07, 12, 15, 18, 34, 39, 40, 41, 48, 50),
13번과 같은 단지가 든 10번, 27번과 유사도가 0.8 이상인 30번, 소득표가 27번과 같은 35번.
"""

import json
import random
from pathlib import Path

SEED = 20261230
STRATA = {
    "청년안심주택": ["01", "02", "03", "04"],
    "행복주택 (SH)": ["05", "06"],
    "행복주택 (LH)": ["09", "11", "14"],
    "신혼희망타운 행복주택 (LH)": ["16", "17", "19"],
    "매입임대 청년 (LH)": ["20", "21", "22", "26"],
    "매입임대 청년 (SH)": ["23", "24"],
    "매입임대 신혼·신생아": ["28", "29", "31", "32", "33", "36"],
    "매입임대 기숙사형": ["37", "38"],
    "장기전세주택": ["42", "43", "44"],
    "미리내집": ["46", "47", "49"],
}
CLUSTERS = [
    ["20", "21", "22", "26"],
    ["27", "30"],
    ["28", "32"],
    ["38", "39"],
]  # 유사도 0.8 이상으로 이어진 공고

if __name__ == "__main__":
    pick = random.Random(SEED)
    final = {name: pick.choice(ids) for name, ids in STRATA.items()}
    chosen = set(final.values())
    held = sorted({d for c in CLUSTERS if chosen & set(c) for d in c} - chosen)
    out = {"seed": SEED, "final": final, "held_out_with_them": held}
    Path(__file__).with_name("final_notices.json").write_text(
        json.dumps(out, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps(out, ensure_ascii=False, indent=2))
