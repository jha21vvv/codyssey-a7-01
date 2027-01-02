"""조건식을 한 곳씩 바꾼 코드를 시험이 잡는지 센다. LLM을 부르지 않는다.

    python experiments/memory/mutate.py 저장소_밖의_빈_폴더 > experiments/memory/mutants.txt          # 약 6분

저장소의 파일은 건드리지 않는다. 준 폴더에 복사본 셋을 만들어 그 안에서만 바꾼다(저장소가 동기화 폴더에 있으면 잠깐 바꾼 파일이 남을 수 있다).
바꾸는 것: `and`와 `or`의 항을 하나씩 빼기, `if`를 늘 참이나 거짓으로, 목록을 거르지 않기.
살아남은 것이 모두 빠진 시험은 아니다. 겹쳐 막는 조건이나 지금의 공고에서는 갈리지 않는 조건을 빼도 결과가 같다.
"""
import argparse
import ast
import os
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
COPIES = 3
WHERE = {"memory.py": None, "conversation.py": {"facts", "drop_far_region", "table_lines", "table_evidence", "gather", "describe", "new_notes", "take_turn"}, "understand.py": {"give_back", "not_the_parents"},
         "asking.py": {"years_married", "missing_of_money", "missing_of", "decide", "ask_for", "choose_focus", "__init__"}}          # None이면 파일 전체
TESTS = ("test_memory", "test_conversation", "test_asking", "test_understand", "test_lookup")
NOT_COPIED = ("__pycache__", "dev_questions_2.jsonl", "new_dialogues.jsonl", "reviews", "raw", "chunks", "vectors", "*.pdf")


def mutants(path, only):
    """→ (파일, 함수, 줄, 바꾼 것, 바꾼 코드)"""
    source = path.read_text(encoding="utf-8")
    raw, starts = source.encode(), [0]
    for line in source.splitlines(keepends=True):
        starts.append(starts[-1] + len(line.encode()))
    span = lambda n: (starts[n.lineno - 1] + n.col_offset, starts[n.end_lineno - 1] + n.end_col_offset)
    text = lambda n: raw[slice(*span(n))].decode()
    for function in (n for n in ast.walk(ast.parse(source)) if isinstance(n, ast.FunctionDef) and (only is None or n.name in only)):
        for n in ast.walk(function):
            jobs = []
            if isinstance(n, ast.BoolOp):
                joint = " and " if isinstance(n.op, ast.And) else " or "
                jobs = [(n, "(" + joint.join(f"({text(v)})" for v in n.values if v is not gone) + ")", f"뺌 `{text(gone)}`") for gone in n.values]
            elif isinstance(n, (ast.If, ast.IfExp)) and not isinstance(n.test, ast.BoolOp):
                jobs = [(n.test, "True", f"참 `{text(n.test)}`"), (n.test, "False", f"거짓 `{text(n.test)}`")]
            elif isinstance(n, ast.comprehension):
                jobs = [(t, "True", f"거르지 않음 `{text(t)}`") for t in n.ifs if not isinstance(t, ast.BoolOp)]
            for node, new, what in jobs:
                a, b = span(node)
                yield path.name, function.name, node.lineno, " ".join(what.split()), (raw[:a] + new.encode() + raw[b:]).decode()


def passes(copy):
    env = {**os.environ, "PYTHONPATH": str(copy / "src"), "PYTHONDONTWRITEBYTECODE": "1", "PYTHONIOENCODING": "utf-8"}
    try:
        return subprocess.run([sys.executable, "-m", "unittest", "-f", *TESTS], cwd=copy / "tests", env=env, capture_output=True, timeout=60).returncode == 0
    except subprocess.TimeoutExpired:
        return False


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("folder", type=Path)
    folder = parser.parse_args().folder.resolve()
    sys.stdout.reconfigure(encoding="utf-8")
    if folder.is_relative_to(ROOT) or folder.exists() and any(folder.iterdir()):
        parser.error("저장소 밖의 빈 폴더를 준다")
    copies = [folder / str(i) for i in range(COPIES)]
    for copy in copies:
        for name in ("src", "tests", "eval", "data"):
            shutil.copytree(ROOT / name, copy / name, ignore=shutil.ignore_patterns(*NOT_COPIED))
    if not passes(copies[0]):
        sys.exit("바꾸기 전의 시험이 통과하지 않는다")
    todo = list({m[-1]: m for name, only in WHERE.items() for m in mutants(copies[0] / "src/notice_rag" / name, only)}.values())

    def survivors(i):
        left = []
        for *where, code in todo[i::COPIES]:
            path = copies[i] / "src/notice_rag" / where[0]
            keep = path.read_bytes()
            path.write_text(code, encoding="utf-8", newline="")
            if passes(copies[i]):
                left.append(where)
            path.write_bytes(keep)
        return left

    with ThreadPoolExecutor(COPIES) as pool:
        left = sorted(m for part in pool.map(survivors, range(COPIES)) for m in part)
    print(f"바꾼 곳 {len(todo)}, 시험이 잡지 못한 곳 {len(left)}")
    for name, function, line, what in left:
        print(f"{name}:{line} {function} {what}"[:230])


if __name__ == "__main__":
    main()
