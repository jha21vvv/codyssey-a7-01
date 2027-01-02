"""되묻기와 근거 찾기를 고치기 전과 뒤를 처음 보는 40문항으로 견준다. 규칙은 rules.md다. 받고 채점하는 일은 fresh.py와 최종 평가의 도구가 그대로 한다.

    python experiments/again/again.py ask now --first 20 --env-file 설정_파일
    python experiments/again/again.py ask old --first 20 --env-file 설정_파일 --out 저장소의_experiments/again          # src만 옛 커밋으로 되돌려 커밋한 복제본에서 돌린다
    python experiments/again/again.py make 저장소_밖의_폴더                 # compare와 join도 최종 평가와 같다
    python experiments/again/again.py report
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

SOURCE = {"old": "0e1fbdc", "now": "9b0a784"}          # 방법 → src의 커밋
CAP = 1_100_000
fresh.ARMS = {"old": "고치기 전", "now": "지금"}
fresh.PAIRS = (("old", "now"),)
fresh.QUESTIONS = ROOT / "eval/again_questions.jsonl"


def put_in(out):
    fresh.HERE = out
    fresh.place = SimpleNamespace(final=True, out=out, questions=fresh.QUESTIONS)


def ask(arm, env_file, first):
    """src가 그 방법의 커밋과 같은지 보고, 정해 둔 차례의 앞에서 first개까지 받는다."""
    if subprocess.run(["git", "-C", str(ROOT), "diff", "--quiet", SOURCE[arm], "--", "src"]).returncode:
        raise SystemExit(f"멈춘다: src가 {SOURCE[arm]}과 다르다")
    if fresh.run.git("status", "--porcelain", "--", "experiments/again/again.py", "experiments/again/rules.md").strip():
        raise SystemExit("멈춘다: 커밋하지 않은 것이 있다")
    if not str(Path(fresh.conversation.__file__).resolve()).startswith(str(ROOT)):
        raise SystemExit("멈춘다: 다른 폴더의 코드를 불러왔다")
    order = fresh.run.in_order
    fresh.run.in_order = lambda items: order(items)[:first]
    fresh.ask(arm, env_file, CAP)


def whose(old, now):
    """두 답의 차이가 어디서 왔는지"""
    plain = lambda r: [sorted(map(str, r.get(k) or [])) for k in ("ask", "doc_ids")] + [r.get("action") == "ask", r.get("intent"), str({k: v for k, v in (r.get("heard") or {}).items() if k != "seconds"}), str(r.get("state"))]
    given = lambda r: [(e["doc_id"], e["pages"], e.get("chunk_id"), e.get("table")) for e in r.get("evidence") or []]
    return "첫째 되묻기 고침(조건이나 되묻기)" if plain(old) != plain(now) else "빠진 근거 고침(넘긴 글)" if given(old) != given(now) or old["text"] != now["text"] else "같음"


def show():
    fresh.show()
    rows = {arm: {r["id"]: r for r in fresh.run.read(fresh.path_of(arm))} for arm in fresh.ARMS}
    judged = {(j["id"], j["method"]): j["correct"] for j in fresh.run.read(fresh.HERE / "judged.jsonl")}
    lines = ["", "| 맞음이 갈린 문항 | 고치기 전 → 지금 | 차이가 온 곳 |", "|---|---|---|"]
    for i in sorted(rows["old"]):
        a, b = (judged.get((i, arm), False) for arm in ("old", "now"))
        if a != b:
            lines.append(f"| {i} | {'좋아짐' if b else '나빠짐'} | {whose(rows['old'][i], rows['now'][i])} |")
    count = [whose(rows["old"][i], rows["now"][i]) for i in rows["old"]]
    lines += ["", "답이 달라진 곳: " + ", ".join(f"{name} {count.count(name)}" for name in sorted(set(count)))]
    text = "\n".join(lines) + "\n"
    with open(fresh.HERE / "report.md", "a", encoding="utf-8", newline="\n") as f:
        f.write(text)
    print(text)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("what", choices=("ask", "make", "compare", "join", "report"))
    parser.add_argument("target", nargs="?")
    parser.add_argument("--env-file", type=Path)
    parser.add_argument("--first", type=int, default=40)
    parser.add_argument("--out", type=Path, default=HERE)
    args = parser.parse_args(ARGV[1:])
    sys.stdout.reconfigure(encoding="utf-8")
    put_in(args.out.resolve())
    fresh.grade.answers_of = fresh.answers_of
    if args.what == "ask":
        if args.target not in SOURCE:
            parser.error("방법은 old와 now다")
        ask(args.target, args.env_file, args.first)
    elif args.what == "make":
        fresh.grade.make(fresh.place, Path(args.target), None, None)
    elif args.what == "compare":
        fresh.grade.compare(Path(args.target))
    elif args.what == "join":
        if (fresh.HERE / "judged.jsonl").exists():
            raise SystemExit("이미 합친 판정이 있다. 덮어쓰지 않는다")
        fresh.grade.join(fresh.place, Path(args.target), "")
    else:
        show()


if __name__ == "__main__":
    main()
