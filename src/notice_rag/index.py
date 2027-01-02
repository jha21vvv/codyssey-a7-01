"""공고 50개의 색인을 다시 만들고, 만든 것이 저장소의 기록과 같은지 본다.

    python -m notice_rag.index build                       # 청크와 벡터. 기본은 서비스가 쓰는 S3 한 벌. 이미 맞는 벡터는 다시 만들지 않는다
    python -m notice_rag.index build --strategy S0 S3 S5b         # 견준 것까지 세 벌
    python -m notice_rag.index build --strategy S0 --files-only   # 창 세 개에서 나눠 만들 때. 끝나면 build를 한 번 더 돌려 기록을 적는다
    python -m notice_rag.index check                       # 가진 파일과 기록 견주기. 모델 없이 돈다

청크와 벡터는 커서 저장소에 두지 않고 data/processed/index.csv에 해시만 둔다. 청크의 해시는 어느 PC에서나 같아야 한다.
벡터는 PC나 라이브러리 판에 따라 마지막 자리가 달라질 수 있어, 다르면 오류가 아니라 알리기만 한다.
"""

import argparse
import csv
import json
import platform
import sys
from collections import Counter
from importlib.metadata import version
from pathlib import Path

from notice_rag.embedding import (
    CHUNKS,
    Embedder,
    load_chunks,
    load_vectors,
    save_vectors,
    vector_folder,
)
from preprocessing.chunking import (
    BLOCKS,
    DEFAULT_STRATEGY,
    ROOT,
    counter_for,
    cut,
    load_blocks,
    load_titles,
    save_chunks,
    text_hash,
)

STRATEGIES = ("S0", "S3", "S5b")  # 청킹 비교에서 공고 50개로 견준 셋. 기록은 셋 다 둔다
MANIFEST = ROOT / "data" / "processed" / "index.csv"
COLUMNS = (
    "strategy",
    "doc_id",
    "chunks",
    "text",
    "table",
    "mixed",
    "skipped",
    "max_tokens",
    "blocks_sha256",
    "chunks_sha256",
    "vectors_sha256",
)


def lines_hash(rows):
    """줄의 내용으로 셈한다. 파일의 바이트로 셈하면 Git이 줄바꿈을 바꾼 PC에서 달라진다."""
    return text_hash("\n".join(json.dumps(r, ensure_ascii=False) for r in rows))


def describe(strategy, doc_id, blocks, chunks, info):
    """기록 한 줄. blocks는 색인에서 뺄 것까지 뺀 블록이다."""
    with open(BLOCKS / f"{doc_id}.jsonl", encoding="utf-8") as f:
        raw = [json.loads(line) for line in f]
    left_out = sorted({b["block_id"] for b in raw} - {b["block_id"] for b in blocks})
    kinds = Counter(c["kind"] for c in chunks)
    return {
        "strategy": strategy,
        "doc_id": doc_id,
        "chunks": len(chunks),
        "text": kinds["text"],
        "table": kinds["table"],
        "mixed": kinds["mixed"],
        "skipped": " ".join(left_out),
        "max_tokens": info["max_tokens"],
        "blocks_sha256": lines_hash(raw),
        "chunks_sha256": lines_hash(chunks),
        "vectors_sha256": info["vectors_sha256"],
    }


def read_manifest(path=MANIFEST):
    if not Path(path).exists():
        return {}
    with open(path, encoding="utf-8", newline="") as f:
        return {(r["strategy"], r["doc_id"]): r for r in csv.DictReader(f)}


