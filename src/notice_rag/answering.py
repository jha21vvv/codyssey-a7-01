"""찾은 근거로 답 쓰기. LLM은 답을 쓰고, 답 속의 값이 근거에 있는지는 코드가 본다 (D-009).

    python -m notice_rag.answering "서울가좌 행복주택 보증금 얼마예요?" --doc 13 --env-file 저장소_밖의_설정_파일

키와 주소는 환경 변수 ANTHROPIC_API_KEY, ANTHROPIC_BASE_URL이나 --env-file에서 읽는다. 키를 저장소 안에 두지 않는다.
질문과 찾은 근거가 외부 API로 나간다.
"""

import argparse
import json
import re
import sys
import time
from pathlib import Path

from notice_rag.held import held_out, open_up
from notice_rag.search import Searcher
from notice_rag.values import unsupported
from preprocessing.chunking import passage

ROOT = Path(__file__).resolve().parents[2]
MODEL = (
    "claude-haiku-4"  # 코디세이 API의 이름. 응답의 model은 claude-haiku-4-5-20251001이다 (D-033)
)
TOP_K = 5  # 검색 목표(상위 5개)와 같은 수
SETTINGS = {
    "max_tokens": 16000,
    "thinking": {"type": "adaptive"},
    "output_config": {
        "effort": "medium",
        "format": {
            "type": "json_schema",
            "schema": {
                "type": "object",
                "properties": {
                    "answer": {"type": "string"},
                    "used": {"type": "array", "items": {"type": "integer"}},
                    "status": {"type": "string", "enum": ["answered", "need_info", "not_found"]},
                },
                "required": ["answer", "used", "status"],
                "additionalProperties": False,
            },
        },
    },
}
PROMPT = """## 질문
{question}

## 파악한 조건
{conditions}

## 찾은 근거
공고문에서 찾은 글이다. 점수는 검색 점수이고 높을수록 앞에 있다. 관계없는 것이 섞여 있을 수 있다.

{evidence}

## 할 일
근거가 질문의 공고와 조건에 맞는지 다시 확인한 뒤 답한다.
- 근거에 있는 내용으로만 답한다. 금액, 날짜, 비율은 근거의 값을 그대로 옮긴다.
- 질문에 없는 조건에 따라 답이 달라지면 경우를 나눠 모두 답한다.
- 어느 공고인지 알 수 없거나, 그 사람의 조건을 몰라 판단할 수 없으면 빠진 것을 한 번에 되묻는다.
- 물은 것이 근거에 없으면 없다고 말하고, 근거에 확인할 곳이 있으면 알려 준다.
- 존댓말로 결론부터 짧게 쓴다. 근거 번호는 답에 쓰지 않는다.

answer에는 답을, used에는 답에 쓴 근거의 번호를, status에는 답했으면 answered, 되물었으면 need_info, 근거에 없다고 했으면 not_found를 적는다."""


def load_titles():
    """공고 번호 → 기관과 제목"""
    rows = map(json.loads, (ROOT / "data/metadata.jsonl").read_text(encoding="utf-8").splitlines())
    return {r["doc_id"]: f"{r['agency']} {r['title']}" for r in rows}


def make_client(env_file=None):
    """설정 파일에서는 ANTHROPIC_으로 시작하는 두 값만 읽는다. 값을 출력하지 않는다."""
    from anthropic import Anthropic

    if env_file is None:
        return Anthropic(timeout=180)
    pairs = (
        line.split("=", 1)
        for line in Path(env_file).read_text(encoding="utf-8").splitlines()
        if "=" in line and not line.lstrip().startswith("#")
    )
    env = {k.strip(): v.strip().strip("\"'") for k, v in pairs}
    return Anthropic(
        api_key=env["ANTHROPIC_API_KEY"], base_url=env.get("ANTHROPIC_BASE_URL"), timeout=180
    )


