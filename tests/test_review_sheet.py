"""확인 화면에서 가릴 값을 고르는 법과 표 문항 검사의 시험"""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "eval"))
from check_questions import lost_values  # noqa: E402
from review_sheet import answer_in, card, split_values, table_blanks  # noqa: E402


def hidden(text):
    return [part for part, kind in split_values(text) if kind]


class SplitValuesTest(unittest.TestCase):
    def test_values_are_hidden(self):
        for text, values in [
            ("보증금 84,960천원", ["84,960"]),
            ("1순위 100만원", ["100"]),
            ("2억 8,000만 원", ["2", "8,000"]),
            ("29호", ["29"]),
            ("소득 70% 이하", ["70"]),
            ("2027년 1월 6일 17시", ["2027년 1월 6일", "17시"]),
            ("1월 13일", ["1월 13일"]),
            ("10시~17시", ["10시~17시"]),
        ]:
            with self.subTest(text):
                self.assertEqual(hidden(text), values)

    def test_conditions_stay_visible(self):
        """묻는 조건까지 가리면 무엇을 찾아야 하는지 알 수 없다"""
        for text in [
            "2순위",
            "미리내집 9차",
            "51㎡",
            "3인 가구",
            "만 19세",
            "혼인신고일(7년 이내)",
            "101호선 근처",
        ]:
            with self.subTest(text):
                self.assertEqual(hidden(text), [])

    def test_text_is_kept(self):
        text = "소득 있음 50,400천원, 202,000원"
        self.assertEqual("".join(part for part, _ in split_values(text)), text)


class CardTest(unittest.TestCase):
    def item(self, group, must_include):
        return {
            "id": "t-01",
            "group": group,
            "topic": "보증금과 임대료",
            "question": "질문",
            "missing": [],
            "answer": "답은 안 됨",
            "must_include": must_include,
            "evidence": [],
            "absent_terms": [],
        }

    def before(self, group, must_include):
        """답을 견주기 전에 보이는 글"""
        page = card(self.item(group, must_include), {})
        return page.split('<div class="after">')[0], page

    def test_answer_is_not_shown_before_typing(self):
        shown, page = self.before("A", ["안 됨", "총자산 25,100만원"])
        self.assertIn(" data-blind", page)
        self.assertNotIn("안 됨", shown)
        self.assertNotIn(">25,100", shown)
        self.assertIn("총자산 <input", shown)

    def test_without_values_nothing_is_hidden(self):
        for group, must_include in [
            ("A", ["2순위"]),
            ("C", ["혼인신고일(7년 이내)"]),
            ("D", ["금액 100만원은 공고에 없음"]),
        ]:
            with self.subTest(group):
                self.assertNotIn(" data-blind", self.before(group, must_include)[1])


class TableQuestionTest(unittest.TestCase):
    """표 문항은 종류를 가리지 않고 답을 모두 가린다"""

    def test_every_short_answer_is_typed(self):
        for must, blanks in [
            (["소득기준 110%"], [("110", "number")]),
            (["최대 10년"], [("10", "number")]),
            (["417대"], [("417", "number")]),
            (["별 3개(★★★)"], [("3", "star")]),
            (["600~900lux"], [("600", "number"), ("900", "number")]),
            (["MyMy서비스 이용 O"], [("O", "ox")]),
            (["5월 1일", "7월 6일"], [("5월 1일", "date"), ("7월 6일", "date")]),
            (["강남구청역 2번출구"], [("강남구청역 2번출구", "text")]),
            (["적용"], [("적용", "text")]),
        ]:
            with self.subTest(must):
                self.assertEqual(
                    [part for parts in table_blanks(must) for part in parts if part[1]], blanks
                )

    def test_long_answer_is_not_typed(self):
        for must in (
            ["신청자의 주민등록표등본에 등재되어 있는 사람"],
            ["세대구성원에 포함", "자격검증 예외"],
        ):
            with self.subTest(must):
                self.assertIsNone(table_blanks(must))

    def test_stars_do_not_leak(self):
        self.assertNotIn(
            "★", "".join(text for parts in table_blanks(["별 3개(★★★)"]) for text, _ in parts)
        )

    def test_answer_is_found_as_printed(self):
        self.assertEqual(answer_in("5.1(금) ~ 7.6(월)", ["5월 1일", "7월 6일"]), ["5.1(", "7.6("])
        self.assertEqual(answer_in("수평피난거리 ★★★", ["별 3개(★★★)"]), ["★★★"])

    def test_answer_missing_from_quote_is_reported(self):
        """쉼표로 이어진 큰 수의 일부나 별의 수가 다른 것은 같은 값이 아니다"""
        for must, quote, lost in [
            ("6,020천원", "120,400 6,020 114,380", False),
            ("400천원", "120,400 6,020", True),
            ("별 1개(★)", "수평피난거리 ★", False),
            ("별 1개(★)", "피난설비 ★★", True),
            ("5월 1일", "5.1(금)", False),
            ("5월 1일", "15.1(금)", True),
            ("5월 1일", "5.10(금)", True),
            ("MyMy서비스 이용 O", "경우 O 1통", False),
            ("국가보훈부", "O 국가 보훈부", False),
        ]:
            with self.subTest(must=must, quote=quote):
                self.assertEqual(lost_values([must], quote), [must] if lost else [])


if __name__ == "__main__":
    unittest.main()
