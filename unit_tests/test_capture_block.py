"""화면캡처 금지 판정 확인. 가짜 정책 목록과 직접 만든 그림을 쓰며, 화면을 조작하지 않는다."""
import os
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PIL import Image, ImageDraw

import config
import main
from automation import agent_tray, capture_tools
from tests import batch, report
from tests import capture_block_test as c
from tests.base import FAIL, NOT_TESTED, PASS, WARNING

ALERT = "화면 캡처 금지 정책에 의하여 화면 캡처가 금지되었습니다. 금지된 프로그램 splwow64.exe(33712), EXCEL.EXE(34356)"


class JudgeTest(unittest.TestCase):
    def judge(self, alert="", listed=False, hidden=False, reacted=True, likeness=0.0):
        return c.judge(c.SHORTCUT, alert, listed, hidden, reacted, likeness)[0]

    def test_blocked(self):
        self.assertEqual(self.judge(ALERT, listed=True), PASS)
        self.assertEqual(self.judge(hidden=True), PASS)
        self.assertEqual(self.judge(hidden=True, likeness=None), PASS)      # 처음부터 제외되어 있어 비교할 모습이 없다.

    def test_document_is_seen(self):
        self.assertEqual(self.judge(likeness=0.99), FAIL)
        self.assertEqual(self.judge(hidden=True, likeness=0.99), WARNING)

    def test_unclear_is_not_pass(self):
        self.assertEqual(self.judge(), WARNING)                     # 보이지 않지만 정책이 막았다는 근거가 없다.
        self.assertEqual(self.judge(likeness=None), WARNING)
        self.assertEqual(self.judge(reacted=False, likeness=None), WARNING)     # 캡처 자체가 되지 않았다.
        self.assertEqual(self.judge(ALERT, listed=False, likeness=None), WARNING)       # 다른 프로그램 때문에 막혔다.

    def test_alert_names_this_program(self):
        self.assertTrue(capture_tools.names_program(ALERT, "excel.exe", 34356))
        self.assertFalse(capture_tools.names_program(ALERT, "excel.exe", 1))        # 사용자가 따로 연 Excel
        self.assertFalse(capture_tools.names_program(ALERT, "notepad.exe", 34356))
        self.assertTrue(capture_tools.names_program("금지된 프로그램: EXCEL.EXE", "excel.exe", 1))
        self.assertFalse(capture_tools.names_program("", "excel.exe", 1))

    def test_likeness(self):
        page = Image.new("RGB", (1000, 680), "white")
        ImageDraw.Draw(page).text((10, 60), "test document", fill="black", font_size=40)
        dimmed = page.point(lambda v: v * 0.4)      # Win+Shift+S는 화면을 어둡게 만든다.
        self.assertGreater(capture_tools.likeness(page, dimmed), capture_tools.SAME)
        for gone in ("white", "gray", "black"):
            self.assertLess(capture_tools.likeness(page, Image.new("RGB", page.size, gone)), capture_tools.SAME)


class PolicyTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.policies, self.tried = {}, []

        def check(_, name, method):
            self.tried.append((name, method))
            return (FAIL, "보임") if len(self.tried) == 1 else (PASS, "막힘")
        for patch in (mock.patch.object(config, "EVIDENCE_DIR", Path(folder.name)),
                      mock.patch.object(batch, "close_left_menu"),
                      mock.patch("tests.base.TestRun.close_explorers"),
                      mock.patch("tests.base.wait_settled"),
                      mock.patch("automation.recorder.wait_settled"),
                      mock.patch("automation.recorder.Recorder.failure"),
                      mock.patch("automation.recorder.Recorder.guide"),
                      mock.patch.object(agent_tray, "open_policy", lambda _: (1, True)),
                      mock.patch.object(agent_tray, "close_policy"),
                      mock.patch.object(agent_tray, "read_policies", lambda *_: self.policies),
                      mock.patch.object(c.CaptureBlockTest, "check", check)):
            patch.start()
            self.addCleanup(patch.stop)

    def run_batch(self):
        item, _note = main.batch_item("화면캡처 금지", "start_capture_block")
        run = batch.BatchRun([item], threading.Event(), on_log=lambda _: None)
        run.execute()
        return run

    def test_not_applied_is_not_failure(self):
        for name in ("-", "0000. 모두허용", "허용"):
            self.policies = {c.POLICY_NAME: (name, "-")}
            run = self.run_batch()
            results = run.entries[0].run.results
            self.assertEqual((results[0].status, results[0].cause), (PASS, c.CAUSE_NOT_APPLIED), name)
            self.assertEqual({r.status for r in results[1:]}, {NOT_TESTED})
            self.assertEqual((self.tried, run.remaining()), ([], []))
            text = report.report_html("t", main.report_lines(run, ""), [], 1, run.folder)
            self.assertIn("미실행 (정책 미적용)", text)

    def test_applied_tries_every_way_even_after_failure(self):
        self.policies = {c.POLICY_NAME: ("00001.기본정책", "2026-07-15, 오전 11:26:55")}
        results = self.run_batch().entries[0].run.results
        self.assertEqual(self.tried, [(f, m) for f in config.CAPTURE_BLOCK_FILES for m in c.METHODS])
        self.assertEqual([r.status for r in results], [PASS, FAIL] + [PASS] * (len(self.tried) - 1))

    def test_unread_policy_stops_the_rest(self):
        for policies, status in (({}, FAIL), ({c.POLICY_NAME: ("", "")}, FAIL), ({"인쇄 로그": ("사용", "-")}, WARNING)):
            self.policies = policies
            results = self.run_batch().entries[0].run.results
            self.assertEqual(results[0].status, status)
            self.assertEqual({r.status for r in results[1:]}, {NOT_TESTED})
        self.assertEqual(self.tried, [])

    def test_step_names(self):
        self.assertEqual(c.step_names(["a.xlsx", "b.txt"]), ["엑셀", "메모장"])
        self.assertEqual(c.step_names(["a.xlsx", "b.xlsx", "c.DOCX"]), ["a", "b", "워드"])


if __name__ == "__main__":
    unittest.main()
