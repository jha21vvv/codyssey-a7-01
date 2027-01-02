"""청킹 규칙의 작은 시험: python -m unittest discover -s tests"""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from preprocessing.chunking import STRATEGIES, Chunker, Plan, block_lines, fixed_chunks, passage  # noqa: E402
from preprocessing.extract import to_markdown  # noqa: E402


def text_block(number, text, page=1, section=("1. 자격",), keep=True, heading=False):
    return {
        "block_id": f"99-{number}",
        "doc_id": "99",
        "page_start": page,
        "page_end": page,
        "kind": "text",
        "heading": heading,
        "section_path": list(section),
        "chunk_group": "/".join(section),
        "text": text,
        "table": None,
        "keep": keep,
    }


def table_block(number, rows, row_pages, label=""):
    return {
        "block_id": f"99-{number}",
        "doc_id": "99",
        "page_start": row_pages[0],
        "page_end": row_pages[-1],
        "kind": "table",
        "heading": False,
        "section_path": ["2. 금액"],
        "chunk_group": "2. 금액",
        "text": label + to_markdown(rows, 1),
        "table": {"n_head": 1, "rows": rows, "row_pages": row_pages},
        "keep": True,
    }


class FixedChunkTest(unittest.TestCase):
    def test_size_and_overlap(self):
        text = "".join(chr(0xAC00 + i) for i in range(1234))
        chunks = [c["text_raw"] for c in fixed_chunks([text_block(1, text)])]
        self.assertEqual([len(c) for c in chunks], [500, 500, 434])
        for a, b in zip(chunks, chunks[1:], strict=False):
            self.assertEqual(a[-100:], b[:100])
        self.assertEqual(chunks[0] + "".join(c[100:] for c in chunks[1:]), text)

    def test_no_chunk_of_overlap_only(self):
        for n, expected in ((0, 0), (1, 1), (100, 1), (500, 1), (501, 2), (900, 2), (901, 3)):
            blocks = [text_block(1, "가" * n)] if n else [text_block(1, "뺀 글", keep=False)]
            self.assertEqual(len(fixed_chunks(blocks)), expected, n)

    def test_dropped_block_is_left_out(self):
        (chunk,) = fixed_chunks(
            [
                text_block(1, "앞"),
                text_block(2, "머리글", page=2, keep=False),
                text_block(3, "뒤", page=3),
            ]
        )
        self.assertEqual(
            (chunk["text_raw"], chunk["pages"], chunk["block_ids"]),
            ("앞\n뒤", [1, 3], ["99-1", "99-3"]),
        )

    def test_table_rows_keep_their_own_pages(self):
        rows = [["단지", "금액"]] + [[f"단지{i}", "1" * 90] for i in range(20)]
        block = table_block(1, rows, [5] + [5] * 5 + [6] * 5 + [7] * 10)
        chunks = fixed_chunks([block])
        for c in chunks:
            inside = {
                page
                for row, page in zip(rows[1:], block["table"]["row_pages"][1:], strict=False)
                if row[0] + " |" in c["text_raw"]
            }
            self.assertLessEqual(inside, set(c["pages"]))
        self.assertEqual(chunks[0]["pages"], [5])
        self.assertEqual(chunks[-1]["pages"], [7])

    def test_table_lines_rebuild_text(self):
        for label in ("", "[갱신계약 등]\n"):
            block = table_block(1, [["단지", "금액"], ["가", "1"], ["나", "2"]], [5, 5, 6], label)
            lines = block_lines(block)
            self.assertEqual("".join(line for line, _ in lines), block["text"])
            self.assertEqual([page for _, page in lines][-2:], [5, 6])
        block["table"]["row_pages"].append(6)
        with self.assertRaises(ValueError):
            block_lines(block)

    def test_markup_alone_does_not_add_a_page(self):
        first = "가" * 495
        block = table_block(2, [["단지", "금액"], ["나", "2"]], [2, 2])
        chunk = fixed_chunks([text_block(1, first), block])[0]
        self.assertEqual(chunk["text_raw"][495:], "\n| 단지")
        self.assertEqual((chunk["pages"], chunk["kind"]), ([1, 2], "mixed"))
        chunk = fixed_chunks([text_block(1, first + "가가"), block])[
            0
        ]  # 다음 쪽에서는 "| "만 들어온다
        self.assertEqual(
            (chunk["pages"], chunk["kind"], chunk["block_ids"]), ([1], "text", ["99-1"])
        )

    def test_section_with_most_text(self):
        (chunk,) = fixed_chunks(
            [text_block(1, "가" * 30), text_block(2, "나" * 60, section=("2. 일정", "가. 접수"))]
        )
        self.assertEqual(chunk["section_path"], ["2. 일정", "가. 접수"])


