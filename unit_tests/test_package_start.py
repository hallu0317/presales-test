"""고객사용 패키지의 시작 파일 확인: PC의 다른 프로그램이나 이미 켜진 이 프로그램과 부딪히지 않는지 본다."""
import importlib.util
import subprocess
import sys
import unittest
import uuid
from pathlib import Path
from unittest import mock

START = Path(__file__).resolve().parents[1] / "packaging" / "start.py"
spec = importlib.util.spec_from_file_location("package_start", START)
start = importlib.util.module_from_spec(spec)
spec.loader.exec_module(start)


class EnvironmentTest(unittest.TestCase):
    def test_settings_of_other_programs_are_ignored(self):
        """QT_QPA_PLATFORM이 있는 PC에서는 창이 뜨지 않고 프로그램이 멈췄다."""
        environ = {"QT_QPA_PLATFORM": "x", "Qt_Plugin_Path": "x", "QML_IMPORT_TRACE": "1", "PYTHONPATH": "x", "PYTHONHOME": "x",
                   "PATH": "p", "TEMP": "t", "QTDIR": "x"}
        start.clean_environment(environ)
        self.assertEqual(environ, {"PATH": "p", "TEMP": "t"})


class OneProgramTest(unittest.TestCase):
    def setUp(self):
        patch = mock.patch.object(start, "MUTEX", f"Local\\ClouDocAutoTest_{uuid.uuid4().hex}")
        patch.start()
        self.addCleanup(patch.stop)

    def other(self, seconds):
        """다른 프로세스가 seconds초 동안 실행 중인 상태를 만든다."""
        code = (f"import importlib.util, time; s = importlib.util.spec_from_file_location('s', {str(START)!r}); m = importlib.util.module_from_spec(s);"
                f"s.loader.exec_module(m); m.MUTEX = {start.MUTEX!r}; print(m.only_one(0), flush=True); time.sleep({seconds})")
        process = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE, text=True)
        self.addCleanup(lambda: (process.kill(), process.wait(), process.stdout.close()))
        self.assertEqual(process.stdout.readline().strip(), "True")

    def test_second_program_is_refused(self):
        self.other(30)
        self.assertFalse(start.only_one(0.2))

    def test_restart_waits_for_the_old_program(self):
        """[저장하고 다시 시작]은 새 프로그램을 먼저 켜고 이전 프로그램을 닫는다."""
        self.other(0.5)
        self.assertTrue(start.only_one(10))


if __name__ == "__main__":
    unittest.main()
