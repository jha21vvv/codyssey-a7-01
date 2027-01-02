"""평가용으로 떼어 둔 공고의 번호 (D-018). 명령줄 대화, MCP, 화면이 모두 여기의 기본값을 쓴다.

불러 쓰는 코드와 재는 도구에는 막힌 채이고, 환경 변수 NOTICE_RAG_OPEN_HELD_OUT=1로 연다. 최종 평가가 끝났으므로 사람이 켜는 명령(대화, 화면, MCP, 찾기)은 open_up()으로 처음부터 연다. 그때도 0을 주면 막힌다.
"""

import json
import os
from functools import lru_cache
from pathlib import Path

SWITCH = "NOTICE_RAG_OPEN_HELD_OUT"
LIST = Path(__file__).resolve().parents[2] / "eval" / "final_notices.json"


@lru_cache(1)
def listed():
    found = json.loads(LIST.read_text(encoding="utf-8"))
    return frozenset(found["final"].values()) | frozenset(found["held_out_with_them"])


def held_out():
    """→ 막을 공고의 번호. 스위치를 켰으면 비어 있다. 목록을 읽지 못하면 오류를 내고 멈춘다. 모르고 여는 일이 없게 한다."""
    return frozenset() if os.environ.get(SWITCH) == "1" else listed()


def open_up():
    """사람이 켜는 명령의 맨 앞에서만 부른다. 이미 정한 값이 있으면 그대로 둔다."""
    os.environ.setdefault(SWITCH, "1")
