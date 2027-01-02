"""새 형식의 문항과 대화를 검사하는 코드, 가리고 읽은 것을 견주는 코드의 시험"""

import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "eval"))
import blind_check  # noqa: E402
import split_dev  # noqa: E402
from check_questions import check_dialogue, check_item, lost_facts, quote_text  # noqa: E402
from checked import AI, checked_kind, checked_line  # noqa: E402

PAGES = {("08", 11): "청년84,96016,99267,968339,000", ("08", 12): "대학생공급2호,3호"}


class FakeSources:
    def __call__(self, doc_id, page):
        return PAGES.get((doc_id, page), "")

    def row(self, file, number):
        return (
            "1 강서구 플래티노 404 600000 319000"
            if (file, number) == ("38_LH_공급주택목록.xlsx", 1)
            else ""
        )


def item(**changes):
    base = {
        "id": "q1",
        "group": "A",
        "question": "질문",
        "missing": [],
        "answer": "",
        "must_include": ["보증금 84,960천원"],
        "evidence": [{"doc_id": "08", "page": 11, "quote": "84,960 16,992 67,968 339,000"}],
        "absent_terms": [],
    }
    return base | changes


def problems(check, thing):
    found = []
    check(thing, FakeSources(), found.append)
    return found


class CheckedTest(unittest.TestCase):
    def test_ai_is_not_a_person(self):
        self.assertEqual(
            [checked_kind({"checked_by": c}) for c in (AI, "kjs83036", "", None, " ")],
            ["AI만", "사람", "없음", "없음", "없음"],
        )
        self.assertEqual(
            checked_line([{"checked_by": AI}, {"checked_by": "kjs83036"}, {"checked_by": AI}]),
            "사람이 확인한 문항 1개, AI만 확인한 문항(사람 확인 전) 2개, 확인하지 않은 문항 0개",
        )


class LostFactsTest(unittest.TestCase):
    def test_same_value_in_other_words(self):
        for must, source in [
            ("보증금 84,960천원", "84,960 16,992"),
            ("2027년 1월 12일", "2027. 1. 12.(화)"),
            ("10시~17시", "10:00 ~ 17:00"),
            ("29호", "총 29 호"),
            ("7년 이내", "7년 이내"),
            ("70%", "70퍼센트"),
            ("60세대", "| 60 |"),
            ("2027년 1월 6일 17시", "2027. 1. 6.(수) 17:00"),
        ]:
            with self.subTest(must):
                self.assertEqual(lost_facts([must], [source]), [])

    def test_other_value_is_lost(self):
        for must, source in [
            ("보증금 84,960천원", "84,000 16,992"),
            ("1월 12일", "2027. 1. 13.(수)"),
            ("17시", "10:00 ~ 18:00"),
            ("29호", "129호"),
            ("29호", "2,29"),
            ("7년 이내", "5년 이내"),
            ("60세대", "600세대"),
        ]:
            with self.subTest(must):
                self.assertTrue(lost_facts([must], [source]))

    def test_housing_list_money_has_no_comma(self):
        e = {
            "doc_id": "38",
            "file": "38_LH_공급주택목록.xlsx",
            "row": 1,
            "quote": "404 600000 319000",
        }
        self.assertEqual(lost_facts(["보증금 600,000원", "월 319,000원"], [quote_text(e)]), [])
        self.assertTrue(lost_facts(["보증금 60,000원"], [quote_text(e)]))


