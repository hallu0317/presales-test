"""설정 확인: 이전 config_local.py가 그대로 동작하는지, 경로와 파일 이름이 config.py에 모여 있는지 본다."""
import re
import runpy
import sys
import types
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]


def load(**local) -> dict:
    """config_local.py에 local을 적은 것처럼 config.py를 읽는다."""
    module = types.ModuleType("config_local")
    vars(module).update(local)
    with mock.patch.dict(sys.modules, config_local=module):
        return runpy.run_path(str(ROOT / "config.py"))


class ConfigTest(unittest.TestCase):
    def test_everything_follows_test_folder(self):
        config = load(TEST_FOLDER=r"개인문서함\내폴더")
        self.assertEqual(config["TEST_FILE"], r"개인문서함\내폴더\테스트문서1.xlsx")
        self.assertEqual(config["LINK_FILE"], config["TEST_FILE"])
        self.assertEqual(config["WATERMARK_FILE"], r"개인문서함\내폴더\프린트워터마크\워터마크테스트문서.pdf")
        for name, value in config.items():
            if name.endswith(("_FOLDER", "_FILE", "_BOX")):
                self.assertNotIn("{", str(value), name)

    def test_old_local_file(self):
        """기능별 설정이 생기기 전의 config_local.py. 비워 둔 값은 기본값을 쓴다."""
        config = load(TEST_FOLDER="Y:\\t", TEST_FILE="Y:\\t\\a.xlsx", DOWNLOAD_FOLDER="Y:\\down", GRADE_FOLDER="", VERSION_FILE="")
        self.assertEqual((config["EXPORT_FILE"], config["DOWNLOAD_FOLDER"]), ("Y:\\t\\a.xlsx", "Y:\\down"))
        self.assertEqual((config["GRADE_FOLDER"], config["VERSION_FILE"]),
                         (r"Y:\t\문서보안등급", r"Y:\t\버전관리\버전관리_테스트파일.xlsx"))

    def test_one_feature_only(self):
        config = load(WATERMARK_FILE=r"{TEST_FOLDER}\인쇄\결과.pdf", LINK_FILE=r"{TEST_FOLDER}\링크.docx")
        self.assertTrue(config["WATERMARK_FILE"].endswith(r"자동화도구테스트\인쇄\결과.pdf"))
        self.assertTrue(config["WEBLINK_FILE"].endswith("테스트문서1.xlsx"))

    def test_wrong_type_is_explained(self):
        for wrong in ({"TEST_FILE_NAMES": "문서.xlsx"}, {"GRADE_FILES": ["1등급문서.xlsx"]}):
            with self.assertRaisesRegex(SystemExit, "설정 오류"):
                load(**wrong)

    def test_paths_are_not_written_in_code(self):
        """새 기능의 경로와 파일 이름도 config.py에 적는다. (README의 '새 기능을 추가할 때')"""
        literal = re.compile(r"""["'][^"'{}\n]+\.(xlsx|pptx|docx|pdf)["']|[가-힣]+문서함\\\w""")
        found = [f"{path.name}:{number}: {line.strip()}" for folder in ("tests", "automation") for path in (ROOT / folder).glob("*.py")
                 for number, line in enumerate(re.sub(r'""".*?"""', lambda m: "\n" * m[0].count("\n"), path.read_text(encoding="utf-8"),
                                                      flags=re.S).splitlines(), start=1)
                 if literal.search(line.partition("  # ")[0]) and not line.strip().startswith("#")]
        self.assertEqual(found, [])

    def test_example_lists_every_path(self):
        example = (ROOT / "config_local.example.py").read_text(encoding="utf-8")
        names = [n for n in load() if n.endswith(("_FOLDER", "_FILE", "_BOX", "_FILES", "_NAME")) and n.isupper() and n != "PLAN_FILE"
                 and not n.startswith("_")]
        self.assertEqual([n for n in names if not re.search(rf"^(# )?{n} = ", example, re.M)], [])


if __name__ == "__main__":
    unittest.main()
