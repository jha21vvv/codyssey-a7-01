"""가와 나의 답을 견주는 코드의 시험. API를 부르지 않는다."""

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "experiments/table_source/code")]
import compare  # noqa: E402


class CompareTest(unittest.TestCase):
    item = {"id": "t", "evidence": [{"doc_id": "09", "page": 10}]}

    def cited(self, used, *pages):
        return compare.cited(
            self.item, {"used": used, "chunks": [[f"c{n}", 0.1, p] for n, p in enumerate(pages)]}
        )

    def test_page_must_be_inside_and_within_two(self):
        self.assertEqual(self.cited([1], [9, 10]), (True, True))
        self.assertEqual(self.cited([1, 2], [9, 10], [10]), (True, True))
        self.assertEqual(self.cited([1, 2], [9, 10], [11]), (False, True))  # 모두 모으면 세 쪽
        self.assertEqual(self.cited([2], [10], [11]), (False, False))
        self.assertEqual(self.cited([], [10]), (False, False))  # 근거를 대지 않음
        self.assertEqual(self.cited([7], [10]), (False, False))  # 없는 번호

    def test_sign_test_matches_the_rule(self):
        self.assertLess(compare.sign_test(6, 0), 0.05)
        self.assertLess(compare.sign_test(8, 1), 0.05)
        self.assertGreater(compare.sign_test(5, 0), 0.05)
        self.assertGreater(compare.sign_test(7, 1), 0.05)
        self.assertEqual(compare.sign_test(0, 0), 1)

    def verdicts(self, *rows):
        with (
            tempfile.TemporaryDirectory() as folder,
            patch.object(compare, "JUDGED", Path(folder) / "j.jsonl"),
        ):
            compare.JUDGED.write_text(
                "".join(
                    json.dumps({"code": "a", "by": by, "correct": ok, "wrong": wrong}) + "\n"
                    for by, ok, wrong in rows
                ),
                encoding="utf-8",
            )
            return compare.verdicts()["a"]

    def test_third_judge_breaks_a_tie(self):
        self.assertEqual(self.verdicts(("1", True, None), ("2", True, None)), (True, None))
        self.assertEqual(
            self.verdicts(("1", True, None), ("2", False, "모자람"), ("3", False, "다른 값"))[0],
            False,
        )
        with self.assertRaises(SystemExit):
            self.verdicts(("1", True, None), ("2", False, "모자람"))

    def test_code_does_not_tell_the_side(self):
        codes = {run: compare.code_of({"id": "tbl-01", "run": run}) for run in compare.RUNS}
        self.assertEqual(len(set(codes.values())), 3)
        self.assertTrue(all(run not in code for run, code in codes.items()))


if __name__ == "__main__":
    unittest.main()
