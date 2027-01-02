"""소득·자산 표 찾기, 다시 찾기의 질의, 기록의 작은 시험. 모델도 API도 부르지 않는다: python -m unittest discover -s tests"""

import json
import sys
import tempfile
import time
import unittest
from datetime import date, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "tests")]
from notice_rag import record  # noqa: E402
from notice_rag.conversation import Reply  # noqa: E402
from notice_rag.limits import SHOW, areas_of, kinds_asked, limit_section, ranks_in  # noqa: E402
from notice_rag.lookup import beyond_table  # noqa: E402
from notice_rag.notices import Notice  # noqa: E402
from notice_rag.retry import drop_unsupported, plain_query, search_again  # noqa: E402
from notice_rag.values import unexplained, unsupported  # noqa: E402

NOTICE = Notice("93", "SH", "행복주택", date(2027, 1, 1), frozenset({"행복주택"}), 2027)


def limit(
    doc_id,
    group="",
    kind="소득",
    size="1인",
    raw="4,576,036원 이하",
    ratio="120",
    condition="월평균소득금액",
    page="7",
    **more,
):
    row = dict.fromkeys(
        ("table_id", "purpose", "rank", "children", "dual_income", "value", "unit", "check_reason"),
        "",
    )
    return {
        **row,
        "doc_id": doc_id,
        "page": page,
        "target_group": group,
        "purpose": "신청자격",
        "kind": kind,
        "household_size": size,
        "ratio_pct": ratio,
        "condition_raw": condition,
        "raw": raw,
        "status": "ok",
        **more,
    }


def said(**fields):
    return [{"whose": "본인", "field": k, "value": v} for k, v in fields.items()]


class LimitTest(unittest.TestCase):
    def lines(self, rows, question="소득 얼마까지예요?", applicant=(), **more):
        return limit_section(NOTICE, rows, question, list(applicant), **more).lines

    def test_sizes_are_gathered(self):
        """같은 기준은 가구원 수를 한 줄에 모은다"""
        rows = [
            limit("93", "청년 계층"),
            limit("93", "청년 계층", size="2인", raw="6,452,897원 이하", page="8"),
            limit(
                "93",
                "청년 계층",
                kind="총자산",
                size="",
                ratio="",
                raw="25,100만원",
                condition="총자산가액",
            ),
        ]
        self.assertEqual(
            self.lines(rows),
            [
                "청년 계층 · 소득 120% · 월평균소득금액: 1인 4,576,036원 이하, 2인 6,452,897원 이하 [7, 8쪽]"
            ],
        )
        self.assertEqual(
            self.lines(rows, "총자산은요?"), ["청년 계층 · 총자산 · 총자산가액: 25,100만원 [7쪽]"]
        )

    def test_kind_comes_from_the_words_then_from_what_was_said(self):
        rows = [limit("93"), limit("93", kind="자동차", size="", ratio="", raw="4,542만원")]
        self.assertEqual(len(self.lines(rows, "기준에 걸리나요?", said(car="30000000원"))), 1)
        self.assertIn("4,542만원", self.lines(rows, "차가 있는데 되나요?")[0])
        self.assertIsNone(
            limit_section(NOTICE, rows, "자격검증은 어떻게 해요? 3차인가요?", [])
        )  # `3차`는 자동차가 아니다

    def test_words_that_look_like_a_kind(self):
        """`3 차`, `몇 차`는 자동차가 아니고 `수입차`는 소득이 아니다. 되는지를 물으면 말한 소득도 함께 본다"""
        income = said(income="월 3000000원")
        for question, want in (
            ("행복주택 3 차 언제예요", set()),
            ("다음 차 언제", set()),
            ("청약저축 24회 넣었어요", set()),
            ("주거급여 받아요", set()),
            ("수입차 있어요", {"자동차"}),
            ("외제차 있어도 되나요?", {"자동차"}),
            ("주택청약종합저축 24회", set()),
            ("급여가 얼마 이하", {"소득"}),
        ):
            self.assertEqual(kinds_asked(question, []), want, question)
        self.assertEqual(
            (kinds_asked("차는 없어요. 되나요?", income, True), kinds_asked("총자산은요?", income)),
            ({"소득", "자동차"}, {"총자산"}),
        )
        self.assertEqual(
            [
                ranks_in(q)
                for q in ("2·3순위", "1~3순위", "1순위부터 3순위까지", "3차 2순위", "3차")
            ],
            [{"2", "3"}, {"1", "2", "3"}, {"1", "2", "3"}, {"2"}, set()],
        )

    def test_every_group_is_seen(self):
        """줄이 많으면 대상마다 고르게 남기고, 다 싣지 못한 대상을 적는다"""
        rows = [
            limit("93", group, condition=f"조건 {n}")
            for group in ("대학생", "청년", "고령자")
            for n in range(30)
        ]
        got = limit_section(NOTICE, rows, "소득은?", [])
        self.assertEqual(
            (len(got.lines), {x.split(" ")[0] for x in got.lines}),
            (SHOW, {"대학생", "청년", "고령자"}),
        )
        self.assertIn("다 싣지 못한 대상: 대학생, 청년, 고령자", got.notes[0])

    def test_group_area_rank(self):
        """다른 계층, 다른 넓이, 다른 순위의 줄은 뺀다. 갈리지 않는 줄은 남긴다"""
        rows = [
            limit("93", "청년 계층", raw="1"),
            limit("93", "고령자", raw="2"),
            limit("93", "장기전세", raw="3", condition="60㎡ 이하 (1·2순위)"),
            limit("93", "장기전세", raw="4", condition="60㎡ 초과"),
            limit("93", "공통", raw="5", rank="2순위"),
        ]

        def got(**more):
            return [r[r.index("1인 ") + 3] for r in self.lines(rows, **more)]

        self.assertEqual(got(groups={"청년"}), ["1", "3", "4", "5"])
        self.assertEqual(got(groups={"청년"}, areas=[59.98]), ["1", "3", "5"])
        self.assertEqual(got(areas=[84]), ["1", "2", "4", "5"])
        self.assertEqual(got(question="3순위 소득은?"), ["1", "2", "3", "4"])
        self.assertEqual(got(groups={"산업단지 근로자"}), ["3", "4", "5"])
        self.assertEqual(
            [r.split(":")[0] for r in self.lines(rows[1:2], groups={"청년"})],
            ["고령자 · 소득 120% · 월평균소득금액"],
        )  # 하나도 맞지 않으면 거르지 않는다

    def test_household_size(self):
        """세대원인 청년은 1인의 기준을 쓴다. 표에 없는 가구원 수면 그렇다고 적는다"""
        rows = [limit("93", size=s, raw=s) for s in ("1인", "2인", "3인", "4인 이상")]
        self.assertIn(
            "1인 1인, 3인 3인 [", self.lines(rows, applicant=said(household_size="3명"))[0]
        )
        self.assertIn(
            "1인 1인, 4인 이상 4인 이상 [",
            self.lines(rows, applicant=said(household_size="6명"))[0],
        )
        got = limit_section(NOTICE, rows[:3], "소득은?", said(household_size="6명"))
        self.assertIn("6인 가구의 줄이 없다", got.notes[0])
        self.assertIn("3인 3인", got.lines[0])
        got = limit_section(
            NOTICE,
            [*rows[:3], limit("93", kind="소득 비율", size="3인 이상", raw="100%")],
            "소득은?",
            said(household_size="6명"),
        )
        self.assertEqual(
            (len(got.lines), "소득의 표에 6인" in got.notes[0]), (2, True)
        )  # 비율 줄의 `3인 이상`이 금액 줄을 가리지 않는다

    def test_unsure_rows_are_not_used(self):
        got = limit_section(NOTICE, [limit("93", status="확인 필요")], "소득은?", [])
        self.assertEqual(
            (got.lines, "1개는 쓰지 않았다" in got.notes[0], bool(got.why)), ([], True, True)
        )
        self.assertIn("기준이 없다는 뜻은 아니다", limit_section(NOTICE, [], "소득은?", []).why)

    def test_areas(self):
        homes = [{"housing_type": "59A", "area_m2": "59.97"}]
        self.assertEqual(
            (
                areas_of([{"field": "housing_type", "value": "59A형"}], homes),
                areas_of([{"field": "housing_type", "value": "84㎡"}], homes),
                areas_of([], homes),
            ),
            ([59.97], [84.0], []),
        )


