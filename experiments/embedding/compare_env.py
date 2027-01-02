"""라이브러리 판이 다른 환경에서 토큰, 벡터, 순위가 같은지 본다. 환경마다 make를 돌린 뒤 compare로 견준다.

    python experiments/embedding/compare_env.py make 새판.npz
    python experiments/embedding/compare_env.py compare 새판.npz 옛판.npz

raw는 글을 그대로, clean은 embedding.py처럼 빈칸을 모아 넣은 것이다. 빈칸으로 끝나는 청크 40개로 둘을 견준다.
"""
import sys
from importlib.metadata import version
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
from notice_rag.embedding import CHUNKS, MODEL, PREFIX, REVISION, Embedder, load_chunks, model_input  # noqa: E402
from notice_rag.memory_index import MemoryIndex  # noqa: E402


def all_chunks():
    return [c for path in sorted((CHUNKS / "S0").glob("*.jsonl")) for c in load_chunks("S0", path.stem)]


def make(out):
    from huggingface_hub import hf_hub_download
    from tokenizers import Tokenizer
    embedder, texts = Embedder(), [c["text_for_index"] for c in all_chunks()]
    official = Tokenizer.from_file(hf_hub_download(MODEL, "tokenizer.json", revision=REVISION))
    official.no_truncation()
    official.no_padding()
    raw, clean = [PREFIX["passage"] + t for t in texts], [model_input(t, "passage") for t in texts]
    print(*(f"{p} {version(p)}" for p in ("torch", "transformers", "sentence-transformers", "tokenizers")))
    for name, inputs in (("raw", raw), ("clean", clean)):
        ids = embedder.model.tokenizer(inputs, truncation=False)["input_ids"]
        print(f"{name}: 공식 토크나이저 파일과 토큰이 다른 청크 {sum(a != b.ids for a, b in zip(ids, official.encode_batch(inputs)))}/{len(texts)}")
    blank = [i for i, t in enumerate(texts) if t[-1].isspace()][:40]
    encode = lambda inputs: embedder.model.encode(inputs, batch_size=32, normalize_embeddings=True, show_progress_bar=False)
    np.savez(out, raw=encode([raw[i] for i in blank]), clean=encode([clean[i] for i in blank]), all=embedder.encode(texts, "passage"))


def compare(a, b):
    a, b, chunks = np.load(a), np.load(b), all_chunks()
    for name in ("raw", "clean", "all"):
        x, y = a[name].astype(np.float64), b[name].astype(np.float64)
        cosine = (x * y).sum(axis=1) / np.linalg.norm(x, axis=1) / np.linalg.norm(y, axis=1)
        print(f"{name:5} {len(x)}개: 코사인 최소 {cosine.min():.7f}, 원소의 최대 차 {np.abs(x - y).max():.1e}")
    first, second = MemoryIndex(chunks, a["all"]), MemoryIndex(chunks, b["all"])
    for k in (10, 30):
        ranks = [[[c["chunk_id"] for _, c in index.search(v, k)] for v in index.vectors] for index in (first, second)]
        print(f"청크를 질문으로 넣은 상위 {k}개: 순위가 다른 질문 {sum(p != q for p, q in zip(*ranks))}/{len(chunks)}")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    {"make": make, "compare": compare}[sys.argv[1]](*sys.argv[2:])
