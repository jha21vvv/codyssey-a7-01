"""의도와 조건 뽑기의 작은 시험. API를 부르지 않는다: python -m unittest discover -s tests"""

import json
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "eval")]
from score_conditions import grade, load_items, stolen  # noqa: E402

from notice_rag.understand import (  # noqa: E402
    APPLICANT,
    PROMPT,
    SEARCH,
    SETTINGS,
    normalize,
    problems,
    tidy,
    understand,
)


def answer(intent="eligibility", asked=(), search=(), applicant=()):
    return {
        "intent": intent,
        "asked": list(asked),
        "search": [
            dict(zip(("notice", "field", "value", "source_text"), r, strict=False)) for r in search
        ],
        "applicant": [
            dict(zip(("whose", "field", "value", "source_text"), r, strict=False))
            for r in applicant
        ],
    }


class FakeClient:
    """정해 둔 답을 차례로 돌려주고, 받은 지시문을 남긴다."""

    def __init__(self, *answers, stop="end_turn"):
        self.answers, self.stop, self.prompts, self.messages = list(answers), stop, [], self

    def create(self, model, messages, **settings):
        self.prompts.append(messages[0]["content"])
        return SimpleNamespace(
            stop_reason=self.stop,
            usage=SimpleNamespace(input_tokens=10, output_tokens=5),
            content=[
                SimpleNamespace(type="thinking"),
                SimpleNamespace(
                    type="text", text=json.dumps(self.answers.pop(0), ensure_ascii=False)
                ),
            ],
        )


class NormalizeTest(unittest.TestCase):
    def test_same_value_same_text(self):
        for field, values, clean in (
            ("age", ("29세", "29살", "만 29세"), "29세"),
            ("age", ("1998년생", "98년생", "98년 생"), "1998년생"),
            ("age", ("05년생",), "2005년생"),
            ("round", ("3차", "제3차", "제 3 차"), "3차"),
            ("rank", ("3순위", "3 순위"), "3순위"),
            ("household_size", ("3명", "3인", "3"), "3명"),
            ("announced", ("11월", "11 월"), "11월"),
            ("announced", ("05월",), "5월"),
            ("announced", ("2026", "26년", "2026년"), "2026"),
            ("announced", ("2026-05", "2026년 5월", "26년 5월"), "2026-05"),
            ("announced", ("2026-05-07", "2026.5.7", "2026년 5월 7일"), "2026-05-07"),
            ("income", ("월 3000000원", "월 300만 원", "월 300만"), "월 3000000원"),
            ("income", ("연 4,000만 원", "연 4천만원"), "연 40000000원"),
            ("income", ("80%", "80 퍼센트"), "80%"),
            ("deposit_max", ("5천만", "5,000만 원", "50000000원"), "50000000원"),
            ("assets", ("2억 8천만 원",), "280000000원"),
            ("car", ("없음",), "없음"),
            ("married_for", ("5년",), "5년"),
            ("married_for", ("2023-03-15", "2023. 3. 15."), "2023-03-15"),
            ("married_for", ("2023년 3월",), "2023-03"),
            ("child_age", ("4세", "4살"), "4세"),
            ("child_age", ("2023-03-28 이후", "2023.3.28 이후 출생"), "2023-03-28 이후"),
            ("child_age", ("8개월",), "8개월"),
            ("children", ("임신 중",), "임신 중"),
            ("category", ("신혼·신생아 매입임대 Ⅰ",), "신혼·신생아 매입임대Ⅰ"),
            ("agency", ("sh",), "SH"),
        ):
            for value in values:
                self.assertEqual(normalize(field, value), clean, f"{field} {value}")

    def test_unfit_values(self):
        for field, value in (
            ("age", "많음"),
            ("agency", "GH"),
            ("group", "직장인"),
            ("round", "세 번째"),
            ("income", "3000000원"),
            ("income", "넉넉함"),
            ("announced", "13월 5"),
            ("deposit_max", "1억 또는 2억"),
            ("household_size", "3명과 4명"),
            ("complex", " "),
            ("married_for", "오래"),
        ):
            self.assertIsNone(normalize(field, value), f"{field} {value}")
        self.assertEqual(
            normalize("announced", "작년"), "작년"
        )  # 오늘을 알아야 하는 말은 그대로 넘긴다