class CheckItemTest(unittest.TestCase):
    def test_good(self):
        self.assertEqual(problems(check_item, item()), [])

    def test_quote_must_be_on_the_page_or_in_the_row(self):
        self.assertTrue(
            problems(
                check_item,
                item(
                    evidence=[{"doc_id": "08", "page": 12, "quote": "84,960 16,992 67,968 339,000"}]
                ),
            )
        )
        row = {
            "doc_id": "38",
            "file": "38_LH_공급주택목록.xlsx",
            "row": 1,
            "quote": "플래티노 404 600000",
        }
        self.assertEqual(
            problems(check_item, item(must_include=["보증금 600,000원"], evidence=[row])), []
        )
        self.assertTrue(
            problems(
                check_item, item(must_include=["보증금 600,000원"], evidence=[row | {"row": 2}])
            )
        )
        self.assertTrue(
            problems(
                check_item,
                item(must_include=["보증금 600,000원"], evidence=[row | {"doc_id": "39"}]),
            )
        )
        self.assertTrue(
            problems(check_item, item(evidence=[{"doc_id": "08", "page": 11, "quote": " "}]))
        )

    def test_sum_may_be_missing_but_its_parts_may_not(self):
        evidence = [{"doc_id": "08", "page": 12, "quote": "대학생 공급 2호, 3호"}]
        self.assertEqual(
            problems(
                check_item,
                item(must_include=["5호"], evidence=evidence) | {"calc": "2호 + 3호 = 5호"},
            ),
            [],
        )
        self.assertTrue(
            problems(
                check_item,
                item(must_include=["6호"], evidence=evidence) | {"calc": "2호 + 4호 = 6호"},
            )
        )

    def test_group_and_fields_must_agree(self):
        self.assertTrue(problems(check_item, item(missing=["공고"])))
        self.assertTrue(problems(check_item, item(group="C")))
        self.assertTrue(problems(check_item, item(group="D")))
        self.assertTrue(problems(check_item, item(must_include=[])))


def turn(user, said, state, **changes):
    return {
        "user": user,
        "expect": "answered",
        "said": said,
        "state": state,
        "doc_ids": ["08"],
        "missing": [],
        "answer": "답",
        "must_include": ["보증금 84,960천원"],
        "evidence": [{"doc_id": "08", "page": 11, "quote": "84,960 16,992"}],
        "absent_terms": [],
    } | changes


class DialogueTest(unittest.TestCase):
    AGE29, AGE30 = ["본인", "age", "29세"], ["본인", "age", "30세"]

    def talk(self, *turns):
        return {
            "id": "dlg-01",
            "covers": ["중간에 조건을 바꿈"],
            "turns": list(turns),
            "author": "AI",
            "checked_by": "",
            "checked_on": "",
        }

    def people(self, *rows):
        return {"search": [], "applicant": list(rows)}

    def test_new_value_replaces_the_old_one(self):
        good = self.talk(
            turn("29살", self.people(self.AGE29), self.people(self.AGE29)),
            turn("아니 30살", self.people(self.AGE30), self.people(self.AGE30)),
            turn("그럼?", self.people(), self.people(self.AGE30)),
        )
        self.assertEqual(problems(check_dialogue, good), [])
        both = self.talk(
            turn("29살", self.people(self.AGE29), self.people(self.AGE29)),
            turn("아니 30살", self.people(self.AGE30), self.people(self.AGE29, self.AGE30)),
            turn("그럼?", self.people(), self.people(self.AGE30)),
        )
        self.assertTrue(any("값이 둘" in p for p in problems(check_dialogue, both)))

    def test_state_is_only_what_was_said(self):
        made_up = self.talk(
            turn("보증금?", self.people(), self.people(self.AGE29)),
            turn("네", self.people(), self.people()),
            turn("또", self.people(), self.people()),
        )
        self.assertTrue(any("말한 적이 없는" in p for p in problems(check_dialogue, made_up)))
        forgot = self.talk(
            turn("29살", self.people(self.AGE29), self.people()),
            turn("네", self.people(), self.people()),
            turn("또", self.people(), self.people()),
        )
        self.assertTrue(any("기억하지 않음" in p for p in problems(check_dialogue, forgot)))

    def test_field_names_follow_the_rules(self):
        odd = ["본인", "salary", "300"]
        self.assertTrue(
            problems(
                check_dialogue, self.talk(*[turn("말", self.people(odd), self.people(odd))] * 3)
            )
        )
        self.assertTrue(
            problems(check_dialogue, self.talk(turn("말", self.people(), self.people())))
        )


READ = {
    "id": "q1",
    "status": "answered",
    "answer": "보증금은 8,496만 원입니다",
    "values": [],
    "pages": [{"doc_id": "08", "page": 11}],
    "ambiguous": "",
}


