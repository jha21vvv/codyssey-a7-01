"""pgvector가 메모리 검색과 같은 결과를 내는지, 한 번 찾는 데 얼마나 걸리는지 본다. DB에 청크를 넣은 뒤에 돌린다.

    python -m notice_rag.pg_store S0 S3 S5b
    python experiments/embedding/compare_store.py S0 S3 S5b

질문으로 저장소의 문항 70개와, 고르게 뽑은 청크의 벡터 300개를 쓴다. 정답은 보지 않는다. 검색 점수가 아니라 두 저장소가 같은지와 빠르기만 잰다.
빠르기에는 질문을 벡터로 바꾸는 시간을 넣지 않는다. 질문의 벡터는 questions.npy에 있고, 없으면 모델로 만들어 적는다.
"""
import argparse
import json
import statistics
import sys
import time
from pathlib import Path

import numpy as np

ROOT, QUESTIONS = Path(__file__).resolve().parents[2], Path(__file__).with_name("questions.npy")
sys.path.insert(0, str(ROOT / "src"))
from notice_rag.memory_index import MemoryIndex  # noqa: E402
from notice_rag.pg_store import COLUMNS, PgIndex, connect, to_chunk  # noqa: E402

TOP = 30          # 검색에서 벡터로 고를 개수
TIE = 1e-6        # 점수 간격이 이보다 작으면 동점으로 본다. pgvector의 점수는 여기서 셈한 것과 1e-7쯤 다르다
SAMPLE = 300


def check_rows(conn, memory, strategy):
    """DB의 줄이 파일과 같은지. 벡터는 비트까지 견준다. → (DB의 청크 수, 어긋난 청크)"""
    rows = conn.execute(f"SELECT {', '.join(COLUMNS)}, embedding::text FROM chunks WHERE strategy = %s", (strategy,)).fetchall()
    stored = {row[0]: (to_chunk(row[:-1]), np.array(row[-1][1:-1].split(","), dtype="<f4")) for row in rows}
    wrong = [c["chunk_id"] for c, v in zip(memory.chunks, memory.vectors)
             if c["chunk_id"] not in stored or stored[c["chunk_id"]][0] != c or (stored[c["chunk_id"]][1] != v.astype("<f4")).any()]
    return len(stored), wrong + sorted(set(stored) - {c["chunk_id"] for c in memory.chunks})


def compare(memory, database, queries, k, doc_ids_of):
    """→ (순위가 다른 질문 수, 가장 큰 점수 차, 순위가 갈린 자리의 점수 간격, 메모리와 DB의 걸린 시간들)"""
    different, gap, close, seconds, place = 0, 0.0, [], ([], []), {c["chunk_id"]: i for i, c in enumerate(memory.chunks)}
    for i, q in enumerate(queries):
        found = []
        for index, spent in ((memory, seconds[0]), (database, seconds[1])):
            start = time.perf_counter()
            found.append(index.search(q, k, doc_ids_of(i)))
            spent.append(time.perf_counter() - start)
        a, b = found
        x, y = [c["chunk_id"] for _, c in a], [c["chunk_id"] for _, c in b]
        gap = max([gap] + [abs(s - t) for (s, _), (t, _) in zip(a, b)])
        if x != y:
            different += 1
            exact = lambda chunk_id: float(memory.vectors[place[chunk_id]] @ np.asarray(q, dtype=np.float64))
            close += [abs(exact(m) - exact(n)) for m, n in zip(x, y) if m != n] if len(x) == len(y) else [float("inf")]
    return different, gap, close, seconds


def question_vectors():
    if not QUESTIONS.exists():
        from notice_rag.embedding import Embedder          # 만들 때만 모델이 필요하다
        items = [json.loads(line) for name in ("dev", "table") for line in (ROOT / f"eval/{name}_questions.jsonl").read_text(encoding="utf-8").splitlines()]
        np.save(QUESTIONS, Embedder().encode([i["question"] for i in items], "query"))
    return np.load(QUESTIONS)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("strategies", nargs="*", default=["S0"])
    args = parser.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    questions, failed = question_vectors(), False
    with connect() as conn:
        print(conn.execute("SELECT version()").fetchone()[0].split(" on ")[0], "| pgvector", conn.execute("SELECT extversion FROM pg_extension WHERE extname = 'vector'").fetchone()[0])
        for strategy in args.strategies:
            memory, database = MemoryIndex.load(strategy), PgIndex(conn, strategy)
            docs = sorted(set(memory.doc_ids))
            count, wrong = check_rows(conn, memory, strategy)
            print(f"\n{strategy}: 공고 {len(docs)}개, DB의 청크 {count:,}, 파일과 다른 것 {len(wrong)}", *wrong[:5])
            many = np.concatenate([questions, memory.vectors[np.linspace(0, len(memory.chunks) - 1, SAMPLE).astype(int)]])
            for name, queries, k, doc_ids_of in (
                    ("문항 10개, 모든 순위", questions[:10], len(memory.chunks), lambda i: None),
                    (f"문항 {len(questions)}개와 청크 {SAMPLE}개, 상위 {TOP}개", many, TOP, lambda i: None),
                    (f"같은 것, 공고 하나로 좁혀 상위 {TOP}개", many, TOP, lambda i: [docs[i % len(docs)]]),
                    (f"같은 것, 공고 셋으로 좁혀 상위 {TOP}개", many, TOP, lambda i: [docs[(i + n) % len(docs)] for n in (0, 7, 19)])):
                different, gap, close, seconds = compare(memory, database, queries, k, doc_ids_of)
                failed |= bool(close and max(close) > TIE)
                print(f"- {name}: 순위가 다른 질문 {different}/{len(queries)}, 점수의 최대 차 {gap:.1e}", f"| 갈린 자리의 점수 간격 최대 {max(close):.1e}" if close else "")
                if k == TOP:
                    speed = ", ".join(f"{who} 중앙값 {statistics.median(s[:len(questions)]) * 1000:.1f}ms 최대 {max(s[:len(questions)]) * 1000:.1f}ms" for who, s in zip(("메모리", "pgvector"), seconds))
                    print(f"  문항 {len(questions)}개의 걸린 시간: {speed}")
            failed |= bool(wrong)
    print("\n같지 않음" if failed else f"\n같음 (점수 간격 {TIE} 이하에서 갈린 것은 동점으로 봄)")
    return failed


if __name__ == "__main__":
    sys.exit(main())
