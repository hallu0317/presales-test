"""설정 창이 config_local.py의 값만 바꾸고 나머지를 그대로 두는지 확인한다."""
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from automation import settings_file

ROOT = Path(__file__).resolve().parents[1]


def values_of(text: str) -> dict:
    space = {}
    exec(text, space)
    return space


class SettingsFileTest(unittest.TestCase):
    def setUp(self):
        self.example = (ROOT / "config_local.example.py").read_text(encoding="utf-8")

    def test_changes_only_the_value(self):
        text = settings_file.updated(self.example, {"CUSTOMER_NAME": "가나 고객사", "TEST_FOLDER": r"전사문서함\시험"})
        before, after = self.example.splitlines(), text.splitlines()
        self.assertEqual(len(before), len(after))
        self.assertEqual(sum(a != b for a, b in zip(before, after)), 2)
        self.assertIn("# 예: \"OO고객사 POC\"", text)
        self.assertEqual(values_of(text)["LINK_PASSWORD"], "")
        self.assertEqual(values_of(text)["TEST_FILE"], r"전사문서함\시험\테스트문서1.xlsx")     # TEST_FOLDER를 따라간다.

    def test_several_values_and_korean_before_them(self):
        text = settings_file.updated('이름 = "가"; A = "나"  # 설명\nB = ["다",\n     "라"]\nC = 1\n', {"A": "바뀜", "B": ["ㄱ", "ㄴ"], "C": "x"})
        self.assertEqual({k: values_of(text)[k] for k in "ABC"}, {"A": "바뀜", "B": ["ㄱ", "ㄴ"], "C": "x"})
        self.assertIn("# 설명", text)

    def test_missing_name_is_added(self):
        text = settings_file.updated("A = 1\n", {"APPROVAL_METHOD": "선결재"})
        self.assertEqual(values_of(text)["APPROVAL_METHOD"], "선결재")

    def test_special_characters(self):
        for value in ('따옴표"와\'', "끝이 \\", r"a\b", 'r"\\', "{TEST_FOLDER}", "# 주석 아님"):
            self.assertEqual(values_of(settings_file.updated('A = ""\n', {"A": value}))["A"], value)

    def test_broken_file_is_not_overwritten(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "config_local.py"
            path.write_text('A = "닫지 않음\n', encoding="utf-8")
            with self.assertRaises(SyntaxError):
                settings_file.save(path, {"A": "x"})
            self.assertEqual(path.read_text(encoding="utf-8"), 'A = "닫지 않음\n')
            self.assertEqual(len(list(Path(temp).iterdir())), 1)

    def test_notepad_bom_and_new_file(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "config_local.py"
            settings_file.save(path, {"A": "1"})
            path.write_text('A = "1"\n', encoding="utf-8-sig")
            settings_file.save(path, {"A": "2"})
            self.assertEqual(values_of(path.read_text(encoding="utf-8"))["A"], "2")


class ProgramCheckTest(unittest.TestCase):
    def test_missing_programs_are_listed_with_affected_tests(self):
        from tests import environment_check
        programs = [("Excel", lambda: False, "버전관리"), ("Edge", lambda: True, "문서링크")]
        with mock.patch.object(environment_check, "PROGRAMS", programs):
            status, text, _cause = environment_check.check_programs()
        self.assertEqual(status, "WARNING")
        self.assertIn("Excel (영향: 버전관리)", text)
        self.assertNotIn("Edge", text)

    def test_missing_registration_is_not_an_error(self):
        from tests import environment_check
        self.assertFalse(environment_check.has_office("NoSuchOfficeApp"))


class DataFolderTest(unittest.TestCase):
    def test_package_keeps_results_outside_the_program(self):
        import os
        import runpy
        for value, expected in (("C:\\패키지", Path("C:\\패키지")), ("", ROOT)):
            with mock.patch.dict(os.environ, CLOUDOC_AUTOTEST_DATA=value):
                config = runpy.run_path(str(ROOT / "config.py"))
            self.assertEqual((config["EVIDENCE_DIR"], config["PLAN_FILE"]), (expected / "evidence", expected / "plan.json"))


if __name__ == "__main__":
    unittest.main()
