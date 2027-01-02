"""청크 → 벡터.

    python -m notice_rag.embedding 08 13 25 27 45

공고마다 벡터(.npy)와 그 벡터를 무엇으로 만들었는지 적은 파일(.json)을 남긴다. 벡터의 n번째 줄은 청크 파일의 n번째 줄이다.
읽을 때 해시를 견주므로, 청크를 다시 만들고 벡터를 그대로 두면 오류가 난다.
"""

import argparse
import hashlib
import json
import platform
from importlib.metadata import version
from pathlib import Path

import numpy as np

from preprocessing.chunking import DEFAULT_STRATEGY

ROOT = Path(__file__).resolve().parents[2]
CHUNKS, VECTORS = ROOT / "data" / "processed" / "chunks", ROOT / "data" / "processed" / "vectors"
MODEL, REVISION = "intfloat/multilingual-e5-small", "614241f622f53c4eeff9890bdc4f31cfecc418b3"
DIM, MAX_TOKENS = 384, 512
PREFIX = {
    "passage": "passage: ",
    "query": "query: ",
}  # 문서와 질문에 다르게 붙인다. 모델이 이렇게 배웠다


def model_input(text, kind):
    """모델에 넣을 글. transformers 5는 글 끝의 빈칸을 4와 다르게 토큰으로 나눈다. 빈칸을 하나로 모으고 끝을 떼면 같아진다."""
    return PREFIX[kind] + " ".join(text.split())


class Embedder:
    """모델을 한 번 읽어 두고 쓴다. PC마다 결과가 달라지지 않게 CPU로만 돌린다."""

    def __init__(self):
        from sentence_transformers import (
            SentenceTransformer,  # 검색과 시험에는 필요 없어 여기서 부른다
        )

        self.model = SentenceTransformer(MODEL, revision=REVISION, device="cpu")

    def token_counts(self, texts, kind):
        ids = self.model.tokenizer([model_input(t, kind) for t in texts], truncation=False)[
            "input_ids"
        ]
        return [len(i) for i in ids]

    def encode(self, texts, kind, batch_size=32):
        """글 → 길이가 1인 벡터(float32). 모델은 긴 글의 뒤를 말없이 버리므로, 넘으면 오류를 낸다."""
        too_long = [(i, n) for i, n in enumerate(self.token_counts(texts, kind)) if n > MAX_TOKENS]
        if too_long:
            raise ValueError(f"{MAX_TOKENS}토큰을 넘는 글(번호, 토큰): {too_long[:5]}")
        return self.model.encode(
            [model_input(t, kind) for t in texts],
            batch_size=batch_size,
            normalize_embeddings=True,
            convert_to_numpy=True,
            show_progress_bar=False,
        ).astype("<f4")


def input_hash(chunks):
    """모델에 넣은 글의 해시. 파일의 바이트로 셈하면 Git이 줄바꿈을 바꾼 PC에서 달라진다."""
    lines = (
        json.dumps([c["chunk_id"], model_input(c["text_for_index"], "passage")], ensure_ascii=False)
        for c in chunks
    )
    return hashlib.sha256("\n".join(lines).encode("utf-8")).hexdigest()


def vector_hash(vectors):
    return hashlib.sha256(np.ascontiguousarray(vectors, "<f4").tobytes()).hexdigest()


def load_chunks(strategy, doc_id, root=CHUNKS):
    with open(Path(root) / strategy / f"{doc_id}.jsonl", encoding="utf-8") as f:
        return [json.loads(line) for line in f]


def vector_folder(strategy, root=VECTORS):
    return Path(root) / strategy / MODEL.split("/")[-1]


def save_vectors(folder, doc_id, chunks, vectors, **info):
    folder.mkdir(parents=True, exist_ok=True)
    np.save(folder / f"{doc_id}.npy", vectors)
    info = {
        "doc_id": doc_id,
        "model": MODEL,
        "revision": REVISION,
        "dim": DIM,
        "chunks": len(chunks),
        "input_sha256": input_hash(chunks),
        "vectors_sha256": vector_hash(vectors),
        **info,
    }
    with open(folder / f"{doc_id}.json", "w", encoding="utf-8", newline="\n") as f:
        json.dump(info, f, ensure_ascii=False, indent=1)
        f.write("\n")
    return info


def load_vectors(folder, doc_id, chunks):
    """→ (벡터, 만든 정보). 지금의 청크와 모델 판으로 만든 것이 아니면 오류를 낸다."""
    info = json.loads((folder / f"{doc_id}.json").read_text(encoding="utf-8"))
    vectors = np.load(folder / f"{doc_id}.npy")
    now = {
        "model": MODEL,
        "revision": REVISION,
        "dim": DIM,
        "chunks": len(chunks),
        "input_sha256": input_hash(chunks),
        "vectors_sha256": vector_hash(vectors),
    }
    changed = [k for k, v in now.items() if info[k] != v]
    if changed or vectors.shape != (len(chunks), DIM):
        raise ValueError(
            f"{doc_id}: 벡터가 지금의 청크나 모델과 맞지 않음 {changed or vectors.shape}. 다시 만드세요: python -m notice_rag.index build --strategy {Path(folder).parent.name}"
        )
    return vectors, info


def main():
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("doc_ids", nargs="+")
    parser.add_argument("--strategy", default=DEFAULT_STRATEGY)
    parser.add_argument("--out", default=str(VECTORS))
    args = parser.parse_args()
    embedder, folder = Embedder(), vector_folder(args.strategy, args.out)
    made_with = {
        "system": f"{platform.system()} {platform.machine()}",
        **{p: version(p) for p in ("torch", "transformers", "sentence-transformers", "numpy")},
    }
    for doc_id in args.doc_ids:
        chunks = load_chunks(args.strategy, doc_id)
        texts = [c["text_for_index"] for c in chunks]
        info = save_vectors(
            folder,
            doc_id,
            chunks,
            embedder.encode(texts, "passage"),
            max_tokens=max(embedder.token_counts(texts, "passage")),
            made_with=made_with,
        )
        print(
            doc_id,
            f"청크 {info['chunks']}, 최대 {info['max_tokens']}토큰, 벡터 {info['vectors_sha256'][:12]}",
            flush=True,
        )


if __name__ == "__main__":
    main()