class RetryTest(unittest.TestCase):
    def test_words_of_the_notice(self):
        got = plain_query("월세 말고 직접 가서 내는 서류요", ["신청 방법"])
        for word in ("월임대료", "방문접수", "제출서류", "신청방법"):
            self.assertIn(word, got.split())
        self.assertNotIn("자동차가액", plain_query("SH 행복주택 3차 언제예요?", ["일정"]))
        self.assertEqual(len(got.split()), len(set(got.split())))
        for said, word, there in (
            ("신생아 몫으로 따로 떼어 둔 게 몇 호예요?", "제출서류", False),
            ("등본은 어디서 떼요?", "제출서류", True),
            ("등본은 미리 떼어 놓아도 돼요?", "제출서류", True),
            ("등본을 떼어 둔 게 있어요", "제출서류", True),
            ("아파트를 2023년에 팔았는데 돼요?", "소유", True),
            ("둘 다 집을 가진 적이 없어요", "소유", True),
            ("월세를 내고 살아요", "소유", False),
            ("지하철역까지 몇 분이에요?", "소재지", True),
            ("버스 타기 좋아요?", "소재지", True),
            ("주변 시세의 몇 %예요?", "소재지", False),
            ("서울 지역에서 살아요", "소재지", False),
            ("서울 전역에서 뽑아요?", "소재지", False),
            ("근처 아파트 시세요", "소재지", False),
            ("아파트 게시판 말고 어디서 봐요?", "소유", False),
            ("공고 내역까지 봤어요", "소재지", False),
            ("보증금은 대출로 내려고요", "금융권", True),
            ("서류 내라고 뽑힌 사람 명단은 언제 나와요?", "서류심사대상자", True),
            ("동의서를 부치면 되나요?", "등기우편", True),
            ("신청 결과를 문자로 보내 주나요?", "등기우편", False),
            ("계약 전에 집 문을 열어 놓고 보여 준다면서요?", "주택개방", True),
            ("집을 직접 보고 싶어요", "주택개방", True),
            ("방 좀 구경할 수 있어요?", "주택개방", True),
            ("신혼부부로 보고 있어요", "주택개방", False),
            ("행복주택을 알아보고 있어요", "주택개방", False),
            ("집 두 개를 보고 비교 중이에요", "주택개방", False),
        ):
            self.assertEqual(word in plain_query(said).split(), there, said)

    def test_shown_chunks_are_left_out(self):
        class Fake:
            def search(self, query, k, doc_ids=None, method="hybrid"):
                return [
                    (1 / n, {"chunk_id": f"{doc_ids[0]}-{n}", "doc_id": doc_ids[0]})
                    for n in (range(1, 9) if method == "hybrid" else range(8, 0, -1))
                ]

        got = [
            c["chunk_id"]
            for _, c in search_again(Fake(), "질문", "질의", ["01", "02"], {"01-1", "02-1"}, 4)
        ]
        self.assertEqual(
            (len(got), {g[:2] for g in got[:2]}, {"01-1", "02-1"} & set(got)),
            (4, {"01", "02"}, set()),
        )

    def test_drop_sentences(self):
        """값이 든 문장만 빼고, 날짜의 점에서 문장을 자르지 않는다"""
        got, cut = drop_unsupported(
            "보증금은 1,000만 원입니다. 월세는 33만 원입니다.\n\n- 접수는 2027. 1. 12.(화)입니다.",
            ["1,000만 원, 2027년 1월 12일"],
        )
        self.assertEqual(
            (cut, "2027. 1. 12.(화)입니다." in got, "1,000만 원" in got, "33만" in got),
            (["월세는 33만 원입니다."], True, True, False),
        )

    def test_shown_sums(self):
        """셈이 드러난 값은 근거에 있는 것으로 본다. 관계없는 값은 아니다"""
        text = "아버지 480만 원 + 어머니 200만 원 + 본인 110만 원 = 790만 원이고, 기준 7,626,973원을 273,027원 넘습니다. 100%의 90%는"
        sources = ["480만 원 200만 원 110만 원 7,626,973원 100% 90%"]
        self.assertEqual(
            (unsupported(text, sources), unexplained(text, sources)),
            (["790만 원", "273,027원"], []),
        )
        self.assertEqual(unexplained("480만 원입니다. 512만 원입니다.", sources), ["512만 원"])
        self.assertEqual(
            unexplained("100%에 20%p를 더한 120%와 77%입니다.", ["100%, 20%"]), ["77%"]
        )

    def test_rent_for_a_changed_deposit(self):
        """보증금을 바꿀 때 달라지는 월세. `금액 × 비율 ÷ 12`를 적고 값이 맞을 때만 셈으로 본다"""
        sources = [
            "감액분 × 3.5% ÷ 12개월. 예: 300만원이면 8,750원",
            "1,200만원 낮추면 월세가 얼마나 더 붙어요?",
        ]
        self.assertEqual(
            unexplained(
                "35,000원 더 붙습니다.\n1,200만원 × 3.5% ÷ 12개월 = 35,000원입니다.", sources
            ),
            [],
        )
        self.assertEqual(
            unexplained("1,200만원 × 3.5% ÷ 12개월 = 36,000원입니다.", sources), ["36,000원"]
        )
        self.assertEqual(
            unexplained("1,200만원 × 4.5% ÷ 12개월 = 45,000원입니다.", sources),
            ["45,000원", "4.5%"],
        )  # 비율도 근거에 있어야 한다
        self.assertEqual(
            unexplained("35,000원 더 붙습니다.", sources), ["35,000원"]
        )  # 셈을 적지 않았다
        sources = [
            "보증금 30,000,000원, 월임대료 250,000원. 높일 때 6%, 낮출 때 3.5%, 최대 20,000,000원",
            "1,000만 원 더 내면 얼마나 줄어요?",
        ]
        self.assertEqual(
            unexplained(
                "1,000만 원 × 6% ÷ 12 = 월 50,000원이 줄어 월세는 200,000원입니다. 원래 250,000원입니다.",
                sources,
            ),
            [],
        )
        for text, wrong in (
            (
                "최대 20,000,000원까지 됩니다. 1,000만 원 × 6% ÷ 12 = 월 100,000원이 줄어듭니다.",
                "100,000원",
            ),  # 다른 금액으로 셈한 값
            (
                "1,000만 원 × 3.5% ÷ 12 = 월 50,000원 늘고, 높일 때는 6%입니다.",
                "50,000원",
            ),  # 다른 비율로 셈한 값
            (
                "월임대료 150,000원이며, 보증금 30,000,000원을 바꿀 때는 금액 × 6% ÷ 12로 셈합니다.",
                "150,000원",
            ),  # 식의 답이 아닌 값
            ("보증금 30,000,000원, 전환율 6% / 12월 5일 접수, 월임대료 150,000원", "150,000원"),
        ):
            self.assertIn(wrong, unexplained(text, sources), text)

    def test_only_the_wrong_sentence_goes(self):
        """글자가 겹치는 맞는 값은 남긴다. `120%` 속의 `20%`, `1,700만` 속의 `700만`"""
        for right, wrong in (
            ("120%", "20%"),
            ("1,700만 원", "700만 원"),
            ("11월 11일", "1월 11일"),
        ):
            self.assertEqual(
                drop_unsupported(f"{right}입니다. {wrong}입니다.", [right]),
                (f"{right}입니다.", [f"{wrong}입니다."]),
            )

    def test_ranges_and_bare_amounts(self):
        """범위의 두 끝, `원`이 없는 금액, 따옴표 없는 두 자리 연도까지 견준다"""
        for answer, source in (
            ("9,900만~1,000만 원", "1,000만 원"),
            ("35~50%", "50%"),
            ("1월 12~20일", "1월 12일"),
            ("5,500만입니다", "1만 원"),
            ("55,000,000입니다", "1"),
            ("35프로입니다", "30%"),
        ):
            self.assertEqual(len(unsupported(answer, [source])), 1, answer)
        for answer, source in (
            ("30%에서 50%", "시세의 30~50%"),
            ("2026년 9월 28일", "26.9.28."),
            ("1월 4일", "27.01.04.(월)"),
            ("1월 11일부터 1월 13일", "2027년 1월 11~13일"),
            ("1월 14일", "2027.1.12.~1.14."),
            ("100~200만 원", "100만 원, 200만 원"),
            ("전용 60~85㎡, 만 19~39세, 3만 충족하면, 1.2.3 절", "없음"),
            ("보증금은 1,000\n원하시는 집", "없음"),
        ):
            self.assertEqual(unsupported(answer, [source]), [], answer)

    def test_sum_of_bare_amounts(self):
        """`480만 + 200만 + 110만 = 790만 원`처럼 원을 빼고 적은 셈도 셈이다"""
        told = ["아버지가 480만 원, 어머니가 200만 원, 제가 110만 원 벌어요. 7,626,973원"]
        for text in (
            "합산: 아버지 480만 + 어머니 200만 + 본인 110만 = 790만 원.\n기준 7,626,973원인데 790만 원(7,900,000원)은 이를 넘습니다.",
            "- 합산: 4,800,000 + 2,000,000 + 1,100,000 = 7,900,000원",
        ):
            self.assertEqual(unexplained(text, told), [], text)
        self.assertEqual(unexplained("합산: 480만 + 200만 = 700만 원", told), ["700만 원"])

    def test_sums_over_lines(self):
        """줄을 나눠 적은 합계, 바로 앞에 이어 적은 값의 합, 같은 줄의 비율을 곱한 값도 셈이다"""
        told = ["300만 원 200만 원 1,000만 원 10% 7,626,973원 790만 원"]
        for text in (
            "- 본인: 월 300만 원\n- 배우자: 월 200만 원\n- 합계: 월 500만 원",
            "본인 300만 원, 배우자 200만 원이라 월 500만 원입니다",
            "보증금은 1,000만 원이고 계약금은 10%인 100만 원입니다",
            "790만 원이면 7,626,973원보다 273,027원 많습니다",
        ):
            self.assertEqual(unexplained(text, told), [], text)
        for text, wrong in (
            ("**맞벌이는 120%**, 그 밖에는 100%이고 재계약 할증은 20%입니다", "20%"),
            ("강남 단지 1,000만 원, 마포 3,000만 원, 관리비 2,000만 원", "2,000만 원"),
            ("총자산은 1,000만 원 초과이고 3,000만 원 이하, 관리비는 2,000만 원", "2,000만 원"),
        ):
            self.assertEqual(unexplained(text, ["120% 100% 1,000만 원 3,000만 원"]), [wrong], text)

    def test_worked_out_in_other_words(self):
        """차이를 다른 말로 적거나, 결론부터 적거나, 줄을 나누거나, 달로 나눈 것도 셈이다"""
        told = [
            "1,000만 원 3,000만 원 110만 원 480만 원 200만 원 7,626,973원 3,600만 원 20만 원 10% 90% 100% 120%"
        ]
        for text in (
            "3차는 1,000만 원으로 2차 3,000만 원보다 2,000만 원 저렴합니다",
            "2,000만 원 더 내야 합니다. 1,000만 원에서 3,000만 원이 됩니다",
            "3,000만 원에서 1,000만 원을 쓰면 2,000만 원 남았습니다",
            "맞벌이는 120%로 100%보다 20% 높습니다",
            "합치면 월 790만 원입니다(본인 110만 원, 아버지 480만 원, 어머니 200만 원)",
            "합산 소득은 월 790만 원입니다.\n- 본인 110만 원\n- 아버지 480만 원\n- 어머니 200만 원",
            "- 본인 110만 원\n- 아버지 480만 원\n- 어머니 200만 원\n기준은 7,626,973원이고 합계는 790만 원입니다",
            "보증금은 1,000만 원입니다.\n- 계약금(10%): 100만 원\n- 잔금(90%): 900만 원",
            "연봉 3,600만 원이면 월 300만 원입니다",
            "20만 원 × 12개월 = 240만 원입니다",
        ):
            self.assertEqual(unexplained(text, told), [], text)
        self.assertEqual(
            unexplained(
                "보증금은 1,000만 원과 3,000만 원입니다. 총자산이 2,000만 원을 넘으면 신청할 수 없습니다",
                told,
            ),
            ["2,000만 원"],
        )

    def test_worked_out_from_the_said(self):
        """사용자가 말한 금액은 답에 되풀이하지 않아도 셈의 재료가 된다. 근거에만 있는 금액과, 셈의 말이 없는 값은 그대로 막는다"""
        said, sources = (
            ["저 300만 원, 남편 250만 원"],
            ["저 300만 원, 남편 250만 원", "기준 600만 원, 관리비 50만 원"],
        )
        self.assertEqual(
            unexplained(
                "두 분이 합쳐 월 550만 원이라 기준 600만 원까지 50만 원 여유가 있습니다",
                sources[:1] + ["기준 600만 원"],
                said,
            ),
            [],
        )
        self.assertEqual(
            unexplained("두 분이 합쳐 월 550만 원입니다", sources), ["550만 원"]
        )  # 누구의 말인지 주지 않으면 전처럼 막는다
        self.assertEqual(unexplained("두 분이 합쳐 월 540만 원입니다", sources, said), ["540만 원"])
        self.assertEqual(
            unexplained("두 분의 소득은 월 550만 원으로 봅니다", sources, said), ["550만 원"]
        )  # 셈의 말이 없다
        self.assertEqual(
            unexplained("기준과 관리비를 합치면 650만 원입니다", sources, said), ["650만 원"]
        )  # 근거에만 있는 값
        ask, rates = (
            "보증금이 5천만 원이면 계약금 10%는 얼마예요?",
            ["계약금: 임대보증금의 10%, 잔금: 임대보증금의 90%"],
        )
        for text in (
            "계약금 10%는 500만 원입니다",
            "계약금은 10%인 500만 원이고 나머지 90%인 4,500만 원은 입주할 때 냅니다",
            "계약금 10%(500만 원), 잔금 90%(4,500만 원)입니다",
            "계약금(10%): 500만 원",
            "10%에 해당하는 500만 원을 냅니다",
        ):
            self.assertEqual(unexplained(text, [*rates, ask], [ask]), [], text)
        for text, wrong in (
            ("계약금 10%는 400만 원입니다", "400만 원"),
            ("계약금은 500만 원입니다", "500만 원"),
            ("계약금 10%는 4,500만 원입니다", "4,500만 원"),
            ("계약금 20%는 1,000만 원입니다", "20%"),
        ):
            self.assertIn(wrong, unexplained(text, [*rates, ask], [ask]), text)
        both = [
            "저는 월 300만 원, 남편은 월 250만 원 벌어요"
        ]  # 사용자의 금액으로 셈한 값을 공고의 기준이라고 적은 것은 막는다
        for text, wrong in (
            ("합산 소득 기준은 월 550만 원 이하입니다", ["550만 원"]),
            ("소득 기준은 1년에 3,600만 원 이하입니다", ["3,600만 원"]),
            ("한도는 두 소득의 차이인 50만 원 이내입니다", ["50만 원"]),
            ("합산 월 550만 원은 기준인 600만 원 이하입니다", []),
            ("기준은 월 600만 원 이하이고, 합산하면 월 550만 원 이하의 구간입니다", []),
            ("기준은 표에 있습니다. 합치면 월 550만 원 이하인지 봅니다", []),
        ):
            self.assertEqual(unexplained(text, ["기준 600만 원", *both], both), wrong, text)
        self.assertEqual(
            unexplained(
                "계약금은 보증금의 10%인 100만 원, 나머지 900만 원은 잔금입니다",
                ["보증금 1,000만 원의 10%"],
                ["보증금 1,000만 원의 10%"],
            ),
            [],
        )
        self.assertEqual(
            unexplained(
                "보증금은 1,000만 원이고 계약금은 100만 원, 관리비는 900만 원입니다",
                ["1,000만 원, 100만 원"],
                ["1,000만 원"],
            ),
            ["900만 원"],
        )

    def test_days_after_a_date(self):
        """`1월 11일부터 3일간`의 3일은 날짜가 아니다. `3억 4,500만`의 4,500만도 따로 읽지 않는다"""
        for answer, source in (
            ("1월 11일부터 3일간", "1월 11일"),
            ("3월 2일부터 30일 이내", "3월 2일"),
            ("3억 4,500만 이하", "34,500만원"),
            ("2억 5,000만~3억 원", "25,000만원, 3억 원"),
            ("5천~8천만 원", "5천만 원, 8천만 원"),
            ("4월 10일(금), 13일(월), 14일(화)", "2026.04.10.(금) ~ 04.14.(화)"),
        ):
            self.assertEqual(unsupported(answer, [source]), [], answer)
        for answer, source in (
            ("1월 11~20일", "1월 11일"),
            ("9,900만~1억 원", "1억 원"),
            ("990,000입니다", "1"),
        ):
            self.assertEqual(len(unsupported(answer, [source])), 1, answer)

    def test_phone_numbers(self):
        """근거에 없는 전화번호도 막는다"""
        self.assertEqual(
            unsupported(
                "1600-1004나 02-3410-7114로 물어보세요. 2026-0901 공고", ["문의 1600-1004"]
            ),
            ["02-3410-7114"],
        )
        self.assertEqual(
            drop_unsupported("공고에 없습니다. 1661-7700에 물어보세요.", ["없음"]),
            ("공고에 없습니다.", ["1661-7700에 물어보세요."]),
        )
        self.assertEqual(
            (
                unsupported("02-2086-9800입니다", ["(02)2086-9800"]),
                unsupported("02)9999-9999입니다", ["(02)2086-9800"]),
            ),
            ([], ["02)9999-9999"]),
        )

    def test_phone_numbers_without_a_dash(self):
        """전화라고 적은 것은 네 자리 번호나 붙임표 없는 번호도 견준다. 전화 뒤에 오는 다른 수는 번호가 아니다"""
        told = ["문의 SH 콜센터 1600 -3456, 국번 없이 110"]
        for answer, wrong in (
            ("SH 고객만족센터(1234)나 구청에 문의하세요", "1234"),
            ("1234번으로 문의하세요", "1234"),
            ("콜센터는 1600 9999입니다", "1600 9999"),
            ("대표번호: 16009999", "16009999"),
            ("☎ 02 123 4567", "02 123 4567"),
            ("국번 없이 120", "120"),
            ("콜센터(3456)", "3456"),
        ):
            self.assertEqual(unsupported(answer, told), [wrong], answer)
        for answer in (
            "콜센터(1600-3456)",
            "콜센터 16003456",
            "콜센터는 1600 3456입니다",
            "국번 없이 110번",
            "전화 100% 상담",
            "전화 상담은 콜센터 2층",
            "ARS 1600-3456",
            "전화 2027년 1월",
            "고객센터 101동 102호",
            "전화 300명",
            "연락처 2개",
            "전화 09:00~18:00",
        ):
            self.assertEqual([v for v in unsupported(answer, told) if "%" not in v], [], answer)
        for answer in (
            "SH 콜센터(1600–3456)로 문의하세요",
            "1600 - 3456으로 문의하세요",
            "전화(031)250-8380",
            "전화: 031) 250-8380",
            "전화 070 5029-3409",
            "공급부(1600-3456)나 담당자(031-250-8380)에게 문의하세요",
        ):  # 꼴만 다른 맞는 번호
            self.assertEqual(
                unsupported(answer, [*told, "031-250-8380, 070-5029-3409"]), [], answer
            )
        for answer in (
            "고객센터 250m 앞",
            "콜센터 130석",
            "전화는 120초 이내",
            "전화 2026학년도",
            "선릉로 615로 문의하세요",
            "연도(2026)를 확인하고 문의하세요",
            "2026년 공고에 문의",
        ):
            self.assertEqual(unsupported(answer, told), [], answer)
        for answer in (
            "강남 주거안심종합센터(1234)에 문의하세요",
            "매입주택공급부(1234)로 문의하세요",
            "담당자(1234)에게 확인하세요",
            "유선(1234)으로 확인하세요",
            "임대문의(1234)",
            "1234번에 문의",
        ):
            self.assertEqual(unsupported(answer, told), ["1234"], answer)
        self.assertEqual(
            unsupported("콜센터(1234)에 문의하세요", ["| 콜센터 | 평일 | 1234 |"]), []
        )  # 근거에서는 낱말과 떨어져 있어도 된다
        self.assertEqual(
            drop_unsupported("답은 없습니다. 고객센터(1234)에 문의하세요.", told),
            ("답은 없습니다.", ["고객센터(1234)에 문의하세요."]),
        )

    def test_amounts_ten_times_off(self):
        """단위가 붙은 숫자는 그 단위로만 읽는다. 단위가 없는 표의 숫자는 원과 천원으로, 열 이름에 `(만원)`이 있는 글에서는 원과 만원으로 읽는다"""
        rule = [
            "총 자산가액 합산기준 34,500만원 이하이고 자동차가액이 4,542만원 이하일 것. 공급 1,609세대, 보증금 1,000~2,000만원"
        ]
        for answer in (
            "3,450만원",
            "34억 5,000만 원",
            "454.2만원",
            "4억 5,420만 원",
            "160만 9천원",
            "100만 원",
        ):
            self.assertEqual(len(unsupported(answer, rule)), 1, answer)
        for answer in (
            "34,500만원",
            "3억 4,500만 원",
            "345,000,000원",
            "4,542만 원",
            "45,420,000원",
            "1,000만 원",
        ):
            self.assertEqual(unsupported(answer, rule), [], answer)
        row, man = "| 강남 | 84,960 | 339,000 |", "| 종로 | 49,640 | 451,200 |"
        for answer, source, wrong in (
            ("8,496만 원", [row], []),
            ("339,000원", [row], []),
            ("84,960만 원", [row], ["84,960만 원"]),
            ("4억 9,640만 원", [man], ["4억 9,640만 원"]),
            ("4억 9,640만 원", ["| 구 | 임대보증금 (만원) | 월임대료 (원) |\n" + man], []),
            ("4,964만 원", ["| 구 | 임대보증금 (만원) | 월임대료 (원) |\n" + man], ["4,964만 원"]),
            ("8억 4,960만 원", ["| 구 | 임대보증금 (만원) |\n" + man, row], ["8억 4,960만 원"]),
            ("**84,960**만원", [row], ["84,960만원"]),
            ("월 339,000원", ["보증금 84,960, 월세 339,000\n원룸"], []),
            ("8,496만 원", ["보증금 84,960\n가구원 수"], []),
            ("5,000만 원", ["보증금 5,000에 월세 30이면 어때요?"], []),
            ("49,640만 원", ["(단위 : 만원)\n" + man], []),
        ):
            self.assertEqual(unsupported(answer, source), wrong, answer)

    def test_amounts_a_thousand_times_off(self):
        """표의 숫자는 그 열 이름에 적힌 단위로만 읽는다. 천원 열의 `84,960`은 84,960원이 아니다"""
        head, row = (
            "| 단지 | 임대보증금(천원) 계 | 계약금 | 월임대료 (원) |\n|---|---|---|---|\n",
            "| 강남 | 84,960 | 16,992 | 339,000 |",
        )
        for answer in ("84,960원", "3억 3,900만 원", "339,000천원", "8만 4,960원"):
            self.assertEqual(len(unsupported(answer, [head + row])), 1, answer)
        for answer in (
            "8,496만 원",
            "84,960천원",
            "339,000원",
            "33만 9천 원",
            "1,699만 2천 원",
            "16,992원",
        ):  # 계약금 열은 단위가 없어 원과 천원으로 모두 읽는다
            self.assertEqual(unsupported(answer, [head + row]), [], answer)
        self.assertEqual(
            unsupported("84,960원", [head + row, "| 강남 | 84,960 |"]), []
        )  # 단위를 알 수 없는 글에도 있으면 막지 않는다

    def test_big_amounts_and_units_in_the_answer(self):
        """10억 원이 넘는 전세금은 쉼표가 둘이라 `원`이 없어도 금액으로 읽혔다. 답에 `(천원)`이라고 밝히고 숫자만 적은 것은 맞는 답이다"""
        rows = [
            "| 단지 | 전세금액(천원) 계 | 계약금 (천원) |\n|---|---|---|\n| 반포 | 1,170,000 | 117,000 |",
            "1,609,000~2,000,000원",
        ]
        for answer in (
            "1,170,000원입니다",
            "117만 원입니다",
            "전세금은 1,170,000입니다",
            "전세금(만원)은 1,170,000입니다",
        ):
            self.assertEqual(len(unsupported(answer, rows)), 1, answer)
        for answer in (
            "11억 7,000만 원",
            "1,170,000천원",
            "계약금(천원)은 117,000입니다",
            "단위: 천원\n- 전세금 1,170,000",
            "| 단지 | 전세금(천원) |\n|---|---|\n| 반포 | 1,170,000 |",
            "1,609,000원",
        ):
            self.assertEqual(unsupported(answer, rows), [], answer)

    def test_long_lines_stay_fast(self):
        """빈칸이나 칸이 아주 많은 글이 들어와도 오래 걸리지 않는다"""
        start = time.perf_counter()
        for text in ("| (단위" + " " * 3000 + "x | 1,000 |", "| a " * 20000 + "| 1,000 |"):
            unsupported("1,000원", [text])
        self.assertLess(time.perf_counter() - start, 2)

    def test_unit_of_a_cut_row(self):
        """글 수로 자른 표. 앞이 잘린 줄은 뒤에서, 뒤가 잘린 줄은 앞에서 열을 맞춘다. 어느 쪽인지 모르면 모든 단위로 읽는다"""
        head, row = (
            "| 단지 | 보증금(천원) | 월세(원) |\n|---|---|---|\n",
            "| 강남 | 84,960 | 339,000 |",
        )
        both = ("84,960원", "8,496만 원", "339,000원", "3억 3,900만 원")
        for text, known in (
            (head + row + "\n 84,960 | 339,000 |", both[1:3]),
            (head + row + "\n| 84,960 | 339,000 |", both[1:3]),
            (head + "84,960 | 339,000 |\n| 마포 | 70,000 | 100,000 |", both[1:3]),
            (head + "| 강남 | 84,960 |", both[1:2]),
            (head + "| 강남 | 84,960 | 339,0", both[1:2]),
            (head + "강남 | 84,960 | 339,000 |", both[1:3]),
            (head + "증금(천원) | 월세(원) |\n|---|---|---|\n" + row, both[1:3]),
            (head + "|---|---|---|\n" + row, both[1:3]),
            (head + "|---|---|\n" + row, both[1:3]),
            (head + "| 강남 | 84,960 |\n| 84,960 | 339,000 |", both),
            ("| 84,960 | 339,000 |", both),
            (head + "※ 안내\n" + row, both),
            (head + "| 강남 | 84,960 | 339,000 | 덤 |", both),
        ):
            self.assertEqual([a for a in both if not unsupported(a, [text])], list(known), text)

    def test_unit_written_in_the_row(self):
        """열이 아니라 줄의 앞 칸에 단위를 적은 표(`월평균소득(원)`)도 그 단위로 읽는다. 둘 이상이면 고르지 않는다"""
        head = "| 구분 | 1인 | 2인 |\n|---|---|---|\n"
        self.assertEqual(
            unsupported(
                "34억 원, 3,400,000원, 84,960천원, 84,960원",
                [head + "| 월평균소득(원) | 3,400,000 | 84,960 |"],
            ),
            ["34억 원", "84,960천원"],
        )
        self.assertEqual(
            unsupported("84,960천원, 84,960원", [head + "| 보증금(천원), 월세(원) | 84,960 | 1 |"]),
            [],
        )

    def test_coincidence_is_not_a_sum(self):
        """셈을 적지 않은 값은 두 값의 차이와 우연히 같아도 막는다"""
        self.assertEqual(
            unexplained("100% 또는 120%이고 할증은 20%입니다.", ["100% 120%"]), ["20%"]
        )
        self.assertEqual(
            unexplained(
                "보증금은 1,000만 원입니다. 관리비는 500만 원입니다.", ["1,000만 원, 1,500만 원"]
            ),
            ["500만 원"],
        )

    def test_beyond_table(self):
        self.assertEqual(
            [
                beyond_table(q)
                for q in (
                    "시중 시세의 몇 %예요?",
                    "보증금 얼마예요?",
                    "보증금이랑 관리비는요?",
                    "3차 언제예요?",
                )
            ],
            [(True, False), (False, True), (True, True), (False, False)],
        )
        for question, want in (
            ("할증비율은 얼마예요?", (True, False)),
            ("관리비는 한 달에 얼마예요?", (True, False)),
            ("임대조건이랑 할증비율 알려줘", (True, True)),
            ("얼마인지 확인하고 싶어요", (False, True)),
            ("전세 얼마고 대출도 되나요?", (True, True)),
            ("청년이자 대학생이고 본인하고 부모님이요", (False, False)),
        ):
            self.assertEqual(beyond_table(question), want, question)
        for question, want in (
            ("어디가 더 오래 살 수 있어요?", True),
            ("거주 기간이 몇 년이에요?", True),
            ("월세를 보증금으로 돌릴 수 있어요?", True),
            ("2026년 3차는 언제예요?", False),
            ("몇 년도 공고예요?", False),
        ):
            self.assertEqual(
                beyond_table(question)[0], want, question
            )  # 거주 기간과 전환 비율은 표에 없어 글에서 찾는다