def write_manifest(rows, path=MANIFEST):
    with open(path, "w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, COLUMNS, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows[key] for key in sorted(rows))


def build(strategy, doc_ids, rows, files_only=False):
    count_tokens, titles, embedder, folder = (
        counter_for(strategy),
        load_titles(),
        None,
        vector_folder(strategy),
    )
    made_with = {
        "system": f"{platform.system()} {platform.machine()}",
        **{p: version(p) for p in ("torch", "transformers", "sentence-transformers", "numpy")},
    }
    for doc_id in doc_ids:
        blocks = load_blocks(doc_id)
        chunks = cut(blocks, strategy, titles[doc_id], count_tokens)
        save_chunks(CHUNKS / strategy, doc_id, chunks)
        try:
            _, info = load_vectors(folder, doc_id, chunks)
            done = "벡터는 있던 것"
        except (FileNotFoundError, ValueError):
            embedder = embedder or Embedder()
            texts = [c["text_for_index"] for c in chunks]
            info = save_vectors(
                folder,
                doc_id,
                chunks,
                embedder.encode(texts, "passage"),
                max_tokens=max(embedder.token_counts(texts, "passage")),
                made_with=made_with,
            )
            done = "벡터를 만듦"
        rows[strategy, doc_id] = {
            k: str(v) for k, v in describe(strategy, doc_id, blocks, chunks, info).items()
        }
        if not files_only:
            write_manifest(rows)  # 중간에 멈춰도 끝낸 공고까지는 남는다
        print(
            strategy,
            doc_id,
            f"청크 {len(chunks)}, 최대 {info['max_tokens']}토큰, {done}",
            flush=True,
        )


def check(rows):
    """→ (맞지 않는 것, 벡터의 해시만 다른 것)"""
    wrong, close = [], []
    for (strategy, doc_id), row in sorted(rows.items()):
        try:
            chunks = load_chunks(strategy, doc_id)
            _, info = load_vectors(vector_folder(strategy), doc_id, chunks)
        except (FileNotFoundError, ValueError) as error:
            wrong.append(
                f"{strategy} {doc_id}: {'파일이 없음' if isinstance(error, FileNotFoundError) else error}"
            )
            continue
        now = describe(strategy, doc_id, load_blocks(doc_id), chunks, info)
        changed = [k for k in COLUMNS if str(now[k]) != row[k] and k != "vectors_sha256"]
        if changed:
            wrong.append(f"{strategy} {doc_id}: 기록과 다름 {changed}")
        elif now["vectors_sha256"] != row["vectors_sha256"]:
            close.append(f"{strategy} {doc_id}")
    return wrong, close


def main():
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("job", choices=("build", "check"))
    parser.add_argument("--strategy", nargs="+", choices=STRATEGIES, default=[DEFAULT_STRATEGY])
    parser.add_argument("--doc", nargs="+", metavar="공고번호", help="기본은 블록이 있는 모든 공고")
    parser.add_argument(
        "--files-only",
        action="store_true",
        help="기록을 적거나 견주지 않는다. 여럿이 함께 적으면 부딪힌다",
    )
    args = parser.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    doc_ids, rows = args.doc or sorted(p.stem for p in BLOCKS.glob("*.jsonl")), read_manifest()
    if args.job == "build":
        for strategy in args.strategy:
            build(strategy, doc_ids, rows, args.files_only)
    if args.files_only:
        return 0
    rows = {key: r for key, r in rows.items() if key[0] in args.strategy and key[1] in doc_ids}
    wrong, close = check(rows)
    for strategy in args.strategy:
        some = [r for (s, _), r in rows.items() if s == strategy]
        print(
            f"{strategy}: 공고 {len(some)}개, 청크 {sum(int(r['chunks']) for r in some):,}개, 뺀 블록 {' '.join(filter(None, (r['skipped'] for r in some))) or '없음'}"
        )
    for line in wrong:
        print("- 맞지 않음:", line)
    if close:
        print(
            f"- 벡터의 해시만 다름(다른 PC나 라이브러리 판이면 그럴 수 있다) {len(close)}개: {', '.join(close)}"
        )
    print(
        f"기록과 다른 것이 있음. 만들려면: python -m notice_rag.index build --strategy {' '.join(args.strategy)}"
        if wrong or not rows
        else "기록과 같음"
    )
    return bool(wrong) or not rows


if __name__ == "__main__":
    sys.exit(main())
