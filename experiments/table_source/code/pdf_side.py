"""가: LH의 표를 PDF에서 읽는다. 코드는 50개 추출에서 `src/notice_rag`로 옮겼고, 여기서는 그것을 부르기만 한다.

    python experiments/table_source/code/pdf_side.py <PDF가 든 폴더> <블록을 둘 폴더> 09 10 …
"""
import json
import sys
from pathlib import Path

from preprocessing.extract import extract_notice


def build(doc_id, path, workers=4):
    return extract_notice(doc_id, path, "LH", workers)


def main():
    source, out = Path(sys.argv[1]), Path(sys.argv[2])
    out.mkdir(parents=True, exist_ok=True)
    for doc_id in sys.argv[3:]:
        blocks = build(doc_id, next(source.rglob(f"{doc_id}_*.pdf")))
        with open(out / f"{doc_id}.jsonl", "w", encoding="utf-8", newline="\n") as f:
            f.writelines(json.dumps(b, ensure_ascii=False) + "\n" for b in blocks)
        print(doc_id, len(blocks), sum(b["kind"] == "table" for b in blocks), flush=True)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
