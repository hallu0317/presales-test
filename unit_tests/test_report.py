"""완료 보고서와 탐색기 창 정리 확인. 화면을 조작하지 않는다."""
import os
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import config
import main
from automation import explorer
from tests import batch, report
from tests.base import FAIL, NOT_TESTED, PASS, WARNING, FeatureMissing, Step, StepFailed, TestRun


class ReportTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        for patch in (mock.patch.object(config, "RESULT_FOLDER", folder.name),
                      mock.patch.object(config, "CUSTOMER_NAME", "<고객>"),
                      mock.patch.object(batch, "close_left_menu"),
                      mock.patch.object(TestRun, "close_explorers"),
                      mock.patch("tests.base.wait_settled"),
                      mock.patch("automation.recorder.Recorder.failure")):
            patch.start()
            self.addCleanup(patch.stop)
        self.stop = threading.Event()

    def item(self, name, error=None, stop=False):
        def act():
            if stop:
                self.stop.set()
            if error:
                raise error
            return PASS, "ok"
        return batch.Item(name, name, lambda *_: [Step("하나", "", act), Step("둘", "", lambda: (PASS, "ok"))], watch="")

    def batch(self, *items):
        run = batch.BatchRun(list(items), self.stop, on_log=lambda _: None)
        run.execute()
        return run

    def test_counts_by_category(self):
        run = self.batch(self.item("문서링크"), self.item("폴더 공유", StepFailed("원인", "<실패 이유>")),
                         self.item("문서반출", FeatureMissing("메뉴 없음", "x")))
        lines = main.report_lines(run, "테스트 선택실행")
        groups = report.by_category(lines, [title for title, _ in main.CATEGORIES])
        self.assertEqual([(name, [report.counts(group)[s] for s in (PASS, FAIL, WARNING, NOT_TESTED)]) for name, group in groups],
                         [("일반 모듈 관리", [1, 1, 0, 0]), ("DiskLock", [0, 0, 1, 0])])
        text = report.save(run.folder, "선택실행", lines, [title for title, _ in main.CATEGORIES], 114.4).read_text(encoding="utf-8")
        for part in ("114초 (1분 54초)", "[원인] &lt;실패 이유&gt;", "&lt;고객&gt;", "2단계 중 2단계 성공"):
            self.assertIn(part, text)
        for link in [part.split('"')[0] for part in text.split('href="')[1:]]:
            self.assertTrue((run.folder / link).is_file(), link)
        self.assertEqual(text.count("href="), 3)

    def test_test_that_could_not_start(self):
        def broken(*_):
            raise ValueError("설정 오류")
        lines = main.report_lines(self.batch(batch.Item("문서링크", "문서링크", broken)), "")
        self.assertEqual(lines[0].status, FAIL)
        self.assertIn("설정 오류", report.report_html("t", lines, [], 1, Path(config.RESULT_FOLDER)))

    def test_stopped_batch_is_not_complete(self):
        run = self.batch(self.item("문서링크"), self.item("폴더 공유", stop=True), self.item("문서반출"))
        self.assertIsNone(main.report_lines(run, ""))
        self.stop.clear()
        run.entries[1].item = self.item("폴더 공유")
        run.execute()       # 이어서 진행
        self.assertEqual([line.status for line in main.report_lines(run, "")], [PASS] * 3)

    def test_single_test(self):
        def run(name="반출 신청", **options):
            job = TestRun(name, self.item("x", **options).build(), on_log=lambda _: None, stop_event=self.stop)
            job.execute()
            return job
        line, = main.report_lines(run(), "문서반출")
        self.assertEqual((line.category, line.name, line.status), ("DiskLock", "문서반출", PASS))
        self.assertEqual(main.report_lines(run(error=StepFailed("a", "b")), "문서반출")[0].status, FAIL)
        self.assertIsNone(main.report_lines(run("기능 모니터링"), "기능 모니터링"))
        self.assertIsNone(main.report_lines(run(stop=True), "문서반출"))


class CloseTest(unittest.TestCase):
    """가짜 창 목록으로 어떤 창을 닫는지 확인한다."""
    FOLDER = Path("Y:/t")

    def setUp(self):
        self.windows, self.closed, self.dialog = {}, [], False      # 창 번호 → 폴더

        def post(handle, *_):
            self.closed.append(handle)
            self.windows.pop(handle)
        for patch in (mock.patch.object(explorer, "opened", {}), mock.patch.object(explorer, "pending", None),
                      mock.patch.object(explorer, "shell_windows", lambda: [(h, str(f), None) for h, f in self.windows.items()]),
                      mock.patch.object(explorer, "process_of", lambda _: 7),
                      mock.patch.object(explorer, "has_dialog", lambda _: self.dialog),
                      mock.patch("win32gui.PostMessage", post)):
            patch.start()
            self.addCleanup(patch.stop)

    def test_closes_every_test_window_only(self):
        self.windows = {1: self.FOLDER, 2: self.FOLDER, 3: Path("Y:/t/sub"), 4: Path("C:/other")}      # 1은 사용자가 연 같은 폴더
        explorer.opened.update({2: (7, self.FOLDER), 3: (7, Path("Y:/t/sub")), 4: (7, self.FOLDER)})    # 4는 사용자가 폴더를 옮김
        self.assertEqual(explorer.close_all(0), (2, 0))
        self.assertEqual(self.closed, [2, 3])

    def test_window_with_dialog_is_left(self):
        self.windows, self.dialog = {2: self.FOLDER}, True
        explorer.opened[2] = 7, self.FOLDER
        self.assertEqual(explorer.close_all(0), (0, 1))
        self.dialog = False
        self.assertEqual(explorer.close_all(0), (1, 0))

    def test_window_that_appears_late(self):
        self.windows = {1: self.FOLDER}
        explorer.pending = {1}, self.FOLDER
        threading.Timer(0.4, lambda: self.windows.update({5: self.FOLDER})).start()
        self.assertEqual(explorer.close_all(3), (1, 0))
        self.assertEqual(self.closed, [5])

    def test_unclear_window_is_left(self):
        self.windows = {5: self.FOLDER, 6: self.FOLDER}
        explorer.pending = set(), self.FOLDER
        self.assertEqual(explorer.close_all(0), (0, 0))


if __name__ == "__main__":
    unittest.main()