class TidyTest(unittest.TestCase):
    question = "어머니가 74세인데 SH 행복주택 3차 넣을 수 있어요? 월 800만 원쯤 벌어요"

    def test_source_must_be_in_question(self):
        self.assertIsNone(
            problems(self.question, "age", "74세", "어머니가  74세")
        )  # 빈칸의 차이는 괜찮다
        self.assertIn("질문에 없음", problems(self.question, "age", "74세", "아버지가 74세"))
        self.assertIn("질문에 없음", problems(self.question, "housing", "무주택", " "))
        self.assertIn(
            "금액이 질문과 다름", problems(self.question, "income", "월 9000000원", "월 800만 원")
        )
        self.assertIsNone(problems(self.question, "income", "월 8000000원", "월 800만 원쯤"))

    def test_tidy(self):
        raw = answer(
            asked=["일정", "일정"],
            search=[
                (1, "round", "제3차", "3차"),
                (1, "round", "3차", "행복주택 3차"),
                (1, "region", "강남", "강남"),
            ],
            applicant=[("부모", "age", "74살", "74세")],
        )
        result, dropped = tidy(self.question, raw)
        self.assertEqual(
            [(r["field"], r["value"]) for r in result["search"]],
            [("round", "3차"), ("category", "행복주택")],
        )  # 유형은 빠뜨려서 코드가 읽어 채웠다
        self.assertEqual(
            (result["applicant"][0]["whose"], result["applicant"][0]["value"], result["asked"]),
            ("부모", "74세", ["일정"]),
        )
        self.assertEqual([d["field"] for d in dropped], ["region"])

    def test_rounds_and_years_are_read_again(self):
        """작은 모델이 빠뜨린 회차와 해, 유형을 채운다. 바르게 뽑은 것은 그대로다 (D-034)"""

        def read(question, *rows):
            found, _ = tidy(question, answer(search=rows))
            return {(r["notice"], r["field"]): r["value"] for r in found["search"]}

        happy, lh = (1, "category", "행복주택", "행복주택"), (1, "agency", "LH", "LH")
        self.assertEqual(
            read("SH 행복주택 2025년 3차 언제예요?", happy),
            {(1, "category"): "행복주택", (1, "round"): "3차", (1, "announced"): "2025"},
        )
        self.assertEqual(
            read("미리내집 제7차 서류 언제 내요?"),
            {(1, "category"): "미리내집", (1, "round"): "7차"},
        )
        self.assertEqual(
            read("LH 26년 상반기 공고요", lh),
            {(1, "agency"): "LH", (1, "round"): "상반기", (1, "announced"): "2026"},
        )
        self.assertEqual(
            read("2026년 2차 행복주택이요", happy, (1, "announced", "2026-02", "2026년 2차"))[
                1, "announced"
            ],
            "2026",
        )  # 2차는 2월이 아니다
        self.assertEqual(
            read("2026년 2월 행복주택이요", happy, (1, "announced", "2026-02", "2026년 2월"))[
                1, "announced"
            ],
            "2026-02",
        )
        self.assertEqual(read("행복주택 2차 말고 3차요", happy)[1, "round"], "3차")
        self.assertNotIn(
            (1, "round"), read("행복주택 1차랑 3차요", happy)
        )  # 공고는 하나인데 회차가 둘이면 어느 것인지 정하지 않는다
        for question in (
            "차상위인데 행복주택 2순위 돼요?",
            "자동차 2차량이면 행복주택 안 돼요?",
            "1차적으로 행복주택 서류를 봐요?",
        ):
            self.assertNotIn((1, "round"), read(question, happy), question)
        self.assertEqual(
            read("LH 4차 행복주택 1순위 돼요?", lh, happy, (1, "status", "접수 예정", "4차")),
            {(1, "agency"): "LH", (1, "category"): "행복주택", (1, "round"): "4차"},
        )
        self.assertNotIn(
            (1, "housing_type"),
            read("행복주택 에이크로 1202호요", happy, (1, "housing_type", "1202호", "1202호")),
        )

    def test_read_narrower_than_said(self):
        """LLM이 말보다 좁게 읽은 유형과 접수 상태를 되돌리고, 한 번 말한 회차를 두 공고에 채운다"""

        def read(question, *rows):
            found, _ = tidy(question, answer(search=rows))
            return {(r["notice"], r["field"]): r["value"] for r in found["search"]}

        def narrow(said):
            return (1, "category", "일반주택형 미리내집", said)

        self.assertEqual(
            read("아파트로 나오는 미리내집 9차요", narrow("미리내집"))[1, "category"], "미리내집"
        )
        self.assertEqual(
            read("미리내집 9차를 일반공급으로요", narrow("미리내집"))[1, "category"], "미리내집"
        )
        for question in (
            "일반주택형 미리내집 1차요",
            "공공한옥 미리내집이요",
            "빌라로 나온 미리내집이요",
            "매입임대로 나온 미리내집이요",
        ):
            self.assertEqual(
                read(question, narrow("미리내집"))[1, "category"], "일반주택형 미리내집", question
            )
        self.assertEqual(
            read("미리내집 9차 신생아 있는 집도 넣을 수 있어요?", narrow("미리내집"))[
                1, "category"
            ],
            "미리내집",
        )  # 신생아가 있는 집은 집의 꼴이 아니다
        self.assertNotIn(
            (1, "status"),
            read("서류심사 대상자가 되면요?", (1, "status", "접수 중", "서류심사 대상자")),
        )
        self.assertEqual(
            read("지금 접수 중인 거요", (1, "status", "접수 중", "접수 중"))[1, "status"], "접수 중"
        )
        both = [
            (n, f, v, s)
            for n, a in ((1, "LH"), (2, "SH"))
            for f, v, s in (("category", "행복주택", "행복주택"), ("agency", a, a))
        ]
        found = read("2026년 1차 행복주택을 LH랑 SH 중에 어디가 싸요?", *both)
        self.assertEqual(
            [found[n, f] for n in (1, 2) for f in ("round", "announced")], ["1차", "2026"] * 2
        )
        self.assertNotIn(
            (2, "round"), read("LH 1차 행복주택이랑 SH 행복주택 중에 어디가 싸요?", *both)
        )  # 1차는 LH의 것일 수 있다
        self.assertNotIn((2, "round"), read("LH 3차 행복주택이 SH 거보다 싼가요?", *both))
        self.assertNotIn(
            (2, "round"),
            read(
                "2026년 1차 행복주택을 LH랑 SH 공릉 중에 어디가 싸요?",
                *both,
                (2, "complex", "공릉", "공릉"),
            ),
        )

    def test_month_without_year(self):
        """`11월에 나온`은 LLM이 빠뜨려도 읽는다. 공고가 나온 달이 아니면 읽지 않고, 해와 따로 뽑혔으면 합친다"""

        def announced(question, *search):
            clean = tidy(
                question,
                answer("notice_content", search=[(1, "category", "행복주택", "행복주택"), *search]),
            )[0]
            return [r["value"] for r in clean["search"] if r["field"] == "announced"]

        for question in (
            "11월에 나온 가좌 행복주택이요",
            "11월에 새로 올라온 행복주택",
            "11월 말에 공고한 행복주택",
        ):
            self.assertEqual(announced(question), ["11월"], question)
        for question in (
            "11월에 결혼했는데 행복주택 되나요?",
            "11월에 접수하는 행복주택",
            "9월에 나온 것과 11월에 나온 행복주택",
            "행복주택 11월 입주자",
            "행복주택이요. 11월에 나온 급여명세서를 내도 되나요?",
            "11월에 나온 거 말고 새로 나온 행복주택",
            "행복주택은 11월에 나온 거예요?",
            "11월에 나온 행복주택 당첨자 발표 봤어요",
        ):
            self.assertEqual(announced(question), [], question)
        self.assertEqual(
            announced(
                "2026년에 나온 행복주택이요, 11월에 나온 거",
                (1, "announced", "2026", "2026년"),
                (1, "announced", "11월", "11월에 나온"),
            ),
            ["2026-11"],
        )
        self.assertEqual(announced("13월에 나온 행복주택"), [])
        for said, value in (
            ("재작년", "재작년"),
            ("작년", "작년"),
            ("2025년", "2025-11"),
        ):  # 한 값으로 뽑히면 꼴이 맞지 않아 버려진다. 달만 채우면 올해 공고를 고른다
            self.assertEqual(
                announced(
                    f"{said} 11월에 나온 행복주택이요",
                    (1, "announced", f"{said} 11월", f"{said} 11월에 나온"),
                ),
                [value],
                said,
            )
        month = (1, "announced", "11월", "11월에 나온")
        self.assertEqual(announced("행복주택이요. 11월에 나온 거", month), ["11월"])
        self.assertEqual(
            announced("행복주택 2차는 11월에 나온 거 맞죠?", month), []
        )  # 회차로 정해진 공고다. 달이 틀려도 그 공고로 답해야 바로잡을 수 있다
        self.assertEqual(
            announced("재작년 11월에 나온 행복주택", (1, "announced", "재작년", "재작년"), month),
            ["재작년"],
        )  # 둘을 따로 걸면 오히려 넓어진다
        self.assertEqual(announced("11월에 나온 거 말고 다른 행복주택이요", month), [])

    def test_place_wanted_is_not_about_the_person(self):
        """찾는 집의 자리를 내 집이나 사는 곳으로 읽지 않는다"""

        def read(question, *person, search=()):
            clean = tidy(question, answer("find_notices", search=search, applicant=person))[0]
            return [(r["field"], r["value"]) for r in clean["search"] if r["field"] == "region"], [
                (r["field"], r["value"]) for r in clean["applicant"]
            ]

        self.assertEqual(
            read("기숙사형에 강남구 집도 있어요?", ("본인", "housing", "유주택", "집도 있어요")),
            ([("region", "강남구")], []),
        )
        self.assertEqual(
            read(
                "강남구에 집이 있어요. 신청 되나요?", ("본인", "housing", "유주택", "집이 있어요")
            ),
            ([], [("housing", "유주택")]),
        )
        self.assertEqual(
            read(
                "부모님이 강남구에 집이 있어요. 저도 돼요?",
                ("부모", "housing", "유주택", "집이 있어요"),
            ),
            ([], [("housing", "유주택")]),
        )
        for question, whose, source in (
            ("강서구에 집이 있는데 행복주택 신청할 수 있나요?", "본인", "집이 있는데"),
            ("남편이 노원구에 집이 있는데 저도 신청할 수 있나요?", "배우자", "집이 있는데"),
            ("강남구에 집이 있으면 안 되나요?", "본인", "집이 있으면"),
        ):
            self.assertEqual(
                read(question, (whose, "housing", "유주택", source)),
                ([], [("housing", "유주택")]),
                question,
            )
        self.assertEqual(
            read(
                "지금 관악구 사는데 계속 관악구에서 살고 싶어요",
                ("본인", "residence", "관악구", "관악구 사는데"),
                search=[(1, "region", "관악구", "관악구에서")],
            )[1],
            [("residence", "관악구")],
        )
        self.assertEqual(
            read("중랑구 살고 싶은데 집 있어요?", ("본인", "residence", "중랑구", "중랑구 살고")),
            ([], []),
        )
        self.assertEqual(
            read(
                "중랑구에서 살고 싶은데 지금은 강북구 살아요",
                ("본인", "residence", "중랑구", "중랑구에서"),
                ("본인", "residence", "강북구", "강북구 살아요"),
            ),
            ([], [("residence", "강북구")]),
        )
        self.assertEqual(
            read("중랑구 살고 있어요", ("본인", "residence", "중랑구", "중랑구 살고")),
            ([], [("residence", "중랑구")]),
        )

    def test_sole_earner(self):
        """부부 가운데 한 사람만 번다는 말은 다른 사람의 소득이 없다는 말이다. 배우자가 있다는 말이 없으면 채우지 않는다"""

        def incomes(question, *person):
            return sorted(
                (r["whose"], r["value"])
                for r in tidy(question, answer(applicant=person))[0]["applicant"]
                if r["field"] == "income"
            )

        mine, his = (
            ("본인", "income", "월 300만 원", "월 300만 원"),
            ("배우자", "income", "월 300만 원", "월 300만 원"),
        )
        for question in (
            "남편 혼자 벌고 세전으로 한 달에 월 300만 원쯤이에요",
            "아내만 버는데 월 300만 원이에요",
            "외벌이예요. 남편이 월 300만 원 받아요",
        ):
            self.assertEqual(
                incomes(question, his if "외벌이" in question else mine),
                [("배우자", "월 3000000원"), ("본인", "없음")],
                question,
            )
        for question in (
            "남편은 학생이고 저 혼자 벌어요. 월 300만 원이요",
            "외벌이고 제가 월 300만 원 벌어요",
        ):
            self.assertEqual(
                incomes(question, mine), [("배우자", "없음"), ("본인", "월 3000000원")], question
            )
        for question in (
            "혼자 벌어서 먹고살아요. 월 300만 원이요",
            "아버지만 버는데 저는 월 300만 원 받아요",
            "외벌이면 기준이 달라요? 월 300만 원이요",
            "맞벌이인데 이제 남편 혼자 벌고 월 300만 원이요",
            "이혼하고 저 혼자 벌어요. 월 300만 원이요",
            "남편 없이 혼자 벌어요. 월 300만 원이요",
            "부모님은 외벌이시고 저는 월 300만 원 받아요",
            "아버지 외벌이예요. 저는 월 300만 원 받아요",
            "언니는 결혼했고 저는 혼자 벌어서 살아요. 월 300만 원이요",
            "남편 혼자 벌고 저는 육아휴직 급여로 월 300만 원 받아요",
            "출산하면 남편 혼자 벌고 월 300만 원이요",
        ):
            self.assertEqual(incomes(question, mine), [("본인", "월 3000000원")], question)
        won = ("월 300만", "월 300만")
        self.assertEqual(
            incomes("신혼부부이고 제가 월 300만 벌어요", ("본인", "income", *won)),
            [("본인", "월 3000000원")],
        )  # 금액에 붙은 `만`이다
        self.assertEqual(
            incomes("저희 부부 합쳐서 월 300만 벌어요", ("가구", "income", *won)),
            [("가구", "월 3000000원")],
        )
        self.assertEqual(
            incomes("남편 혼자 벌고 저는 쉬어요"), []
        )  # 금액을 말하지 않았으면 그대로 둔다

    def test_work_means_income(self):
        """직장에 다닌다는 말은 소득이 있다는 말이다 (fin-10). 금액은 모른다. 남의 이야기, 그만둔 일, 가정은 채우지 않는다"""

        def incomes(question, *person):
            return [
                (r["whose"], r["value"])
                for r in tidy(question, answer(applicant=person))[0]["applicant"]
                if r["field"] == "income"
            ]

        for question in (
            "회사 다니는 청년이고 월세를 줄이고 싶어요",
            "스물일곱이고 회사 다녀요. 보증금 얼마예요?",
            "스물아홉 직장인이고 집 없어요",
            "그냥 회사원이라 월세가 궁금해요",
            "구로에 있는 회사에 다녀요",
            "직장 다니고 있는 청년이에요",
            "엄마랑 사는데 저는 회사 다녀요",
            "직장인 청년인데 월세 얼마예요?",
        ):
            self.assertEqual(incomes(question), [("본인", "있음")], question)
        for question in (
            "회사 다니다가 그만뒀어요",
            "얼마 전까지 회사 다녔어요",
            "회사 다니면 월세가 달라요?",
            "직장인도 되나요?",
            "회사 다니는 사람도 넣을 수 있어요?",
            "남편이 회사 다니는데 월세 얼마예요?",
            "아들이 직장인이고 저는 쉬어요",
            "회사 다니는 동생이랑 살아요",
            "회사는 다니고 있지 않아요",
            "직장인이고 지금은 무급휴직 중이에요",
            "취준생이고 부모님은 회사 다녀요",
            "둘 다 회사 다니는데 소득은 얼마까지 돼요?",
            "대학 다니는데 보증금 얼마예요?",
            "회사 안 다녀요",
            "내년부터 회사 다녀요",
        ):
            self.assertEqual(incomes(question), [], question)
        self.assertEqual(
            incomes(
                "회사 다녀요. 월 300만 원이요", ("본인", "income", "월 300만 원", "월 300만 원")
            ),
            [("본인", "월 3000000원")],
        )

    def test_rounds_of_two_notices(self):
        def rounds(question, *rows):
            return {
                r["notice"]: r["value"]
                for r in tidy(question, answer(search=rows))[0]["search"]
                if r["field"] == "round"
            }

        def two(a, b):
            return ((1, "category", a[0], a[1]), (2, "category", b[0], b[1]))

        long, mine = ("장기전세주택", "장기전세"), ("미리내집", "미리내집")
        self.assertEqual(
            rounds("장기전세 52차랑 미리내집 7차 중에요", *two(long, mine)), {1: "52차", 2: "7차"}
        )
        self.assertEqual(
            rounds("52차 장기전세랑 7차 미리내집 중에요", *two(mine, long)), {1: "7차", 2: "52차"}
        )  # 말한 차례와 번호가 달라도 가까운 유형을 따른다
        self.assertEqual(
            rounds("미리내집 8차하고 9차 중에요", *two(mine, mine)), {1: "8차", 2: "9차"}
        )
        self.assertEqual(
            rounds("장기전세 52차랑 미리내집 중에요", *two(long, mine)), {}
        )  # 회차가 하나뿐이면 어느 공고의 것인지 넘겨짚지 않는다

        happy = ("행복주택", "행복주택")
        self.assertEqual(
            rounds(
                "행복주택 2차랑 3차 중에 어디가 싸요? 2차가 더 싸죠?",
                *two(happy, happy),
                (1, "round", "2차", "2차"),
            ),
            {1: "2차", 2: "3차"},
        )  # 하나만 뽑았으면 남은 회차를 남은 공고에 준다
        self.assertEqual(
            rounds(
                "행복주택 2차랑 3차 중에 어디가 싸요?",
                *two(happy, happy),
                (1, "round", "3차", "3차"),
            ),
            {1: "3차", 2: "2차"},
        )
        years = tidy(
            "행복주택 2026년 3차랑 2025년 3차 중에요",
            answer(
                search=(
                    *two(happy, happy),
                    (1, "round", "3차", "3차"),
                    (2, "round", "3차", "3차"),
                    (2, "announced", "2026", "2026년"),
                )
            ),
        )[0]["search"]
        self.assertEqual(
            {r["notice"]: r["value"] for r in years if r["field"] == "announced"},
            {1: "2025", 2: "2026"},
        )

    def test_what_is_not_the_round_of_a_notice(self):
        """단지의 이름, 지난 회차의 이야기, 결혼한 때, 빼 달라는 유형, 살고 있는 유형은 찾는 공고가 아니다"""

        def read(said, *rows, **k):
            return {
                r["field"]: r["value"]
                for r in tidy(said, {**answer(search=rows), **k})[0]["search"]
            }

        happy = (1, "category", "행복주택", "행복주택")
        for question, name in (
            ("행복주택 건대프라하임3차 보증금이요", "건대프라하임3차"),
            ("행복주택 하늘사랑채 7차 월세요", "하늘사랑채"),
            ("행복주택 건대프라하임3차 보증금이요", None),
        ):
            self.assertNotIn(
                "round", read(question, happy, *[(1, "complex", name, name)] * bool(name)), question
            )
        for question in (
            "1차 때는 떨어졌는데 행복주택 되나요?",
            "1차 땐 떨어졌어요. 행복주택 되나요?",
            "지난 2차에 떨어졌는데 행복주택 언제 나와요?",
            "하반기에 결혼하는데 행복주택 되나요?",
            "올해 상반기 출산 예정인데 행복주택 되나요?",
            "행복주택 2차는 빼고 알려 주세요",
            "행복주택 51차 공고 말고요",
            "행복주택 1차 재계약 때 소득을 봐요?",
        ):
            self.assertNotIn("round", read(question, happy), question)
        self.assertEqual(
            read("행복주택3차 언제예요?")["round"], "3차"
        )  # 유형에 붙여 쓴 것은 회차다
        for question in (
            "행복주택 빼고 뭐 있어요?",
            "행복주택 외에 뭐 있어요?",
            "지금 행복주택에 살고 있는데 또 넣을 수 있어요?",
            "행복주택도 넣어 놨는데 중복 되나요?",
        ):
            self.assertNotIn("category", read(question), question)

        def later(question, solved):
            return read(question, question=solved)

        self.assertEqual(
            later("그럼 9차는요?", "미리내집 9차 접수는 언제인가요?"), {"round": "9차"}
        )
        self.assertEqual(
            later("서류는 1차로 내고 또 내요?", "청년 매입임대 2차 서류는 몇 번 내나요?"), {}
        )  # LLM이 푼 물음에 없으면 보던 공고를 바꾸지 않는다
        self.assertEqual(
            later("행복주택 사람도 여기 되나요?", "미리내집 9차에 신청할 수 있나요?"), {}
        )
        self.assertEqual(
            read("5/7에 올라온 행복주택이요", happy, (1, "announced", "2026-05-07", "5/7"))[
                "announced"
            ],
            "2026-05-07",
        )

    def test_jeonse_type_is_not_the_long_lease(self):
        """`전세형`은 신혼·신생아 매입임대Ⅱ다. 장기전세를 함께 말했거나 바르게 뽑은 것은 그대로 둔다"""

        def kinds(question, *rows):
            return [
                r["value"]
                for r in tidy(question, answer(search=rows))[0]["search"]
                if r["field"] == "category"
            ]

        two = "신혼·신생아 매입임대Ⅱ"
        self.assertEqual(
            kinds("LH 신혼 전세형 2차 봉천동이요", (1, "category", "신혼희망타운", "신혼 전세형")),
            [two],
        )
        self.assertEqual(
            kinds(
                "신혼 매입임대Ⅰ이랑 전세형이요",
                (1, "category", "신혼·신생아 매입임대Ⅰ", "신혼 매입임대Ⅰ"),
                (2, "category", "장기전세주택", "전세형"),
            ),
            ["신혼·신생아 매입임대Ⅰ", two],
        )
        self.assertEqual(kinds("LH 신혼 전세형 4차 서류요"), [two])
        self.assertEqual(kinds("신혼 매입임대1 서류요"), ["신혼·신생아 매입임대Ⅰ"])
        self.assertEqual(kinds("LH 신혼부부 매입임대 뭐 있어요?"), ["신혼·신생아 매입임대"])
        for question, source in (
            ("장기전세 52차요", "장기전세"),
            ("장기 전세형 주택이요", "장기 전세형 주택"),
            ("장기전세 같은 전세형이요", "전세형"),
        ):
            self.assertEqual(
                kinds(question, (1, "category", "장기전세주택", source)), ["장기전세주택"], question
            )
        for question, *rows in (
            (
                "SH 전세형 52차요",
                (1, "agency", "SH", "SH"),
                (1, "category", "장기전세주택", "전세형"),
            ),
            (
                "SH 신혼부부 전세형 9차요",
                (1, "agency", "SH", "SH"),
                (1, "category", "미리내집", "신혼부부 전세형"),
            ),
            ("월세 없는 전세형 뭐 있어요?", (1, "category", "장기전세주택", "전세형")),
        ):
            self.assertNotIn(
                two, kinds(question, *rows), question
            )  # 장기전세와 미리내집도 전세라 그렇게 부를 수 있다
        solved = tidy(
            "LH 말고 전세형이면 월세는 없죠?",
            answer(search=[(1, "agency", "LH", "LH"), (1, "category", "장기전세주택", "전세형")])
            | {"question": "제52차 장기전세주택은 월세가 없나요?"},
        )[0]["search"]
        self.assertIn("장기전세주택", [r["value"] for r in solved])
        for question in (
            "신혼부부 매입임대 2월에 나와요?",
            "신혼부부 매입임대 1억이면 돼요?",
            "신혼부부 매입임대 2군데 돼요?",
        ):
            self.assertEqual(
                kinds(question), ["신혼·신생아 매입임대"], question
            )  # 숫자는 Ⅰ과 Ⅱ가 아니다
        for question in (
            "신혼부부 전세형으로 보증금 바꿔도 돼요?",
            "청년 신혼부부 매입임대 알려 주세요",
            "전세형으로도 돼요?",
            "월세를 전세형으로 바꾸면 보증금이 얼마예요?",
            "신혼 때 전세 살았는데 돼요?",
        ):
            self.assertEqual(kinds(question), [], question)

    def test_round_of_the_twins(self):
        """늘 함께 나오는 신혼·신생아 매입임대 Ⅰ과 Ⅱ를 `1차 때 둘 다 접수했어요`라고 하면 둘의 회차다. 다른 `N차 때`는 지난 이야기로 보고 버린다"""

        def rounds(question, *rows):
            return [
                (r["notice"], r["value"])
                for r in tidy(question, answer(search=rows))[0]["search"]
                if r["field"] == "round"
            ]

        first, second, happy = (
            (1, "category", "신혼·신생아 매입임대Ⅰ", "매입임대Ⅰ"),
            (2, "category", "신혼·신생아 매입임대Ⅱ", "전세형"),
            (1, "category", "행복주택", "행복주택"),
        )
        both = "1차 때 마음이 급해서 신혼 매입임대Ⅰ이랑 전세형을 둘 다 접수했어요. 그럼 둘 다 떨어지는 건가요?"
        self.assertEqual(rounds(both, first, second), [(1, "1차"), (2, "1차")])
        self.assertEqual(
            rounds(both, first, second, (1, "round", "1차", "1차")), [(1, "1차"), (2, "1차")]
        )
        self.assertEqual(
            rounds("1차 때 행복주택 넣었는데 2차도 넣을 수 있어요?", happy), [(1, "2차")]
        )
        for question in (
            "행복주택 1차 때 안 됐는데 지금 되나요?",
            "1차 때 넣었어요. 이번에도 행복주택 돼요?",
            "시험관 3차 때 아이가 생겼어요. 행복주택 돼요?",
            "상반기 때 결혼했는데 행복주택 돼요?",
            "행복주택 3차 때문에 바빠요",
        ):
            self.assertEqual(rounds(question, happy), [], question)
        for question in (
            "1차 때 신혼 매입임대Ⅰ이랑 전세형 둘 다 접수했는데 떨어졌어요",
            "1차 때 매입임대Ⅰ이랑 전세형 접수했는데 이번에도 돼요?",
            "시험관 1차 때 병원이라 매입임대Ⅰ이랑 전세형 못 넣었어요",
            "1차 때문에 매입임대Ⅰ이랑 전세형 신청했어요",
        ):
            self.assertEqual(rounds(question, first, second), [], question)
        other = (2, "category", "행복주택", "행복주택")
        self.assertEqual(
            rounds(
                "매입임대Ⅰ 1차 때 접수했는데 행복주택이랑 중복 되나요?",
                first,
                (1, "round", "1차", "1차"),
                other,
            ),
            [(1, "1차")],
        )  # 다른 공고에는 채우지 않는다

    def test_kinds_are_read_when_missing(self):
        def kind(question, *rows):
            return [
                r["value"]
                for r in tidy(question, answer(search=rows))[0]["search"]
                if r["field"] == "category"
            ]

        for question, name in (
            ("신혼·신생아 매입임대1 서류요", "신혼·신생아 매입임대Ⅰ"),
            ("신혼신생아 매입임대 2 서류요", "신혼·신생아 매입임대Ⅱ"),
            ("신혼·신생아 매입임대 1차 서류요", "신혼·신생아 매입임대"),
            ("대방 신혼희망타운 행복주택이요", "신혼희망타운"),
            ("52차 장기전세요", "장기전세주택"),
            ("일반주택형 미리내집이요", "일반주택형 미리내집"),
            ("안심주택이요", "청년안심주택"),
        ):
            self.assertEqual(kind(question), [name], question)
        self.assertEqual(kind("행복주택이랑 미리내집 중에요"), [])  # 둘이면 정하지 않는다
        self.assertEqual(
            kind(
                "빌라로 나온 미리내집이요",
                (1, "category", "일반주택형 미리내집", "빌라로 나온 미리내집"),
            ),
            ["일반주택형 미리내집"],
        )

    def test_money_to_pay_is_not_the_assets(self):
        """낼 수 있는 돈은 총자산이 아니다. 재산을 말한 것은 낱말이 없어도 그대로 둔다"""
        for question, source_text in (
            ("보증금이 얼마예요? 5천만 원까지 낼 수 있어요.", "5천만 원까지 낼 수 있어요"),
            ("5천만 원까지는 마련할 수 있어요", "5천만 원"),
            ("예산은 5천만 원이에요", "5천만 원"),
        ):
            self.assertIn("낼 수 있는 돈", problems(question, "assets", "50000000원", source_text))
            self.assertIsNone(problems(question, "deposit_max", "50000000원", source_text))
        for question in (
            "총자산이 5천만 원이에요",
            "이것저것 다 합쳐서 5천만 원쯤 되는데 괜찮아요?",
            "모아 둔 돈이 5천만 원이라 그만큼만 낼 수 있어요",
            "자산은 5천만 원이에요. 월세는 30만 원까지 낼 수 있어요.",
        ):
            self.assertIsNone(problems(question, "assets", "50000000원", "5천만 원"), question)
        for question in (
            "시골 땅이 5천만 원인데 저도 신청서 낼 수 있어요?",
            "오피스텔이 5천만 원이고 차는 없는데 서류 낼 수 있나요?",
            "시골에 5천만 원짜리 땅이 있는데 1순위까지 되나요?",
            "주식이 5천만 원 있는데 신청까지 가능할까요?",
            "부동산이 5천만 원인데 보증금 낼 수 있으면 신청되나요?",
            "전세금이 5천만 원 들어가 있는데 신청서는 낼 수 있어요?",
            "상가가 5천만 원이고 보증금은 3천만 원까지 낼 수 있어요",
        ):  # 그 금액을 낸다는 말이 아니다
            self.assertIsNone(problems(question, "assets", "50000000원", "5천만 원"), question)
        for question in (
            "보증금 5천만 원에 월세 30만 원까지 낼 수 있어요",
            "제가 낼 수 있는 돈은 5천만 원이에요",
            "5천만 원 정도 예산으로 되는 데 있나요?",
            "전세금은 5천만 원까지 낼 수 있어요",
            "보증금으로 5천만 원까지는 가능해요",
        ):
            self.assertIsNotNone(problems(question, "assets", "50000000원", "5천만 원"), question)