class CompareTest(unittest.TestCase):
    def one(self, thing):
        return next(blind_check.units([thing]))

    def test_same_value_and_page(self):
        self.assertEqual(blind_check.compare(self.one(item()), READ)[0], "같음")

    def test_anything_different_is_split(self):
        for change in (
            {"answer": "보증금은 8,400만 원"},
            {"pages": [{"doc_id": "08", "page": 12}]},
            {"status": "need_info"},
            {"ambiguous": "둘로 읽힘"},
        ):
            with self.subTest(change):
                self.assertEqual(blind_check.compare(self.one(item()), READ | change)[0], "갈림")
        self.assertEqual(blind_check.compare(self.one(item()), None)[0], "갈림")

    def test_words_are_left_to_a_reader(self):
        self.assertEqual(
            blind_check.compare(self.one(item(must_include=["안 됨", "보증금 84,960천원"])), READ)[
                0
            ],
            "글로 견줌",
        )
        asked = item(group="C", missing=["공고"], must_include=["어느 공고인지"])
        self.assertEqual(
            blind_check.compare(self.one(asked), READ | {"status": "need_info"})[0], "글로 견줌"
        )

    def test_sheet_does_not_leak_the_answer(self):
        [row] = blind_check.sheet([item(candidates=["10", "13"])])
        self.assertEqual(row, {"id": "q1", "question": "질문", "doc_ids": ["08", "10", "13"]})

    def test_planted_answers_cover_every_group_and_are_settled(self):
        items = [item(id=f"q{n}", group="ABCD"[n % 4]) for n in range(20)]
        wrong = [{"id": i["id"], "answer": "틀림", "must_include": ["틀린 값"]} for i in items]
        changed, picked = blind_check.plant(items, wrong, 6)
        self.assertEqual(
            (len(picked), {i["group"] for i in items if i["id"] in picked}), (6, set("ABCD"))
        )
        self.assertEqual(
            [i["id"] for i in changed if i["must_include"] == ["틀린 값"]],
            [i["id"] for i in items if i["id"] in picked],
        )
        rows = blind_check.settle(
            [item(must_include=["보증금 80,000천원"])],
            [READ],
            [{"id": "q1", "verdict": "나"}],
            {"q1": "가"},
            {"q1"},
        )
        self.assertEqual(rows, [("q1", "정답이 틀림", True)])
        self.assertEqual(
            blind_check.settle(
                [item(must_include=["보증금 80,000천원"])], [READ], [], {"q1": "가"}, set()
            ),
            [("q1", "가리지 않음", False)],
        )

    def test_outgoing_hides_which_side_is_ours(self):
        items = [item(id=f"q{n}", must_include=["안 됨"], answer="정답 쪽") for n in range(30)]
        rows, key = blind_check.outgoing(items, [READ | {"id": i["id"]} for i in items])
        self.assertEqual(set(key.values()), {"가", "나"})
        self.assertTrue(all(r[key[r["id"]]]["answer"] == "정답 쪽" for r in rows))
        self.assertNotIn("quote", json.dumps(rows, ensure_ascii=False))

    def test_only_counts_are_printed(self):
        with tempfile.TemporaryDirectory() as folder:
            path = [str(Path(folder) / n) for n in ("q", "r", "o", "k")]
            blind_check.write(path[0], [item()])
            blind_check.write(path[1], [READ | {"answer": "8,400만 원"}])
            import contextlib
            import io

            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                blind_check.main(["compare", *path])
        self.assertEqual(out.getvalue().strip(), "{'갈림': 1}")


class SplitTest(unittest.TestCase):
    def test_file_keeps_the_drawn_split(self):
        """tune과 check를 뽑은 뒤 손으로 바꾸지 않았는지 본다. 줄의 순서가 바뀌어도 뽑은 것은 같다."""
        questions = [
            json.loads(line) for line in split_dev.PATH.read_text(encoding="utf-8").splitlines()
        ]
        drawn = split_dev.assign(questions)
        self.assertEqual({q["id"]: q["split"] for q in questions}, drawn)
        self.assertEqual(split_dev.assign(questions[::-1]), drawn)
        self.assertEqual(
            {
                g: sum(drawn[q["id"]] == "check" for q in questions if q["group"] == g)
                for g in "ABCD"
            },
            split_dev.CHECK,
        )


if __name__ == "__main__":
    unittest.main()