class RecordTest(unittest.TestCase):
    def reply(self):
        conditions = {
            "asked": ["소득·자산 기준과 계산"],
            "search": [
                {"notice": 1, "field": "region", "value": "강남구"},
                {"notice": 1, "field": "deposit_max", "value": "50000000원"},
            ],
            "applicant": [
                {"whose": "본인", "field": "age", "value": "29세"},
                {"whose": "부모", "field": "income", "value": "월 4800000원"},
            ],
        }
        answer = {"status": "answered", "input_tokens": 10, "output_tokens": 2}
        log = {
            "heard": {"input_tokens": 5, "output_tokens": 1},
            "question": "29세가 신청할 수 있나요?",
            "conditions": conditions,
            "intent": "eligibility",
            "seconds": {"understand": 3.123},
            "answers": [answer, answer],
            "retry": {
                "why": ["근거에 없다고 한 것: 월 4800000원 기준"],
                "query": "월 4800000원 기준",
                "look_for": "",
                "first": [],
                "found": ["93-S3-1"],
                "taken": True,
            },
            "evidence": [{"doc_id": "93", "pages": [1], "table": ""}],
            "blocked": ["480만 원"],
        }
        return Reply(
            "answer",
            "480만 원이면 됩니다.",
            {},
            ["93"],
            sources=[{"doc_id": "93", "name": "이름", "pages": [1]}],
            log=log,
        )

    def test_demo_record_hides_the_person(self):
        """시연 때는 나이, 소득, 예산, 물음과 답의 글이 한 글자도 남지 않는다. 판단과 근거, 시간은 남는다"""
        line = record.line_of(
            "저는 29살이고 아버지는 한 달 480만 원 버세요", self.reply(), at=datetime(2027, 1, 1)
        )
        text = json.dumps(line, ensure_ascii=False)
        for secret in ("29", "480", "4800000", "50000000", "아버지는", "됩니다"):
            self.assertNotIn(secret, text)
        self.assertEqual(
            (
                line["action"],
                line["retry"]["why"],
                line["retry"]["found"],
                line["seconds"],
                line["tokens"],
            ),
            (
                "answer",
                ["근거에 없다고 한 것"],
                ["93-S3-1"],
                {"understand": 3.12},
                {"input": 25, "output": 5},
            ),
        )
        self.assertEqual(
            line["applicant"],
            [
                {"whose": "본인", "field": "age", "value": "가림"},
                {"whose": "부모", "field": "income", "value": "가림"},
            ],
        )
        self.assertIn("강남구", text)

    def test_raw_record_and_place(self):
        with tempfile.TemporaryDirectory() as folder:
            path = record.write(folder, "저는 29살이에요", self.reply(), raw=True)
            record.write(folder, "저는 29살이에요", self.reply())
            rows = [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines()]
        self.assertEqual(
            (rows[0]["question"], rows[0]["answer"], "answer" in rows[1]),
            ("저는 29살이에요", "480만 원이면 됩니다.", False),
        )
        with self.assertRaises(ValueError):
            record.write(ROOT / "results", "말", self.reply())

    def test_year_then_month(self):
        """1년치를 먼저 셈하고 12로 나눈 것과 `≒`도 셈이다. 틀린 몫은 여전히 걸린다"""
        sources = ["전환이율 3.5%", "1,200만 원 줄이면 월세가 얼마나 올라요?"]
        self.assertEqual(
            unexplained("1,200만 원 × 3.5% = 420,000원, 420,000원 ÷ 12 = 35,000원입니다.", sources),
            [],
        )
        self.assertEqual(unexplained("1,200만 원 × 3.5% / 12개월 ≒ 35,000원입니다.", sources), [])
        self.assertEqual(
            unexplained("1,200만 원 × 3.5% = 420,000원, 420,000원 ÷ 12 = 45,000원입니다.", sources),
            ["45,000원"],
        )
        self.assertEqual(
            unexplained("990,000원 ÷ 12 = 82,500원입니다.", sources), ["990,000원", "82,500원"]
        )  # 처음 보는 금액을 나눈 것은 셈이 아니다


if __name__ == "__main__":
    unittest.main()
