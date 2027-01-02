"""값 견주기와 답 쓰기의 작은 시험. 모델도 API도 부르지 않는다: python -m unittest discover -s tests"""

import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from notice_rag.answering import SETTINGS, build_prompt, check, same_model, write_answer  # noqa: E402
from notice_rag.values import amounts, dates, ratios, unsupported  # noqa: E402


def found(*texts):
    return [
        (0.03, {"chunk_id": f"08-S0-{n}", "doc_id": "08", "pages": [n, n + 1], "text_raw": t})
        for n, t in enumerate(texts, 1)
    ]


class ValuesTest(unittest.TestCase):
    def test_amounts(self):
        for text, won in {
            "8,496만 원": 84_960_000,
            "84,960천원": 84_960_000,
            "1,699만 2천 원": 16_992_000,
            "339,000원": 339_000,
            "4억 2,666만 원": 426_660_000,
            "25,100만원": 251_000_000,
            "2억 5천만 원": 250_000_000,
            "3억 4,500만 이하": 345_000_000,
            "20만 2,000원": 202_000,
            "5백만원": 5_000_000,
            "1.5억": 150_000_000,
        }.items():
            self.assertEqual([a for a, _ in amounts(text)], [won], text)

    def test_amounts_in_thousands_and_hundreds_of_man(self):
        """`8천2백만원`을 8천 원과 2백만 원으로 나눠 읽어, 맞게 뽑은 소득을 버린 일이 있다 (cond-06)"""
        for text, won in {
            "8천2백만원": 82_000_000,
            "3천6백만원": 36_000_000,
            "8천 2백만 원": 82_000_000,
            "2백5십만원": 2_500_000,
            "5천300만원": 53_000_000,
            "1억2천5백만원": 125_000_000,
            "1억 2천5백만 이하": 125_000_000,
            "1천5백원": 1_500,
            "1억 5천원": 100_005_000,
            "2억 5천까지": 250_000_000,
            "보증금 1억 5천, 월세": 150_000_000,
        }.items():
            self.assertEqual([a for a, _ in amounts(text)], [won], text)

    def test_amounts_stay_apart(self):
        self.assertEqual(
            [a for a, _ in amounts("84,960 16,992 339,000원")], [339_000]
        )  # 표의 숫자가 이어 붙지 않는다
        self.assertEqual(
            [a for a, _ in amounts("1순위 100만원, 2순위 200만원")], [1_000_000, 2_000_000]
        )
        self.assertEqual([a for a, _ in amounts("100만 200만 원")], [1_000_000, 2_000_000])
        self.assertEqual([a for a, _ in amounts("2천 3천원")], [2_000, 3_000])
        self.assertEqual(
            [a for a, _ in amounts("2억 5천만원 3억 1천만원")], [250_000_000, 310_000_000]
        )
        self.assertEqual(amounts("만 19세, 29호, 22㎡, 7년 이내"), [])

    def test_dates(self):
        self.assertEqual(
            [d for d, _ in dates("2027년 1월 12일(화)부터 1월 13일")],
            [(2027, 1, 12), (None, 1, 13)],
        )
        self.assertEqual(
            [d for d, _ in dates("2027. 1. 11.(월) 10:00 ~ 1. 13.(수) 17:00, 2021.12.22. 이후")],
            [(2027, 1, 11), (None, 1, 13), (2021, 12, 22)],
        )
        self.assertEqual(
            [d for d, _ in dates("’24.6.25이후 출생, ‘19.6.26이후")], [(2024, 6, 25), (2019, 6, 26)]
        )
        self.assertEqual(dates("24.6.25 전용 29.5 ㎡, 4.2 신청, 3. 1. 다음, 13월 40일"), [])

    def test_ratios(self):
        self.assertEqual([r for r, _ in ratios("70%, 100퍼센트, 3.5 %")], [70, 100, 3.5])

    def test_unsupported(self):
        table = (
            "| 원에디션강남 | 84,960 | 16,992 | 339,000 |\n2027. 1. 12.(화), 월평균소득의 100퍼센트"
        )
        self.assertEqual(
            unsupported("보증금 8,496만 원, 월 339,000원, 1월 12일, 100%", [table]), []
        )
        self.assertEqual(
            unsupported("보증금 8,500만 원, 1월 13일, 70%", [table]),
            ["8,500만 원", "1월 13일", "70%"],
        )
        self.assertEqual(
            unsupported("2026년 1월 12일", [table]), ["2026년 1월 12일"]
        )  # 연도가 다르면 다른 날이다
        self.assertEqual(
            unsupported("100만 원", ["100퍼센트"]), ["100만 원"]
        )  # 쉼표 없는 숫자는 금액으로 넘겨짚지 않는다