class UnderstandTest(unittest.TestCase):
    good, bad = (
        answer(applicant=[("부모", "age", "74세", "74세")]),
        answer(applicant=[("부모", "age", "74세", "일흔넷")]),
    )

    def test_one_call_when_fine(self):
        client = FakeClient(self.good)
        result = understand(client, "어머니가 74세인데 돼요? {age}")
        self.assertEqual(
            (len(client.prompts), result["retried"], result["dropped"], result["input_tokens"]),
            (1, False, [], 10),
        )
        self.assertTrue(client.prompts[0].endswith("## 질문\n어머니가 74세인데 돼요? {age}"))

    def test_retry_once_with_the_reason(self):
        client = FakeClient(self.bad, self.good)
        result = understand(client, "어머니가 74세인데 돼요?")
        self.assertEqual(
            (len(client.prompts), result["retried"], result["dropped"], result["input_tokens"]),
            (2, True, [], 20),
        )
        self.assertIn("source_text가 질문에 없음: 일흔넷", client.prompts[1])
        self.assertEqual(result["first"], self.bad)

    def test_retry_does_not_lose_what_was_right(self):
        """다시 시키면 처음에 맞게 뽑은 것을 빠뜨릴 때가 있다"""
        question = "29살인데 아기가 있어요. SH 강남 집 되나요?"
        first = answer(
            search=[(1, "agency", "SH", "SH"), (1, "region", "강남", "강남")],
            applicant=[("본인", "age", "29세", "29살"), ("자녀", "child_age", "아기", "아기")],
        )
        again = answer(
            search=[(1, "agency", "SH", "SH")], applicant=[("자녀", "age", "29세", "29살")]
        )
        result = understand(FakeClient(first, again), question)
        self.assertEqual(
            [(r["field"], r["value"]) for r in result["search"]],
            [("agency", "SH"), ("region", "강남")],
        )
        self.assertEqual(
            [(r["whose"], r["field"]) for r in result["applicant"]], [("자녀", "age")]
        )  # 누구의 것인지 고쳐 적은 것은 고친 쪽을 따른다

    def test_drop_after_second_failure(self):
        result = understand(FakeClient(self.bad, self.bad), "어머니가 74세인데 돼요?")
        self.assertEqual((result["applicant"], len(result["dropped"])), ([], 1))

    def test_cut_off_answer_is_an_error(self):
        with self.assertRaises(RuntimeError):
            understand(FakeClient(self.good, stop="max_tokens"), "어머니가 74세인데 돼요?")

    def test_family_story_is_given_back(self):
        """가족의 이야기뿐인 말에서 본인의 것으로 뽑힌 값은 그 가족의 것이다. 묻는 사람의 말이 있으면 건드리지 않는다"""

        def whose(question, *rows):
            return [r["whose"] for r in tidy(question, answer(applicant=rows))[0]["applicant"]]

        age, group = ("본인", "age", "24세", "스물넷"), ("본인", "group", "대학생", "대학생")
        self.assertEqual(
            whose("아들이 스물넷이고 대학생인데 신청할 수 있어요?", age, group), ["자녀", "자녀"]
        )
        self.assertEqual(
            whose(
                "우리 엄마가 예순여덟이신데 고령자로 넣을 수 있나요?",
                ("본인", "age", "68세", "예순여덟"),
                ("본인", "group", "고령자", "고령자"),
            ),
            ["부모", "부모"],
        )
        self.assertEqual(
            whose(
                "아내가 월 200만 원 버는데 신혼부부로 되나요?",
                ("본인", "income", "월 200만 원", "월 200만 원"),
                ("본인", "group", "신혼부부", "신혼부부"),
            ),
            ["배우자", "본인"],
        )  # 신혼부부는 부부 둘의 이야기다
        self.assertEqual(
            whose(
                "딸이 스물넷이고 대학생이고 집은 없어요",
                age,
                group,
                ("본인", "housing", "무주택", "집은 없어요"),
            ),
            ["자녀"] * 3,
        )
        young = ("본인", "age", "24세", "스물넷")
        for question, *rows in (  # `저는`을 빼고 한 말이다. 가족이 나왔다고 가족의 것이 아니다
            (
                "부모님이 반대하시는데 스물넷이고 집은 없어요. 되나요?",
                young,
                ("본인", "housing", "무주택", "집은 없어요"),
            ),
            ("엄마가 스물넷에 저를 낳았다고 하는데 지금 스물넷이에요", young),
            (
                "아이가 하나 있고 월 500만 원 벌어요",
                ("본인", "children", "1명", "하나"),
                ("본인", "income", "월 500만 원", "월 500만 원"),
            ),
            (
                "아이가 둘이고 강서구 살아요",
                ("본인", "children", "2명", "둘"),
                ("본인", "residence", "강서구", "강서구"),
            ),
            (
                "아이가 네 살이고 강서구 살아요",
                ("본인", "age", "4세", "네 살"),
                ("본인", "residence", "강서구", "강서구"),
            ),  # 어린아이가 신청하지는 않는다
            ("부모님은 지방에 계시고 저만 스물넷이에요", young),
            ("아버지가 돌아가셔서 혼자 사는데 스물넷이에요", young),
        ):
            self.assertEqual(set(whose(question, *rows)), {"본인"}, question)
        for question in (
            "저는 스물넷이고 대학생이에요. 아들이 하나 있어요",
            "제가 스물넷이고 대학생인데 엄마가 신청해도 돼요?",
            "스물넷 대학생이에요. 엄마가 신청하면요?",
            "아들이 있고 딸이 스물넷 대학생이에요. 엄마가 물어봐요",
        ):
            self.assertEqual(whose(question, age, group), ["본인", "본인"], question)
        self.assertEqual(
            whose("아들이 스물넷이고 대학생이에요", ("자녀", "age", "24세", "스물넷"), group),
            ["자녀", "본인"],
        )  # 이미 가족의 것으로 뽑았으면 그 판단을 따른다

    def test_speaker_is_not_the_parent(self):
        """딸이 신청하는 이야기에서 `저희 부부`는 묻는 사람 부부다. LLM이 딸의 부모로 적은 것을 바로잡는다"""
        rows = [
            ("자녀", "income", "월 1500000원", "한 달에 150만 원"),
            ("부모", "income", "월 9000000원", "저희 부부는 둘이 합쳐 한 달에 900만 원"),
            ("부모", "housing", "유주택", "제 앞으로 아파트가 한 채"),
        ]
        text = "딸은 한 달에 150만 원 받고 저희 부부는 둘이 합쳐 한 달에 900만 원 벌어요. 제 앞으로 아파트가 한 채 있어요."

        def whose(question, who):
            return [
                r["whose"]
                for r in understand(
                    FakeClient(
                        {
                            **answer(applicant=rows),
                            "question": "",
                            "who": who,
                            "about": "same",
                            "picked": [],
                            "more": [],
                            "drop": [],
                        }
                    ),
                    question,
                    memory="없음",
                )["applicant"]
            ]

        self.assertEqual(whose(text, "자녀"), ["자녀", "가구", "본인"])
        self.assertEqual(whose(text, "부모"), ["자녀", "부모", "부모"])
        self.assertEqual(whose(text + " 어머니는 따로 사세요.", "자녀"), ["자녀", "부모", "부모"])

    def test_schema_and_prompt_share_fields(self):
        shape = SETTINGS["output_config"]["format"]["schema"]["properties"]
        self.assertEqual(shape["search"]["items"]["properties"]["field"]["enum"], list(SEARCH))
        for name in (*SEARCH, *APPLICANT):
            self.assertIn(f"- {name}: ", PROMPT)
        self.assertNotIn(
            "anyOf", json.dumps(SETTINGS)
        )  # null을 허용한 필드의 한도(16개)에 걸리지 않는다
        self.assertNotIn("null", json.dumps(SETTINGS))


