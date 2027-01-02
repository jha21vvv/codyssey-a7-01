"""같은 문장 20개의 벡터가 이 PC에서도 같은지 본다.

    python experiments/embedding/compare_pc.py              # 기준 벡터와 견준다
    python experiments/embedding/compare_pc.py --save       # 이 PC의 벡터를 기준으로 남긴다. 한 PC에서만 한다

모델이 없는 PC에서는 처음에 Hugging Face에서 약 0.5GB를 내려받는다.
"""
import argparse
import json
import platform
import sys
from importlib.metadata import version
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "src"))
from notice_rag.embedding import DIM, MODEL, REVISION, Embedder, vector_hash  # noqa: E402

LIMIT = 0.999


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--save", action="store_true")
    args = parser.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    sentences = [json.loads(line) for line in (HERE / "sentences.jsonl").read_text(encoding="utf-8").splitlines()]
    embedder = Embedder()
    vectors, tokens = np.zeros((len(sentences), DIM), dtype="<f4"), [0] * len(sentences)
    for kind in ("query", "passage"):
        rows = [i for i, s in enumerate(sentences) if s["kind"] == kind]
        texts = [sentences[i]["text"] for i in rows]
        vectors[rows] = embedder.encode(texts, kind)
        for i, n in zip(rows, embedder.token_counts(texts, kind)):
            tokens[i] = n
    print("PC:", platform.system(), platform.machine(), "Python", platform.python_version(),
          *(f"{p} {version(p)}" for p in ("torch", "transformers", "sentence-transformers", "tokenizers", "numpy")))
    print("모델:", MODEL, REVISION[:12], "| 벡터 해시", vector_hash(vectors)[:12])
    if args.save:
        np.save(HERE / "reference.npy", vectors)
        with open(HERE / "sentences.jsonl", "w", encoding="utf-8", newline="\n") as f:
            f.writelines(json.dumps({"kind": s["kind"], "tokens": n, "text": s["text"]}, ensure_ascii=False) + "\n" for s, n in zip(sentences, tokens))
        print("기준으로 남김")
        return 0
    reference = np.load(HERE / "reference.npy").astype(np.float64)
    cosine = (vectors * reference).sum(axis=1) / np.linalg.norm(vectors.astype(np.float64), axis=1) / np.linalg.norm(reference, axis=1)
    for i, s in enumerate(sentences):
        note = "" if tokens[i] == s["tokens"] else f"  토큰 수가 다름: 기준 {s['tokens']}"
        print(f"{i + 1:2} {s['kind']:7} 토큰 {tokens[i]:3}  코사인 {cosine[i]:.7f}{note}")
    passed = int((cosine >= LIMIT).sum())
    print(f"코사인 {LIMIT} 이상 {passed}/{len(sentences)}, 최소 {cosine.min():.7f}, 원소의 최대 차 {np.abs(vectors - reference).max():.1e}")
    return passed < len(sentences)


if __name__ == "__main__":
    sys.exit(main())
