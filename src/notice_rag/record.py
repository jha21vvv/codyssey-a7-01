"""한 차례를 한 줄 JSON으로 남기기. 질문, 조건, 질의, 찾은 근거, 판단, 걸린 시간, 다시 찾은 까닭을 적는다.

    record.write(폴더, 사용자의 말, take_turn이 돌려준 Reply)

기본은 시연용이다. 물음과 답의 글, 나이와 소득 같은 사람의 값, 예산, LLM이 쓴 질의를 가린다. raw=True는 평가할 때만 쓴다.
기록은 git 저장소 밖에 쓴다. 저장소 안의 폴더를 주면 오류를 낸다. 커밋에 섞이지 않게 하려는 것이다.
"""

import json
from datetime import datetime
from pathlib import Path

FOLDER = Path.home() / ".notice_rag" / "logs"
HIDE = "가림"
BUDGET = ("deposit_max", "rent_max")


def line_of(text, reply, raw=False, at=None):
    """→ 기록 한 줄에 담을 dict"""
    log = reply.log
    conditions, retry, answers = log["conditions"], log.get("retry"), log.get("answers", [])
    row = {
        "at": (at or datetime.now().astimezone()).isoformat(timespec="seconds"),
        "question": text if raw else f"{HIDE}({len(text)}자)",
        "read_as": log["question"] if raw else HIDE,
        "intent": log["intent"],
        "asked": conditions["asked"],
        "search": [
            {
                "notice": r["notice"],
                "field": r["field"],
                "value": r["value"] if raw or r["field"] not in BUDGET else HIDE,
            }
            for r in conditions["search"]
        ],
        "applicant": [
            {"whose": r["whose"], "field": r["field"], "value": r["value"] if raw else HIDE}
            for r in conditions["applicant"]
        ],
        "action": reply.action,
        "doc_ids": reply.doc_ids,
        "ask": reply.ask,
        "evidence": log.get("evidence", []),
        "sources": [{"doc_id": s["doc_id"], "pages": s["pages"]} for s in reply.sources],
        "statuses": [a["status"] for a in answers],
        "retry": None,
        "blocked": log.get("blocked", []) if raw else len(log.get("blocked", [])),
        "models": sorted(
            {x["model"] for x in (log["heard"], *answers) if x.get("model")}
        ),  # 응답이 알려 준 이름. 부른 것과 다를 수 있다
        "seconds": {k: round(v, 2) for k, v in log.get("seconds", {}).items()},
        "tokens": {
            "input": log["heard"]["input_tokens"] + sum(a["input_tokens"] for a in answers),
            "output": log["heard"]["output_tokens"] + sum(a["output_tokens"] for a in answers),
        },
    }
    if retry:  # 까닭과 질의에는 물음에서 온 말과 금액이 들어 있다
        row["retry"] = {
            "why": retry["why"] if raw else [w.split(":")[0] for w in retry["why"]],
            "query": retry["query"] if raw else HIDE,
            "first": retry["first"],
            "found": retry["found"],
            "taken": retry["taken"],
            "error": retry.get("error", ""),
        }
    if raw:
        row["answer"] = reply.text
    return row


def write(folder, text, reply, raw=False):
    """폴더의 `날짜.jsonl`에 한 줄을 더한다 → 쓴 파일"""
    folder = Path(folder).expanduser().resolve()
    if any(
        (p / ".git").exists() for p in (folder, *folder.parents)
    ):  # 이 저장소를 품은 바깥 저장소에도 쓰지 않는다
        raise ValueError("기록은 git 저장소 밖의 폴더에 쓴다")
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{datetime.now():%Y-%m-%d}.jsonl"
    with open(path, "a", encoding="utf-8", newline="\n") as f:
        f.write(json.dumps(line_of(text, reply, raw), ensure_ascii=False) + "\n")
    return path
