"""프로그램 이름(ClouDocAutoTest.exe)과 결과를 저장하지 못할 때의 동작 확인. 화면을 조작하지 않는다."""
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import config
from automation import drives, program_exe
from tests import base
from tests.base import PASS, Step, StepFailed, TestRun

ROOT = Path(__file__).resolve().parents[1]


class ProgramNameTest(unittest.TestCase):
    def test_process_name_really_changes(self):
        with tempfile.TemporaryDirectory() as temp:
            scripts = Path(temp) / "Scripts"
            scripts.mkdir()
            (Path(temp) / "pyvenv.cfg").write_text(f"home = {sys.base_prefix}\n", encoding="utf-8")
            self.assertIn(program_exe.NAME, program_exe.prepare(Path(sys.base_prefix), scripts))
            self.assertEqual(program_exe.prepare(Path(sys.base_prefix), scripts), [])       # 두 번째에는 복사하지 않는다.
            code = ("import ctypes, sys; b = ctypes.create_unicode_buffer(500); ctypes.windll.kernel32.GetModuleFileNameW(None, b, 500);"
                    "print(b.value); print(sys.executable)")
            done = subprocess.run([scripts / program_exe.NAME, "-c", code], capture_output=True, text=True, check=True)
            self.assertEqual([Path(line).name for line in done.stdout.split("\n") if line], [program_exe.NAME] * 2)

    def test_same_name_everywhere(self):
        for name in ("run.bat", "packaging/build_package.py", "packaging/start.py", "packaging/고객사 사전 요청 사항.txt", "README.md"):
            self.assertIn(program_exe.NAME, (ROOT / name).read_text(encoding="utf-8"), name)


class ResultFolderTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        for patch in (mock.patch.object(config, "RESULT_FOLDER", folder.name), mock.patch.object(TestRun, "close_explorers"),
                      mock.patch("tests.base.wait_settled")):
            patch.start()
            self.addCleanup(patch.stop)

    def test_ready(self):
        self.assertEqual(base.check_result_folder(), self.folder)
        self.assertEqual(list(self.folder.iterdir()), [])       # 확인용 파일을 남기지 않는다.

    def test_missing_drive_does_not_write_elsewhere(self):
        with mock.patch.object(config, "RESULT_FOLDER", r"부서문서함\결과"), mock.patch.object(drives, "mounted", dict):
            with self.assertRaises(StepFailed) as caught:
                TestRun("t", [])
        self.assertEqual(caught.exception.cause, "드라이브 없음")

    def test_blocked_by_policy_is_explained(self):
        """정책이 막으면 폴더는 만들어지지만 파일은 쓰지 못한다."""
        with mock.patch.object(Path, "write_text", side_effect=PermissionError(13, "Permission denied")):
            with self.assertRaisesRegex(StepFailed, Path(sys.executable).name) as caught:
                base.check_result_folder()
        self.assertEqual(caught.exception.cause, "결과 저장 불가")

    def test_blocked_while_running_keeps_verdicts_and_saves_later(self):
        real, blocked = open, [True]

        def fake(path, mode="r", *args, **options):
            if blocked[0] and "a" in mode:
                raise PermissionError(13, "Permission denied")
            return real(path, mode, *args, **options)

        def second():
            blocked[0] = False
            return PASS, "둘"
        run = TestRun("t", [Step("하나", "", lambda: (PASS, "하나")), Step("둘", "", second)], on_log=lambda _: None)
        with mock.patch("builtins.open", fake):
            run.execute()
        self.assertEqual([r.status for r in run.results], [PASS, PASS])
        self.assertEqual(run.save_errors, {})
        self.assertEqual((run.folder / "run.log").read_text(encoding="utf-8").splitlines(), run.lines)
        self.assertEqual(len((run.folder / "events.jsonl").read_text(encoding="utf-8").splitlines()), len(run.recorder.events))

    def test_unsaved_files_are_reported(self):
        import main
        run = TestRun("t", [Step("하나", "", lambda: (PASS, "하나"))], on_log=lambda _: None)
        with mock.patch("automation.recorder.open", side_effect=PermissionError(13, "막힘"), create=True), \
                mock.patch.object(Path, "write_text", side_effect=PermissionError(13, "막힘")):
            run.execute()
        self.assertEqual(run.results[0].status, PASS)
        self.assertEqual(sorted(line.split(":")[0] for line in main.save_problems(run)), ["t - events.jsonl", "t - run.log", "t - timeline.html"])


if __name__ == "__main__":
    unittest.main()