class ScoreTest(unittest.TestCase):
    item = {
        "id": "x",
        "intent": ["eligibility"],
        "asked": ["일정"],
        "search": [
            [1, "category", "행복주택"],
            [1, "round", "3차"],
            [2, "category", "미리내집"],
            [2, "round", "9차"],
        ],
        "applicant": [["부모", "age", "74세"], ["가구", "children", "1명"]],
        "maybe": [["본인", "marital", "기혼"], [2, "agency", "SH"]],
    }
    search = [
        (5, "category", "미리내집", ""),
        (5, "round", "9차", ""),
        (7, "category", "행복주택", ""),
        (7, "round", "3차", ""),
    ]

    def kinds(self, search, applicant):
        g = grade(
            self.item, answer(asked=["일정", "공급 호수"], search=search, applicant=applicant)
        )
        return [m[0] for m in g["marks"] if m[0] != "맞음"], g

    def test_all_right(self):
        kinds, g = self.kinds(
            self.search + [(5, "agency", "SH", "")],
            [
                ("부모", "age", "74세", ""),
                ("본인", "children", "1명", ""),
                ("가구", "marital", "기혼", ""),
            ],
        )
        self.assertEqual(
            (kinds, g["whole"]), ([], True)
        )  # 공고의 번호와 순서, maybe, 본인과 가구의 차이는 틀림이 아니다

    def test_each_mistake(self):
        family = [("부모", "age", "74세", ""), ("가구", "children", "1명", "")]
        self.assertEqual(self.kinds(self.search[:3], family)[0], ["놓침"])
        self.assertEqual(
            self.kinds(self.search, [("부모", "age", "47세", ""), family[1]])[0], ["값이 틀림"]
        )
        self.assertEqual(
            self.kinds(self.search, [*family, ("본인", "housing", "무주택", "")])[0], ["지어냄"]
        )
        self.assertEqual(
            self.kinds(self.search + [(7, "agency", "SH", "")], family)[0], ["지어냄"]
        )  # maybe는 둘째 공고의 것이다
        swapped = [
            (1, "category", "행복주택", ""),
            (1, "round", "9차", ""),
            (2, "category", "미리내집", ""),
            (2, "round", "3차", ""),
        ]
        self.assertEqual(
            self.kinds(swapped, family)[0], ["값이 틀림", "값이 틀림"]
        )  # 회차가 서로 바뀐 것을 잡는다

    def test_family_value_taken_as_own(self):
        kinds, g = self.kinds(
            self.search, [("본인", "age", "74세", ""), ("본인", "children", "1명", "")]
        )
        self.assertEqual((kinds, len(stolen(self.item, g["marks"]))), (["값이 틀림"], 1))

    def test_gold_uses_known_values(self):
        for item in load_items():
            for part, fields in (("search", SEARCH), ("applicant", APPLICANT)):
                for _, field, values in item[part]:
                    for value in values if isinstance(values, list) else [values]:
                        self.assertIn(field, fields, item["id"])
                        self.assertEqual(normalize(field, value), value, f"{item['id']} {field}")
            for row in item["maybe"]:
                self.assertIn(row[1], SEARCH if isinstance(row[0], int) else APPLICANT, item["id"])


if __name__ == "__main__":
    unittest.main()
