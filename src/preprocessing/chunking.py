"""blocks.jsonl → 청크.

    python -m preprocessing.chunking 08 13 25 27 45          # 기본은 S3. 다른 방법은 --strategy S0

S0은 다른 방법이 나아졌는지 견줄 바닥이다. 남긴 블록의 글을 문서 순서로 잇고 글자 수로만 자른다. 표, 문장, 절의 중간에서 끊겨도 그대로 둔다.
S1부터는 앞의 방법에서 한 가지만 바꾼다. 무엇을 왜 바꾸는지는 experiments/chunking/comparison.md에 있다.
"""

import argparse
import csv
import hashlib
import json
import re
from bisect import bisect_left, bisect_right
from collections import Counter, namedtuple
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BLOCKS, SKIPS = ROOT / "data" / "processed" / "blocks", ROOT / "data" / "index_skips.csv"
STRATEGY, SIZE, OVERLAP = "S0", 500, 100
DEFAULT_STRATEGY = "S3"  # 따로 말하지 않으면 모든 코드가 이 청크로 찾고 답한다. 고른 까닭은 D-006
TOKEN_CAP = 450  # 모델에 넣는 글의 한도. 모델은 512까지 읽지만 여유를 둔다
LEAD = 100  # 행의 중간에서 시작하는 청크에 되풀이할 앞 칸의 글자 수
MARKUP = " \n|-"  # 표의 선과 빈칸. 이것만 걸친 줄은 청크에 든 것으로 세지 않는다
CELL = re.compile(r"(?<!\\)\|")
# 문장이 끝난 곳, 글머리표의 앞, 표에서 글이 든 칸의 앞. 날짜의 `2026. 12.`에서는 끊지 않는다
BREAK = re.compile(r"(?<=[가-힣]{2}\.)\s+|\s+(?=[•※*■▪○◦Ÿ-] )|(?<=\|) (?=[^\s|])")
Line = namedtuple(
    "Line", "start end page block role"
)  # role: text, heading, head(표의 이름·머리글·구분선), row


@dataclass(frozen=True)
class Plan:
    """청킹 방법. S0에서 무엇을 바꿨는지 적는다."""

    size: int = SIZE
    overlap: int = OVERLAP
    unit: str = "chars"  # 크기를 세는 단위. tokens면 모델에 넣는 글 전체의 토큰
    sections: bool = False  # 목차의 절마다 따로 자른다
    whole: bool = False  # 문단, 문장, 표의 행 중간에서 끊지 않는다
    title: bool = False  # 색인에 공고명과 절 제목을 붙인다. LLM에는 절 제목과, 잘린 표의 열 이름을 함께 넘긴다
    table: str = (
        ""  # markdown: 나눈 표마다 열 이름을 되풀이. rows: 행마다 청크 하나, 색인에는 `열 이름=값`
    )


STRATEGIES = {
    "S0": Plan(),
    "S1": Plan(sections=True),
    "S2": Plan(whole=True),  # S1이 낫지 않아 S0에 얹었다
    "S3": Plan(title=True),  # S2도 낫지 않아 S0에 얹었다
    "S4a": Plan(title=True, table="markdown"),
    "S4b": Plan(title=True, table="rows"),
    "S5a": Plan(title=True, unit="tokens", size=250, overlap=50),  # S4도 낫지 않아 S3에 얹었다
    "S5b": Plan(title=True, unit="tokens", size=450, overlap=90),
    "S7": Plan(
        sections=True, title=True
    ),  # S1처럼 자르고 S3처럼 붙인다. 점수를 본 뒤에 참고로 더했고, S3보다 낫지 않았다
    "S8a": Plan(
        sections=True, whole=True, title=True
    ),  # 멘토가 권한 목차 → 문단에 제목까지. 견준 결과는 experiments/chunking/mentor_way.md
    "S8b": Plan(
        sections=True, whole=True, title=True, unit="tokens", size=450, overlap=90
    ),  # 절이 모델의 한도 안이면 통째로 둔다
}