def build_prompt(question, found, titles, conditions=None):
    """found는 Searcher.search의 결과 [(점수, 청크)]. 번호는 1부터 붙인다."""
    evidence = "\n\n".join(
        f"[{n}] 점수 {score:.4f} · {titles[c['doc_id']]} · {', '.join(map(str, c['pages']))}쪽\n{passage(c)}"
        for n, (score, c) in enumerate(found, 1)
    )
    return PROMPT.format(
        question=question,
        conditions=conditions or "따로 뽑지 않았다. 질문에서 읽는다.",
        evidence=evidence or "찾은 것이 없다.",
    )


class WrongModel(RuntimeError):
    """API가 부른 것과 다른 모델로 답했다."""


def same_model(asked, got):
    """응답의 모델이 부른 것인지. 앞에 회사 이름이, 뒤에 날짜나 판이 붙은 것은 같은 모델이다(`anthropic/claude-opus-4-8`, `claude-opus-4-8-20260601`)."""
    return bool(re.search(rf"(?:^|[/.:]){re.escape(asked)}(?![0-9A-Za-z])", got))


def answered_by(model, message):
    """→ 응답이 알려 준 모델의 이름. 부른 것이 아니면 오류를 낸다. 코디세이 API가 알리지 않고 다른 모델로 답한 적이 있다 (D-013). 이름이 없으면(저장한 답, 시험) 그대로 둔다."""
    name = getattr(message, "model", None)
    if name and not same_model(model, name):
        raise WrongModel(f"{model}을 불렀는데 {name}이 답했다")
    return name


def write_answer(client, prompt, model=MODEL, settings=SETTINGS):
    """→ 답, 쓴 근거 번호, 상태, 걸린 시간, 토큰, 응답한 모델. 형식대로 끝나지 않거나 다른 모델이 답하면 오류를 낸다."""
    start = time.perf_counter()
    message = client.messages.create(
        model=model, messages=[{"role": "user", "content": prompt}], **settings
    )
    seconds, name = time.perf_counter() - start, answered_by(model, message)
    if message.stop_reason != "end_turn":
        raise RuntimeError(f"답이 끝나지 않음: {message.stop_reason}")
    result = json.loads(next(b.text for b in message.content if b.type == "text"))
    return {
        **result,
        "seconds": round(seconds, 2),
        "input_tokens": message.usage.input_tokens,
        "output_tokens": message.usage.output_tokens,
        "model": name,
    }


def check(question, found, result):
    """코드로 보는 것: 없는 근거 번호, 쓴 근거에 없는 값, 찾은 근거 전체에도 없는 값. 질문에 있던 값은 괜찮다."""
    texts = {n: passage(c) for n, (_, c) in enumerate(found, 1)}
    return {
        "bad_numbers": [n for n in result["used"] if n not in texts],
        "not_in_used": unsupported(
            result["answer"], [question] + [texts[n] for n in result["used"] if n in texts]
        ),
        "not_in_found": unsupported(result["answer"], [question, *texts.values()]),
    }


def main():
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("question")
    parser.add_argument("--doc", nargs="+", metavar="공고번호", help="이 공고에서만 찾는다")
    parser.add_argument("--env-file", type=Path)
    args = parser.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    titles = load_titles()
    allowed = [
        d for d in args.doc or titles if d not in held_out()
    ]  # 평가용으로 떼어 둔 공고의 글은 LLM에 보내지 않는다
    if not allowed:
        raise SystemExit("평가용으로 떼어 둔 공고다")
    found = Searcher.load().search(args.question, TOP_K, allowed)
    conditions = "공고: " + ", ".join(titles[d] for d in args.doc) if args.doc else None
    result = write_answer(
        make_client(args.env_file), build_prompt(args.question, found, titles, conditions)
    )
    print(result["answer"], "\n")
    for n in result["used"]:
        if 1 <= n <= len(found):
            chunk = found[n - 1][1]
            print(f"출처: {titles[chunk['doc_id']]} {', '.join(map(str, chunk['pages']))}쪽")
    checked = check(args.question, found, result)
    if checked["not_in_used"]:
        print(f"주의: 쓴 근거에 없는 값 {checked['not_in_used']}")
    print(
        f"({result['status']}, {result['seconds']}초, 입력 {result['input_tokens']} 출력 {result['output_tokens']}토큰)"
    )


if __name__ == "__main__":
    open_up()
    main()
