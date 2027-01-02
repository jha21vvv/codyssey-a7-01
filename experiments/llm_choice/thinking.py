"""답의 출력 토큰 가운데 화면에 보이지 않는 것(생각)이 얼마인지 어림한다. 토큰만 세고 답을 새로 받지 않는다.

    python experiments/llm_choice/thinking.py --env-file 저장소_밖의_설정_파일       # 세어 visible.json에 남긴다
    python experiments/llm_choice/thinking.py                                    # 남긴 것으로 다시 보인다
"""
import argparse
import json
import statistics
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "src"))
from notice_rag.answering import make_client  # noqa: E402

SAVED = HERE / "visible.json"
parser = argparse.ArgumentParser()
parser.add_argument("--env-file", type=Path)
args = parser.parse_args()
sys.stdout.reconfigure(encoding="utf-8")
rows = [r for r in map(json.loads, (HERE / "calls.jsonl").read_text(encoding="utf-8").splitlines()) if r["stage"] == "answer"]
if args.env_file:
    client = make_client(args.env_file)
    count = lambda model, text: client.messages.count_tokens(model=model, messages=[{"role": "user", "content": text}]).input_tokens
    empty = {m: count(m, "가") - 1 for m in {r["model"] for r in rows}}          # 글이 없어도 붙는 토큰
    with ThreadPoolExecutor(2) as pool:
        found = list(pool.map(lambda r: count(r["model"], r["calls"][0]["text"]) - empty[r["model"]], rows))
    SAVED.write_text(json.dumps({f"{r['id']}/{r['model']}": n for r, n in zip(rows, found)}, ensure_ascii=False, indent=0) + "\n", encoding="utf-8", newline="\n")
visible = json.loads(SAVED.read_text(encoding="utf-8"))
print("| 모델 | 출력 중앙값 | 보이는 답 중앙값 | 보이지 않는 것 합계 / 출력 합계 | 보이지 않는 것이 200토큰을 넘은 답 | 그 답의 시간 중앙값 | 나머지의 시간 중앙값 |\n|---|---:|---:|---:|---:|---:|---:|")
for m in dict.fromkeys(sorted((r["model"] for r in rows), reverse=True)):
    some = [(r["calls"][0]["output_tokens"], visible[f"{r['id']}/{m}"], r["calls"][0]["seconds"]) for r in rows if r["model"] == m]
    mid = lambda xs: f"{statistics.median(xs):.1f}" if xs else "-"
    print(f"| {m} | {statistics.median(o for o, *_ in some):.0f} | {statistics.median(v for _, v, _ in some):.0f} | {sum(max(o - v, 0) for o, v, _ in some):,} / {sum(o for o, *_ in some):,}"
          f" | {sum(o - v > 200 for o, v, _ in some)}/{len(some)} | {mid([s for o, v, s in some if o - v > 200])} | {mid([s for o, v, s in some if o - v <= 200])} |")
