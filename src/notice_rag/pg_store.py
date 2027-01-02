"""청크와 벡터를 PostgreSQL + pgvector에 넣고 찾기.

    docker compose up -d --wait
    python -m notice_rag.pg_store                    # 기본은 S3. 여러 벌은 뒤에 적는다: S0 S3 S5b

원본은 청크와 벡터 파일이다. 다시 돌리면 그 청킹 방법의 줄을 모두 지우고 새로 넣는다.
접속은 PostgreSQL의 환경 변수(PGHOST, PGPORT, PGUSER, PGDATABASE, PGPASSWORD)를 따른다. 비밀번호는 저장소에 적지 않는다.
"""

import argparse
import os

import numpy as np

from notice_rag.embedding import CHUNKS, DIM, VECTORS, load_chunks, load_vectors, vector_folder
from preprocessing.chunking import DEFAULT_STRATEGY

# context는 S3부터의 청크에만 있다. 없는 청크는 NULL로 넣고, 돌려줄 때 파일의 청크처럼 열쇠를 뺀다
COLUMNS = (
    "chunk_id",
    "doc_id",
    "pages",
    "section_path",
    "kind",
    "text_raw",
    "text_for_index",
    "block_ids",
    "context",
)
# 근사 색인은 만들지 않는다. 모두 견줘야 메모리 검색과 결과가 같고 PC마다 달라지지 않는다 (D-008)
SCHEMA = f"""
CREATE EXTENSION IF NOT EXISTS vector;
CREATE TABLE IF NOT EXISTS chunks (
    strategy text NOT NULL, chunk_id text PRIMARY KEY, doc_id text NOT NULL, pages int[] NOT NULL, section_path text[] NOT NULL,
    kind text NOT NULL, text_raw text NOT NULL, text_for_index text NOT NULL, block_ids text[] NOT NULL, context text, embedding vector({DIM}) NOT NULL);
ALTER TABLE chunks ADD COLUMN IF NOT EXISTS context text;
CREATE INDEX IF NOT EXISTS chunks_doc ON chunks (strategy, doc_id);
CREATE TABLE IF NOT EXISTS vector_files (
    strategy text, doc_id text, model text NOT NULL, revision text NOT NULL, input_sha256 text NOT NULL, vectors_sha256 text NOT NULL,
    PRIMARY KEY (strategy, doc_id));
"""


def connect():
    import psycopg  # DB를 쓸 때만 필요하다

    env = os.environ.get
    return psycopg.connect(
        host=env("PGHOST", "127.0.0.1"),
        port=env("PGPORT", "5432"),
        user=env("PGUSER", "notice"),
        dbname=env("PGDATABASE", "notice"),
    )


def to_text(vector):
    """float32 하나하나를 되돌릴 수 있는 가장 짧은 글로 적는다."""
    return "[" + ",".join(map(str, np.asarray(vector, dtype="<f4"))) + "]"


def to_chunk(row):
    """COLUMNS 순서의 줄 → 파일에 있는 것과 같은 청크"""
    return {k: v for k, v in zip(COLUMNS, row, strict=False) if k != "context" or v is not None}


def load(conn, strategy=DEFAULT_STRATEGY, chunk_root=CHUNKS, vector_root=VECTORS):
    """파일 → DB. 한 거래로 묶어, 중간에 멈추면 앞의 내용이 그대로 남는다. → 넣은 청크 수"""
    folder, rows, files = vector_folder(strategy, vector_root), [], []
    for path in sorted(folder.glob("*.npy")):
        chunks = load_chunks(strategy, path.stem, chunk_root)
        vectors, info = load_vectors(folder, path.stem, chunks)
        rows += [
            (strategy, *(c.get(k) if k == "context" else c[k] for k in COLUMNS), to_text(v))
            for c, v in zip(chunks, vectors, strict=False)
        ]
        files.append(
            (
                strategy,
                path.stem,
                info["model"],
                info["revision"],
                info["input_sha256"],
                info["vectors_sha256"],
            )
        )
    if not rows:
        raise FileNotFoundError(
            f"{folder}에 벡터가 없음. 먼저 만드세요: python -m notice_rag.index build --strategy {strategy}"
        )
    with conn.transaction(), conn.cursor() as cur:
        cur.execute(SCHEMA)
        cur.execute("DELETE FROM chunks WHERE strategy = %s", (strategy,))
        cur.execute("DELETE FROM vector_files WHERE strategy = %s", (strategy,))
        cur.executemany(
            f"INSERT INTO chunks (strategy, {', '.join(COLUMNS)}, embedding) VALUES ({', '.join(['%s'] * (len(COLUMNS) + 1))}, %s::vector)",
            rows,
        )
        cur.executemany("INSERT INTO vector_files VALUES (%s, %s, %s, %s, %s, %s)", files)
    return len(rows)


class PgIndex:
    """MemoryIndex와 같은 방법으로 부르고 같은 꼴로 돌려받는다."""

    def __init__(self, conn, strategy=DEFAULT_STRATEGY):
        self.conn, self.strategy = conn, strategy

    def search(self, query, k=10, doc_ids=None):
        """→ [(점수, 청크)] <#>는 내적에 -1을 곱한 값이다. 점수가 같으면 청크 번호 순서로 둔다."""
        where, values = "strategy = %s", [self.strategy]
        if doc_ids is not None:
            where, values = where + " AND doc_id = ANY(%s)", values + [list(doc_ids)]
        rows = self.conn.execute(
            f"SELECT -(embedding <#> %s::vector) AS score, {', '.join(COLUMNS)} FROM chunks WHERE {where} "
            'ORDER BY score DESC, chunk_id COLLATE "C" LIMIT %s',
            [to_text(query), *values, k],
        ).fetchall()
        return [(row[0], to_chunk(row[1:])) for row in rows]


def main():
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("strategies", nargs="*", default=[DEFAULT_STRATEGY])
    args = parser.parse_args()
    with connect() as conn:
        for strategy in args.strategies:
            print(f"{strategy}: 청크 {load(conn, strategy):,}개를 넣음", flush=True)


if __name__ == "__main__":
    main()
