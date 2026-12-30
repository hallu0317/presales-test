"""탐색기 복사/이동 통제 판정 확인. 팝업 문구는 VM에서 확인한 것(2026-12-30)이며, 화면을 조작하지 않는다."""
import os
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PIL import Image

import config
import main
from automation import agent_tray, copy_card, proof_card
from tests import batch, report
from tests import copy_block_test as c
from tests.base import FAIL, NOT_TESTED, PASS, WARNING

POPUP = "선택한 항목이 해당 폴더로 복사가 차단되었습니다."


class JudgeTest(unittest.TestCase):
    def test_blocked(self):
        status, actual = c.judge(POPUP, [], [])[:2]
        self.assertEqual(status, PASS)
        self.assertIn(POPUP, actual)

    def test_copied_file_is_failure_even_with_popup(self):
        for popup in ("", POPUP):
            status, actual, _ = c.judge(popup, ["테스트문서1.xlsx"], [])
            self.assertEqual(status, FAIL)
            self.assertIn("테스트문서1.xlsx", actual)

    def test_lost_source_is_failure(self):
        self.assertEqual(c.judge(POPUP, [], ["테스트문서4.txt"])[0], FAIL)

    def test_no_or_other_popup_is_not_pass(self):
        for popup in ("", "대상 폴더에 액세스할 수 없습니다."):
            self.assertEqual(c.judge(popup, [], [])[0], WARNING, popup)


class FilesTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.source, self.target = Path(folder.name, "원본"), Path(folder.name, "대상")
        for base in (self.source, self.target):
            (base / "결과").mkdir(parents=True)
            (base / "결과" / "a.txt").write_text("a")
            (base / "문서.txt").write_text("a")

    def test_removes_only_copies(self):
        self.assertTrue(c.remove_copy(self.source / "문서.txt", self.target / "문서.txt"))
        self.assertTrue(c.remove_copy(self.source / "결과", self.target / "결과"))
        self.assertEqual(list(self.target.iterdir()), [])
        self.assertEqual(len(list(self.source.iterdir())), 2)

    def test_keeps_folder_with_other_files(self):
        (self.target / "결과" / "내 파일.txt").write_text("b")
        self.assertFalse(c.remove_copy(self.source / "결과", self.target / "결과"))
        self.assertTrue((self.target / "결과" / "a.txt").is_file())

    def test_default_items(self):
        self.assertEqual(c.item_names([], ["1.xlsx", "2.txt"], Path("Y:/t"), Path("Y:/t/결과")), ["1.xlsx", "2.txt", "결과"])
        self.assertEqual(c.item_names([], ["1.xlsx"], Path("Y:/t"), Path("Z:/결과")), ["1.xlsx"])     # 다른 폴더에 있으면 함께 고를 수 없다.
        self.assertEqual(c.item_names(["a.txt"], ["1.xlsx"], Path("Y:/t"), Path("Y:/t/결과")), ["a.txt"])


class DropPointTest(unittest.TestCase):
    def test_never_on_a_row(self):
        """폴더 줄 위에 놓으면 그 폴더 안으로 복사되므로 빈 곳에만 놓는다."""
        view = (0, 0, 600, 300)
        rows = [(0, n * 20, 550, n * 20 + 20) for n in range(10)]
        x, y = c.empty_point(view, rows)
        self.assertFalse(any(r[0] <= x <= r[2] and r[1] <= y <= r[3] for r in rows))
        self.assertTrue(0 < x < 600 and 0 < y < 300)

    def test_full_list(self):
        self.assertIsNone(c.empty_point((0, 0, 600, 300), [(0, 0, 600, 300)]))


class PolicyTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.policies, self.tried = {}, []

        def attempt(_, method):
            self.tried.append(method)
            return (FAIL, "복사됨") if len(self.tried) == 1 else (PASS, "막힘")
        for patch in (mock.patch.object(config, "RESULT_FOLDER", folder.name),
                      mock.patch.object(batch, "close_left_menu"),
                      mock.patch("tests.base.TestRun.close_explorers"),
                      mock.patch("tests.base.wait_settled"),
                      mock.patch("automation.recorder.wait_settled"),
                      mock.patch("automation.recorder.Recorder.failure"),
                      mock.patch("automation.recorder.Recorder.guide"),
                      mock.patch.object(agent_tray, "open_policy", lambda _: (1, True)),
                      mock.patch.object(agent_tray, "close_policy"),
                      mock.patch.object(agent_tray, "read_policies", lambda *_: self.policies),
                      mock.patch.object(c.CopyBlockTest, "prepare", lambda _: (PASS, "준비")),
                      mock.patch.object(c.CopyBlockTest, "attempt", attempt)):
            patch.start()
            self.addCleanup(patch.stop)

    def run_batch(self):
        item, _note = main.batch_item(c.TEST_NAME, "start_copy_block")
        run = batch.BatchRun([item], threading.Event(), on_log=lambda _: None)
        run.execute()
        return run

    def test_not_applied_is_skipped(self):
        for name in ("-", "허용", "0000. 모두허용"):
            self.policies = {c.POLICY_NAME: (name, "-")}
            run = self.run_batch()
            results = run.entries[0].run.results
            self.assertEqual((results[0].status, results[0].cause), (PASS, c.CAUSE_NOT_APPLIED), name)
            self.assertEqual({r.status for r in results[1:]}, {NOT_TESTED})
            self.assertEqual(self.tried, [])
            self.assertIn("미실행 (정책 미적용)", report.report_html("t", main.report_lines(run, ""), [], 1, run.folder))

    def test_applied_tries_both_even_after_failure(self):
        self.policies = {c.POLICY_NAME: ("보안정책", "-")}
        results = self.run_batch().entries[0].run.results
        self.assertEqual(self.tried, [c.PASTE, c.DRAG])
        self.assertEqual([r.status for r in results[:4]], [PASS, PASS, FAIL, PASS])

    def test_button_is_under_disklock(self):
        self.assertIn((c.TEST_NAME, "start_copy_block"), dict(main.CATEGORIES)["DiskLock"])
        self.assertTrue(callable(main.MainWindow.start_copy_block))


class CardTest(unittest.TestCase):
    def test_color_follows_the_verdict(self):
        shot = Image.new("RGB", (1500, 600), "white")
        for verdict, color in proof_card.COLORS.items():
            a = copy_card.Attempt(c.PASTE, verdict, "설명", "15:00:00", shot, (0, 0, 700, 600), (720, 0, 1500, 600), (20, 200, 300, 330),
                                  (800, 200, 1300, 340), ["a.txt"], [] if verdict == proof_card.BLOCKED else ["a.txt"])
            page = copy_card.sheet([a], "제목", ["계정"])
            self.assertIn(color, {page.getpixel((page.width // 2, y)) for y in range(page.height)})


if __name__ == "__main__":
    unittest.main()