class AnsweringTest(unittest.TestCase):
    def test_prompt(self):
        text = build_prompt("보증금은?", found("가 {나}", "다"), {"08": "SH 3차"}, "공고: SH 3차")
        for part in (
            "## 질문\n보증금은?",
            "공고: SH 3차",
            "[1] 점수 0.0300 · SH 3차 · 1, 2쪽\n가 {나}",
            "[2]",
        ):
            self.assertIn(part, text)
        self.assertIn("찾은 것이 없다", build_prompt("보증금은?", [], {}))

    def test_column_names_reach_the_model(self):
        rows = found("| 84,960 | 16,992 |")
        rows[0][1]["context"] = "2. 금액(2026. 5. 7. 기준)\n| 보증금 | 계약금 |\n|---|---|"
        self.assertIn(
            "1, 2쪽\n2. 금액(2026. 5. 7. 기준)\n| 보증금 | 계약금 |\n|---|---|\n| 84,960 | 16,992 |",
            build_prompt("보증금은?", rows, {"08": "SH 3차"}),
        )
        result = {"answer": "2026년 5월 7일 기준입니다", "used": [1], "status": "answered"}
        self.assertEqual(
            check("언제 기준이에요", rows, result)["not_in_found"], []
        )  # 앞에 붙인 글의 값도 근거로 본다

    def client(self, stop="end_turn"):
        self.sent = []
        reply = SimpleNamespace(
            stop_reason=stop,
            usage=SimpleNamespace(input_tokens=10, output_tokens=5),
            content=[
                SimpleNamespace(type="thinking"),
                SimpleNamespace(
                    type="text",
                    text=json.dumps({"answer": "네", "used": [1], "status": "answered"}),
                ),
            ],
        )
        return SimpleNamespace(
            messages=SimpleNamespace(create=lambda **sent: self.sent.append(sent) or reply)
        )

    def test_write_answer(self):
        result = write_answer(self.client(), "물음")
        self.assertEqual(
            (result["answer"], result["used"], result["status"], result["input_tokens"]),
            ("네", [1], "answered", 10),
        )
        self.assertEqual(self.sent[0]["output_config"], SETTINGS["output_config"])
        with self.assertRaises(RuntimeError):
            write_answer(self.client("max_tokens"), "물음")

    def test_same_model(self):
        """앞에 회사 이름이, 뒤에 날짜나 판이 붙은 것은 같은 모델이다"""
        for got in (
            "claude-opus-4-8",
            "claude-opus-4-8-20260601",
            "anthropic/claude-opus-4-8",
            "us.anthropic.claude-opus-4-8-v1:0",
        ):
            self.assertTrue(same_model("claude-opus-4-8", got), got)
        for got in (
            "claude-haiku-4-5-20251001",
            "claude-opus-4-7",
            "claude-opus-4-80",
            "claude-opus-4",
            "my-claude-opus-4-8",
            "",
        ):
            self.assertFalse(same_model("claude-opus-4-8", got), got)

    def test_check(self):
        result = {
            "answer": "보증금 8,496만 원, 월 20만 원이고 소득은 300만 원입니다",
            "used": [2, 9],
        }
        self.assertEqual(
            check("소득이 300만 원이에요", found("월 200,000원", "84,960"), result),
            {"bad_numbers": [9], "not_in_used": ["20만 원"], "not_in_found": []},
        )

    def test_env_file(self):
        try:
            import anthropic  # noqa: F401

            from notice_rag.answering import make_client
        except ImportError:
            self.skipTest("anthropic이 없음")
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "settings"
            path.write_text(
                "# 설명\nANTHROPIC_API_KEY='abc'\nANTHROPIC_BASE_URL=https://example.test\nOTHER=1\n",
                encoding="utf-8",
            )
            client = make_client(path)
        self.assertEqual(
            (client.api_key, str(client.base_url).rstrip("/")), ("abc", "https://example.test")
        )


if __name__ == "__main__":
    unittest.main()
