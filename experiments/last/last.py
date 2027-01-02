"""지금 코드를 처음 보는 40문항으로 마지막으로 한 번 잰다. 규칙은 rules.md다. 받고 채점하는 일은 fresh.py와 최종 평가의 도구가 그대로 한다.

    python experiments/last/last.py ask --first 20 --env-file 설정_파일          # 정해 둔 차례의 앞 20개. 이어서 --first 40
    python experiments/last/last.py make 저장소_밖의_폴더                         # compare와 join도 최종 평가와 같다
    python experiments/last/last.py report
"""
import argparse
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
ARGV, sys.argv = sys.argv, sys.argv[:1]          # fresh.py는 불러올 때 인자를 본다
sys.path.insert(0, str(HERE.parent / "fresh"))
import fresh  # noqa: E402

SOURCE, CAP = "6aa8f24", 700_000          # 재는 src의 커밋, 토큰의 한도(입력과 출력의 합)
fresh.ARMS, fresh.PAIRS = {"now": "지금"}, ()
fresh.HERE, fresh.QUESTIONS = HERE, ROOT / "eval/last_questions.jsonl"
fresh.place = SimpleNamespace(final=True, out=HERE, questions=fresh.QUESTIONS)


def ask(env_file, first):
    """src가 정한 커밋과 같은지 보고, 정해 둔 차례의 앞에서 first개까지 받는다."""
    if subprocess.run(["git", "-C", str(ROOT), "diff", "--quiet", SOURCE, "--", "src"]).returncode:
        raise SystemExit(f"멈춘다: src가 {SOURCE}과 다르다")
    if fresh.run.git("status", "--porcelain", "--", "experiments/last/last.py", "experiments/last/rules.md").strip():
        raise SystemExit("멈춘다: 커밋하지 않은 것이 있다")
    if not Path(fresh.conversation.__file__).resolve().is_relative_to(ROOT):
        raise SystemExit("멈춘다: 다른 폴더의 코드를 불러왔다")
    order = fresh.run.in_order
    fresh.run.in_order = lambda items: order(items)[:first]
    fresh.ask("now", env_file, CAP)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("what", choices=("ask", "make", "compare", "join", "report"))
    parser.add_argument("folder", nargs="?", type=Path)
    parser.add_argument("--env-file", type=Path)
    parser.add_argument("--first", type=int, default=40)
    args = parser.parse_args(ARGV[1:])
    sys.stdout.reconfigure(encoding="utf-8")
    fresh.grade.answers_of = fresh.answers_of
    if args.what == "ask":
        ask(args.env_file, args.first)
    elif args.what == "make":
        fresh.grade.make(fresh.place, args.folder, None, None)
    elif args.what == "compare":
        fresh.grade.compare(args.folder)
    elif args.what == "join":
        if (HERE / "judged.jsonl").exists():
            raise SystemExit("이미 합친 판정이 있다. 덮어쓰지 않는다")
        fresh.grade.join(fresh.place, args.folder, "")
    else:
        fresh.show()


if __name__ == "__main__":
    main()