def cut(blocks, count_tokens=lambda text: len(text) // 2, **plan):
    return Chunker(blocks, "S9", Plan(**plan), "SH 3차", count_tokens).chunks()


def raws(chunks):
    return [c["text_raw"] for c in chunks]


class SectionChunkTest(unittest.TestCase):
    """S1부터의 방법. 토큰은 두 글자를 하나로 세어, 따로 적지 않으면 글자 수의 한도만 걸리게 한다."""

    def test_sections_are_cut_apart(self):
        blocks = [
            text_block(1, "가" * 600),
            text_block(2, "나" * 30, section=("2. 일정",)),
            text_block(3, "다" * 30, section=("3. 서류",)),
        ]
        chunks = cut(blocks, sections=True)
        self.assertEqual(raws(chunks), ["가" * 500, "가" * 200, "나" * 30, "다" * 30])
        self.assertEqual([c["section_path"] for c in chunks][-2:], [["2. 일정"], ["3. 서류"]])
        self.assertEqual([c["chunk_id"] for c in chunks], [f"99-S9-{n:04d}" for n in range(1, 5)])

    def test_heading_alone_goes_with_the_next_section(self):
        blocks = [
            text_block(1, "1. 자격", heading=True),
            text_block(2, "가. 나이", section=("1. 자격", "가. 나이"), heading=True),
            text_block(3, "19세 이상", section=("1. 자격", "가. 나이")),
            text_block(4, "2. 일정", section=("2. 일정",), heading=True),
        ]
        self.assertEqual(
            raws(cut(blocks, sections=True)), ["1. 자격\n가. 나이\n19세 이상", "2. 일정"]
        )

    def test_paragraphs_are_kept_whole(self):
        texts = ["가" * 200, "나" * 200, "다" * 80, "라" * 300]
        chunks = raws(cut([text_block(n, t) for n, t in enumerate(texts)], whole=True))
        self.assertEqual(
            chunks, ["\n".join(texts[:3]), "\n".join(texts[2:])]
        )  # 80자 문단은 겹침 100자에 들어 되풀이된다

    def test_long_paragraph_is_cut_after_a_sentence(self):
        first, second = "가" * 280 + " 2026. 12. 28. 기준입니다.", "나" * 260 + " 합니다."
        self.assertEqual(
            raws(cut([text_block(1, first + " " + second)], whole=True)), [first, second]
        )
        words = " ".join(["다라마"] * 200)
        for part in raws(cut([text_block(1, words)], whole=True)):
            self.assertTrue(len(part) <= 500 and set(part.split()) == {"다라마"})

    def test_title_goes_only_to_index_and_context(self):
        blocks = [
            text_block(1, "가" * 400),
            text_block(2, "나" * 40, section=("2. 일정", "가. 접수")),
        ]
        plain, titled = (
            cut(blocks, sections=True, whole=True),
            cut(blocks, sections=True, whole=True, title=True),
        )
        self.assertEqual(raws(plain), raws(titled))
        self.assertEqual(titled[1]["text_for_index"], "SH 3차 > 2. 일정 > 가. 접수\n" + "나" * 40)
        self.assertEqual(passage(titled[1]), "2. 일정 > 가. 접수\n" + "나" * 40)
        self.assertEqual(passage(plain[1]), "나" * 40)


class TableChunkTest(unittest.TestCase):
    ROWS = [["단지", "계약금", "잔금"]] + [
        [f"{n}단지", str(n) * 50, str(n) * 50] for n in range(1, 9)
    ]
    HEAD = "| 단지 | 계약금 | 잔금 |\n|---|---|---|"
    PLAN = {"sections": True, "whole": True, "title": True}

    def blocks(self, label=""):
        return [
            text_block(1, "2. 금액", page=5, section=("2. 금액",), heading=True),
            table_block(2, self.ROWS, [5] * 5 + [6] * 4, label),
            text_block(3, "※ 바뀔 수 있음", page=6, section=("2. 금액",)),
        ]

    def line(self, n):
        return "| " + " | ".join(self.ROWS[n]) + " |"

    def test_header_is_repeated_and_counted(self):
        chunks = cut(self.blocks(), **self.PLAN, table="markdown")
        self.assertEqual(
            chunks[0]["text_raw"], "\n".join(["2. 금액", self.HEAD, *map(self.line, (1, 2, 3, 4))])
        )
        self.assertEqual(chunks[0]["context"], "2. 금액")  # 첫 청크에는 열 이름이 이미 있다
        self.assertEqual(chunks[1]["text_raw"], "\n".join(map(self.line, (5, 6, 7, 8))))
        self.assertEqual(
            passage(chunks[1]), "\n".join(["2. 금액", self.HEAD, chunks[1]["text_raw"]])
        )
        self.assertEqual(
            [c["pages"] for c in chunks], [[5], [6], [6]]
        )  # 되풀이한 열 이름의 쪽은 넣지 않는다
        self.assertEqual((chunks[2]["text_raw"], chunks[2]["kind"]), ("※ 바뀔 수 있음", "text"))
        self.assertTrue(
            all(len(c["text_for_index"]) <= 500 + len("SH 3차 > 2. 금액\n") for c in chunks)
        )

    def test_model_gets_the_header_of_a_cut_table(self):
        """글자 수로 자른 표는 색인에 넣는 글을 바꾸지 않고, LLM에 넘길 때만 열 이름과 잘린 행을 붙인다."""
        plain, titled = cut(self.blocks()), cut(self.blocks(), title=True)
        self.assertEqual(raws(titled), raws(plain))
        self.assertEqual(
            [c["text_for_index"] for c in titled],
            ["SH 3차 > 2. 금액\n" + c["text_raw"] for c in titled],
        )
        self.assertEqual(titled[0]["context"], "2. 금액")
        row = next(n for n in range(1, 9) if titled[1]["text_raw"].split("\n")[0] in self.line(n))
        self.assertEqual(titled[1]["context"], "\n".join(["2. 금액", self.HEAD, self.line(row)]))
        chunk = cut(
            [text_block(1, "가" * 396, section=("2. 금액",)), *self.blocks()[1:]], title=True
        )[1]  # 열 이름의 중간에서 시작한다
        self.assertTrue(chunk["text_raw"].startswith("지 | 계약금"), chunk["text_raw"][:20])
        self.assertEqual(chunk["context"], "2. 금액\n" + self.HEAD)
        before = 400 - 1 - len(self.HEAD.split("\n")[0] + "\n")
        chunk = cut(
            [text_block(1, "가" * before, section=("2. 금액",)), *self.blocks()[1:]], title=True
        )[1]  # 구분선이 시작하는 자리에서 시작한다
        self.assertTrue(chunk["text_raw"].startswith("|---|"), chunk["text_raw"][:20])
        self.assertEqual(chunk["context"], "2. 금액\n" + self.HEAD)

    def test_s7_cuts_like_s1_and_adds_what_s3_adds(self):
        blocks = [
            text_block(0, "가" * 30, page=5, section=("1. 자격",)),
            *self.blocks(),
            text_block(4, "나" * 30, page=6, section=("3. 서류",)),
        ]
        s1, s3, s7 = (
            Chunker(blocks, s, STRATEGIES[s], "SH 3차").chunks() for s in ("S1", "S3", "S7")
        )
        self.assertEqual(raws(s7), raws(s1))
        self.assertNotEqual(raws(s7), raws(s3))
        self.assertEqual(
            [c["section_path"] for c in s7],
            [["1. 자격"], *[["2. 금액"]] * (len(s7) - 2), ["3. 서류"]],
        )
        self.assertEqual(
            [c["text_for_index"] for c in s7],
            [f"SH 3차 > {c['section_path'][0]}\n{c['text_raw']}" for c in s7],
        )
        self.assertEqual(
            [self.HEAD in c["context"] for c in s7], [False, False, *[True] * (len(s7) - 3), False]
        )
        self.assertTrue(
            s7[2]["context"].startswith("2. 금액\n" + self.HEAD + "\n| ")
        )  # 잘린 행도 되풀이한다

    def test_s8_keeps_sections_and_paragraphs_whole(self):
        texts = ["가" * 200, "나" * 200, "다" * 300]
        blocks = [
            *(text_block(n, t, page=5) for n, t in enumerate(texts)),
            text_block(4, "라" * 30, page=5, section=("3. 서류",)),
            *self.blocks()[1:],
        ]

        def half(text):
            return len(text) // 2

        a, b = (Chunker(blocks, s, STRATEGIES[s], "SH 3차", half).chunks() for s in ("S8a", "S8b"))
        self.assertEqual(
            raws(a)[:3], ["\n".join(texts[:2]), texts[2], "라" * 30]
        )  # 문단은 끊지 않고, 짧아도 다른 절과 합치지 않는다
        self.assertEqual(
            raws(b)[:2], ["\n".join(texts), "라" * 30]
        )  # 450토큰 안이면 절을 통째로 둔다
        for chunks in (a, b):
            self.assertTrue(
                all(
                    c["text_for_index"] == f"SH 3차 > {c['section_path'][0]}\n{c['text_raw']}"
                    for c in chunks
                )
            )
            for n in range(1, 9):
                self.assertTrue(
                    any(self.line(n) in c["text_raw"] for c in chunks)
                )  # 표의 행도 끊지 않는다

    def test_one_chunk_for_each_row(self):
        chunks = cut(self.blocks("[신규]\n"), **self.PLAN, table="rows")
        self.assertEqual(len(chunks), 9)
        self.assertEqual(
            chunks[0]["text_raw"], "\n".join(["2. 금액", "[신규]", self.HEAD, self.line(1)])
        )
        self.assertEqual(chunks[1]["text_raw"], self.line(2))
        self.assertEqual(
            chunks[1]["text_for_index"],
            f"SH 3차 > 2. 금액\n[신규]\n단지=2단지, 계약금={'2' * 50}, 잔금={'2' * 50}",
        )
        self.assertEqual(chunks[1]["context"], "2. 금액\n[신규]\n" + self.HEAD)

    def test_long_cell_keeps_its_row_and_column_names(self):
        block = table_block(
            1,
            [
                ["항목", "내용"],
                ["계약", "가" * 300 + " 합니다. " + "나" * 300 + " 합니다."],
                ["입주", "다"],
            ],
            [5, 5, 5],
        )
        first, second = cut([block], whole=True, table="markdown")
        self.assertTrue(first["text_raw"].endswith("합니다."))
        lone = cut(
            [table_block(1, [["항목", "내용"], ["", "가" * 490 + " 합니다."]], [5, 5])],
            whole=True,
            table="markdown",
        )
        self.assertFalse(
            [c for c in lone if not c["block_ids"]]
        )  # 행 끝의 `|`만 든 청크가 생기지 않는다
        self.assertEqual(second["context"], "| 항목 | 내용 |\n|---|---|\n| 계약 |")
        self.assertEqual(second["text_raw"], "나" * 300 + " 합니다. |\n| 입주 | 다 |")
        rows = cut([block], whole=True, table="rows")
        self.assertEqual(
            [c["text_for_index"][:9] for c in rows],
            ["항목=계약, 내용", "항목=계약, 내용", "항목=입주, 내용"],
        )

    def test_header_stays_with_the_first_row(self):
        chunks = raws(
            cut([text_block(1, "가" * 450), table_block(2, self.ROWS, [5] * 9)], whole=True)
        )
        self.assertEqual(chunks[0], "가" * 450)
        self.assertTrue(chunks[1].startswith(self.HEAD + "\n" + self.line(1)))

    def test_token_limits(self):
        chunks = cut(
            [text_block(n, "가" * 30) for n in range(20)],
            lambda text: len(text) * 2,
            whole=True,
            unit="tokens",
            size=300,
            overlap=0,
        )
        self.assertEqual(
            {len(c["text_raw"]) for c in chunks}, {30 * 4 + 3}
        )  # 150자까지. 5문단이면 154자다
        text = "".join(chr(0xAC00 + n) for n in range(1000))
        chunks = raws(
            cut([text_block(1, text)], len, title=True, unit="tokens", size=250, overlap=50)
        )
        self.assertEqual(
            {len("SH 3차 > 1. 자격\n" + c) for c in chunks[:-1]}, {250}
        )  # 제목까지 넣어 센다
        self.assertEqual(chunks[0] + "".join(c[50:] for c in chunks[1:]), text)
        chunks = cut(
            self.blocks(), len, **self.PLAN, table="markdown", unit="tokens", size=300, overlap=60
        )
        self.assertTrue(all(len(c["text_for_index"]) <= 300 for c in chunks))
        wide = table_block(1, [["이름" * 60, "값"], ["가", "1"], ["나", "2"]], [5, 5, 5])
        chunks = cut([wide], len, whole=True, table="markdown", unit="tokens", size=150, overlap=30)
        self.assertEqual([len(c["text_for_index"]) for c in chunks], [148, 148])
        self.assertEqual(chunks[1]["text_raw"], "| 나 | 2 |")
        chunks = cut(
            [wide], len, whole=True, table="markdown", unit="tokens", size=149 - 5, overlap=30
        )
        self.assertEqual(
            chunks[-1]["text_raw"], "| 나 | 2 |"
        )  # 열 이름까지 넣어 크기를 넘어도 행은 나누지 않는다
        self.assertGreater(len(chunks[-1]["text_for_index"]), 144)
        chunks = cut(
            [text_block(1, " ".join(["가나다"] * 300))], lambda text: len(text) * 2, whole=True
        )
        self.assertTrue(
            all(len(c["text_raw"]) <= 225 for c in chunks)
        )  # 글자 수가 남아도 450토큰에서 자른다

    def test_nothing_is_lost(self):
        blocks = self.blocks("[신규]\n") + [
            text_block(4, "라" * 700 + " " + "마" * 100, section=("3. 서류",))
        ]
        source = "".join("\n".join(b["text"] for b in blocks).split())
        for plan in (
            {"sections": True},
            {"whole": True},
            self.PLAN,
            {**self.PLAN, "table": "markdown"},
            {**self.PLAN, "table": "rows"},
        ):
            at = 0
            for text in raws(cut(blocks, **plan)):
                text = "".join(text.split())
                start = source.rfind(text, 0, at + len(text))
                self.assertGreaterEqual(start, 0, plan)
                at = max(at, start + len(text))
            self.assertEqual(at, len(source), plan)


if __name__ == "__main__":
    unittest.main()