def text_hash(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def load_blocks(doc_id, root=BLOCKS, skips=SKIPS):
    """한 공고의 블록에서 색인하지 않기로 한 것(data/index_skips.csv)을 뺀다. 블록 파일은 고치지 않는다.

    추출을 다시 해 블록의 번호나 글이 바뀌었으면 엉뚱한 것을 빼거나 못 빼게 되므로 오류를 낸다."""
    with open(Path(root) / f"{doc_id}.jsonl", encoding="utf-8") as f:
        blocks = [json.loads(line) for line in f]
    with open(skips, encoding="utf-8-sig", newline="") as f:
        skipped = {
            r["block_id"]: r["text_sha256"] for r in csv.DictReader(f) if r["doc_id"] == doc_id
        }
    found = {b["block_id"]: text_hash(b["text"]) for b in blocks if b["block_id"] in skipped}
    if found != skipped:
        raise ValueError(
            f"{doc_id}: 색인에서 빼기로 한 블록이 없거나 글이 바뀜 {sorted(skipped)}. {Path(skips).name}를 다시 정하세요"
        )
    return [b for b in blocks if b["block_id"] not in skipped]


def block_lines(block):
    """블록의 글을 (글, 쪽)으로 나눈다. 글을 모두 이으면 block["text"]와 같다. 이어진 표는 줄마다 쪽이 다르다."""
    if block["kind"] == "text":
        return [(block["text"], block["page_start"])]
    lines = block["text"].split("\n")
    table = block["table"]
    body = table["row_pages"][table["n_head"] :]
    n_head = head_lines(block)
    if len(lines) != n_head + len(body):
        raise ValueError(f"{block['block_id']}: 표의 줄 수와 행 수가 맞지 않음")
    pages = table["row_pages"][:1] * n_head + body
    return [(line + "\n", page) for line, page in zip(lines[:-1], pages, strict=False)] + [
        (lines[-1], pages[-1])
    ]


def head_lines(block):
    return 2 + (
        not block["text"].startswith("|")
    )  # [바깥 이름](있을 때만), 한 줄로 모은 머리글, 구분선


def passage(chunk):
    """LLM에 넘길 글: 절 제목과 되풀이한 열 이름(있을 때만) + 원문. 인용과 채점에는 text_raw만 쓴다 (D-014)."""
    return "\n".join(filter(None, (chunk.get("context"), chunk["text_raw"])))


def read_lines(blocks):
    """남긴 블록 → (이은 글, 줄)"""
    text, lines = "", []
    for block in blocks:
        if block["keep"]:
            text += "\n" if text else ""
            for n, (line, page) in enumerate(block_lines(block)):
                role = (
                    ("heading" if block.get("heading") else "text")
                    if block["kind"] == "text"
                    else "head"
                    if n < head_lines(block)
                    else "row"
                )
                lines.append(Line(len(text), len(text) + len(line), page, block, role))
                text += line
    return text, lines


def make_chunk(text, lines, start, end, number, strategy):
    """이은 글의 [start, end)를 청크로. 쪽과 블록 번호는 그 안에 글이 있는 줄에서만 모은다."""
    pages, ids, kinds, sections = set(), {}, set(), Counter()
    for a, b, page, block, _ in lines:
        a, b = max(a, start), min(b, end)
        if a < b and text[a:b].strip(MARKUP):
            pages.add(page)
            ids[block["block_id"]] = True
            kinds.add(block["kind"])
            sections[tuple(block["section_path"])] += b - a
    doc_id = lines[0].block["doc_id"]
    return {
        "chunk_id": f"{doc_id}-{strategy}-{number:04d}",
        "doc_id": doc_id,
        "pages": sorted(pages),
        "section_path": list(sections.most_common(1)[0][0])
        if sections
        else [],  # 여러 절에 걸치면 글자가 가장 많은 절
        "kind": kinds.pop() if len(kinds) == 1 else "mixed",
        "text_raw": text[start:end],
        "text_for_index": text[start:end],
        "block_ids": list(ids),
    }


def windows(start, end, size, overlap):
    """[start, end)를 글자 수로만 자른다. 마지막 것만 size보다 짧을 수 있다."""
    return [
        (a, min(a + size, end))
        for a in range(start, max(end - overlap, min(end, start + 1)), size - overlap)
    ]


def fixed_chunks(blocks, size=SIZE, overlap=OVERLAP):
    """한 공고의 블록 → 글자 수로만 자른 청크(S0)."""
    text, lines = read_lines(blocks)
    return [
        make_chunk(text, lines, a, b, n, STRATEGY)
        for n, (a, b) in enumerate(windows(0, len(text), size, overlap), 1)
    ]


class Chunker:
    """한 공고의 블록을 Plan대로 자른다. 청크는 언제나 이은 글의 이어진 한 토막이라, 원문이 빠지거나 섞이지 않는다."""

    def __init__(self, blocks, strategy, plan, title="", count_tokens=None):
        self.strategy, self.plan, self.notice, self.count_tokens = (
            strategy,
            plan,
            title,
            count_tokens,
        )
        self.text, self.lines = read_lines(blocks)
        self.starts, self.ends = [x.start for x in self.lines], [x.end for x in self.lines]

    def segments(self):
        """따로 자를 묶음. 제목뿐인 묶음은 다음 묶음의 앞에 붙인다."""

        def key(line):
            in_table = (
                line.block["block_id"]
                if self.plan.table and line.block["kind"] == "table"
                else None
            )
            return (line.block["chunk_group"] if self.plan.sections else None), in_table

        found, last = [], None
        for line in self.lines:
            if not found or (key(line) != last and any(x.role != "heading" for x in found[-1])):
                found.append([])
            found[-1].append(line)
            last = key(line)
        return found

    def chunk(self, start, end, number=0):
        """원문의 한 토막 + 앞에 붙이는 글. 표의 열 이름은 그 토막에 없을 때만 붙인다."""
        inside = self.lines[bisect_right(self.ends, start) : bisect_left(self.starts, end)]
        chunk = make_chunk(self.text, inside, start, end, number, self.strategy)
        section = " > ".join(chunk["section_path"]) if self.plan.title else ""
        head, body = "", chunk["text_raw"]
        rows = [x for x in inside if x.role == "row"]
        if (
            inside[0].role in ("head", "row") and start > self.head_of(inside[0].block)[0].start
        ):  # 표의 중간에서 시작한다
            head = self.head(inside[0].block) + (
                self.lead(inside[0], start) if inside[0].role == "row" else ""
            )
        if self.plan.table and rows:
            if self.plan.table == "rows":
                table = self.head_of(rows[0].block)
                names = cells(self.text, table[-2])
                before = [
                    self.text[max(x.start, start) : min(x.end, end)]
                    for x in inside
                    if x.role in ("text", "heading")
                ]
                label = [self.text[x.start : x.end] for x in table[:-2]]
                body = "\n".join(
                    s.strip("\n")
                    for s in before + label + [self.fields(names, x, start, end) for x in rows]
                )
            else:
                body = head + body
        if self.plan.title or self.plan.table:
            chunk["context"] = "\n".join(filter(None, (section, head.rstrip("\n"))))
            chunk["text_for_index"] = "\n".join(
                filter(
                    None,
                    (
                        " > ".join(filter(None, (self.notice, section))) if self.plan.title else "",
                        body,
                    ),
                )
            )
        return chunk, len(body)

    def head_of(self, block):
        return [x for x in self.lines if x.block is block and x.role == "head"]

    def head(self, block):
        table = self.head_of(block)
        return self.text[table[0].start : table[-1].end]

    def lead(self, row, start):
        """행의 중간에서 시작하면, 글자 수로 자른 짧은 행은 통째로 되풀이하고(숫자가 잘려 다른 값으로 읽힌다) 긴 행은 앞의 짧은 칸만 되풀이한다."""
        if (
            start > row.start
            and not (self.plan.whole or self.plan.table)
            and row.end - row.start <= SIZE
        ):
            return self.text[row.start : row.end].rstrip("\n") + "\n"
        before = [c for c in cells(self.text, row) if c[1] <= start]
        lead = "| " + " | ".join(c[2] for c in before) + " |" if before else ""
        return lead + "\n" if lead and len(lead) <= LEAD else ""

    def fields(self, names, row, start, end):
        """행을 `열 이름=값`으로. 잘린 칸은 이 토막에 든 부분만 적는다."""
        found = []
        for (_, _, name), (a, b, value) in zip(names, cells(self.text, row), strict=False):
            if b <= start:
                value = value if self.lead(row, start) else ""
            else:
                value = self.text[max(a, start) : min(b, end)].strip() if a < end else ""
            if value:
                found.append(f"{name}={value}" if name else value)
        return ", ".join(dict.fromkeys(found))

    def fits(self, start, end, single=False):
        """크기 안에 드는지. 더 나눌 수 없는 하나(single)는 원문만 크기 안이면, 열 이름까지 넘어도 450토큰까지 둔다."""
        chunk, length = self.chunk(start, end)
        tokens = self.count_tokens(chunk["text_for_index"])
        if self.plan.unit == "tokens":
            return tokens <= (
                TOKEN_CAP
                if single and self.count_tokens(chunk["text_raw"]) <= self.plan.size
                else self.plan.size
            )
        return tokens <= TOKEN_CAP and (end - start if single else length) <= self.plan.size

    def pieces(self, segment):
        """끊지 않을 조각들: 문단, 표의 행. 크기를 넘는 것은 문장이나 칸에서, 그래도 넘으면 낱말에서 나눈다."""
        found = []
        for line in segment:
            if found and line.role in ("head", "row") and found[-1][2] == "head":
                found[-1] = (found[-1][0], line.end, line.role)  # 머리글은 첫 행과 떼지 않는다
            else:
                found.append((line.start, line.end, line.role))
        first = [x for x in segment if x.role == "row"][:1]
        out = []
        for start, end, role in found:
            parts = [(start, end)]
            if first and start < first[0].start < end and not self.fits(start, end, single=True):
                parts = [(start, first[0].start), (first[0].start, end)]
            for pattern in (BREAK, re.compile(r"\s+")):
                parts = [
                    p
                    for a, b in parts
                    for p in (
                        [(a, b)]
                        if self.fits(a, b, single=True)
                        else split_at(self.text, a, b, pattern)
                    )
                ]
            out += [(a, b, role) for a, b in parts]
        return out

    def packed(self, segment):
        """조각을 크기까지 차례로 담는다. 다음 청크는 앞 청크 끝의 온전한 조각을 overlap까지 되풀이하며 시작한다."""
        pieces, spans, first = self.pieces(segment), [], 0
        row_at = {
            i: next(
                (x.start for x in segment if x.role == "row" and x.start < b and a < x.end), None
            )
            for i, (a, b, _) in enumerate(pieces)
        }

        def alone(i, j):
            return self.plan.table == "rows" and row_at[i] is not None and row_at[i] != row_at[j]

        measure = self.count_tokens if self.plan.unit == "tokens" else len
        while first < len(pieces):
            last = first
            while (
                last + 1 < len(pieces)
                and not alone(last, last + 1)
                and self.fits(pieces[first][0], pieces[last + 1][1])
            ):
                last += 1
            spans.append((pieces[first][0], pieces[last][1]))
            if last + 1 == len(pieces):
                break
            again = last + 1
            while (
                again - 1 > first
                and not alone(again - 1, last + 1)
                and measure(self.text[pieces[again - 1][0] : pieces[last][1]]) <= self.plan.overlap
                and self.fits(pieces[again - 1][0], pieces[last + 1][1])
            ):
                again -= 1
            first = again
        return spans

    def token_windows(self, start, end):
        """[start, end)를 토큰 수로만 자른다. 글자 수로 자르는 windows처럼 아무 데서나 끊는다."""
        spans = []
        while True:
            last = start + bisect_right(
                range(start + 1, end + 1), 0, key=lambda b: 0 if self.fits(start, b) else 1
            )
            spans.append((start, last))
            if last == end:
                return spans
            start = bisect_left(
                range(last),
                1,
                lo=start + 1,
                key=lambda a: 1 if self.count_tokens(self.text[a:last]) <= self.plan.overlap else 0,
            )

    def chunks(self):
        found = []
        for segment in self.segments():
            whole = self.plan.whole or (
                self.plan.table and any(x.role == "row" for x in segment)
            )  # 표를 다르게 다루면 행은 끊지 않는다
            start, end = segment[0].start, segment[-1].end
            for a, b in (
                self.packed(segment)
                if whole
                else self.token_windows(start, end)
                if self.plan.unit == "tokens"
                else windows(start, end, self.plan.size, self.plan.overlap)
            ):
                if whole:
                    raw = self.text[a:b]
                    a, b = a + len(raw) - len(raw.lstrip()), b - len(raw) + len(raw.rstrip())
                found.append(self.chunk(a, b, len(found) + 1)[0])
        return found


def cells(text, line):
    """표의 한 줄 → 칸마다 (시작, 끝, 글)"""
    bars = [line.start + m.start() for m in CELL.finditer(text[line.start : line.end])]
    return [(a + 1, b, text[a + 1 : b].strip()) for a, b in zip(bars, bars[1:], strict=False)]


def split_at(text, start, end, pattern):
    """표의 선만 남는 자리에서는 나누지 않는다."""
    cuts = [start + m.end() for m in pattern.finditer(text[start:end])]
    cuts = [
        start,
        *(c for c in cuts if text[start:c].strip(MARKUP) and text[c:end].strip(MARKUP)),
        end,
    ]
    return list(zip(cuts, cuts[1:], strict=False))


def token_counter():
    """모델의 토크나이저로 센다. 색인할 때와 같이 passage: 를 붙이고 빈칸을 모은다."""
    from huggingface_hub import hf_hub_download
    from tokenizers import Tokenizer

    from notice_rag.embedding import MODEL, REVISION, model_input

    tokenizer = Tokenizer.from_file(hf_hub_download(MODEL, "tokenizer.json", revision=REVISION))
    tokenizer.no_truncation()
    tokenizer.no_padding()
    return lambda text: len(tokenizer.encode(model_input(text, "passage")).ids)


def load_titles():
    """공고 번호 → 색인에 붙일 기관과 공고명"""
    with open(ROOT / "data" / "metadata.jsonl", encoding="utf-8") as f:
        return {m["doc_id"]: f"{m['agency']} {m['title']}" for m in map(json.loads, f)}


def counter_for(strategy):
    """글자 수로만 자를 때는 파이썬만 있으면 된다. 토큰을 세어야 하는 방법에만 토크나이저를 읽는다."""
    plan = STRATEGIES[strategy]
    return token_counter() if plan.whole or plan.table or plan.unit == "tokens" else None


def cut(blocks, strategy, title="", count_tokens=None):
    return (
        fixed_chunks(blocks)
        if strategy == STRATEGY
        else Chunker(blocks, strategy, STRATEGIES[strategy], title, count_tokens).chunks()
    )


def save_chunks(folder, doc_id, chunks):
    folder.mkdir(parents=True, exist_ok=True)
    with open(folder / f"{doc_id}.jsonl", "w", encoding="utf-8", newline="\n") as f:
        f.writelines(json.dumps(c, ensure_ascii=False) + "\n" for c in chunks)


def main():
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("doc_ids", nargs="+")
    parser.add_argument("--strategy", choices=STRATEGIES, default=DEFAULT_STRATEGY)
    parser.add_argument("--blocks", default=str(BLOCKS))
    parser.add_argument("--out", help="기본은 data/processed/chunks/{strategy}")
    args = parser.parse_args()
    out = Path(args.out or ROOT / "data" / "processed" / "chunks" / args.strategy)
    count_tokens, titles = counter_for(args.strategy), load_titles()
    for doc_id in args.doc_ids:
        chunks = cut(load_blocks(doc_id, args.blocks), args.strategy, titles[doc_id], count_tokens)
        save_chunks(out, doc_id, chunks)
        print(doc_id, f"청크 {len(chunks)}", dict(Counter(c["kind"] for c in chunks)), flush=True)


if __name__ == "__main__":
    main()
