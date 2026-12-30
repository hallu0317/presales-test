"""스크린 워터마크 판정 확인. 가짜 정책 목록과 직접 만든 그림을 쓰며, 화면을 조작하지 않는다."""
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
from automation import agent_tray, pdf_page
from tests import batch, report
from tests import screen_watermark_test as w
from tests.base import FAIL, NOT_TESTED, PASS, WARNING, StepFailed

SIZE = (1918, 880)
KNOWN = {"계정": ["test01"], "날짜": ["20261230"]}


def screen(text="", color=200, background="white"):
    page = Image.new("RGB", SIZE, background)
    if text:
        mask = Image.new("L", (1000, 60))
        ImageDraw.Draw(mask).text((5, 5), text, fill=255, font_size=42)
        mask = mask.rotate(-45, expand=True)
        page.paste((color,) * 3, (500, 60), mask)
    return page


class JudgeTest(unittest.TestCase):
    def judge(self, image, overlay=True, text=""):
        with mock.patch.object(pdf_page, "read_text", lambda _: text):
            return w.judge(image, overlay, KNOWN)[0]

    def test_text_is_confirmed(self):
        self.assertEqual(self.judge(screen("test01"), text="PC TESTO1 2O261230"), PASS)

    def test_faint_watermark_is_read(self):
        status, actual, *_ = w.judge(screen("PC01 20261230 1055", color=244), True, KNOWN)       # 실제 글자 인식
        self.assertEqual(status, PASS, actual)

    def test_unreadable_is_not_pass(self):
        self.assertEqual(self.judge(screen("logo"), text="Windows"), WARNING)
        with mock.patch.object(pdf_page, "read_text", side_effect=pdf_page.PdfError("x")):
            self.assertEqual(w.judge(screen("logo"), True, KNOWN)[0], WARNING)

    def test_nothing_on_white(self):
        self.assertEqual(self.judge(screen(), overlay=False), FAIL)
        self.assertEqual(self.judge(screen(), overlay=True), WARNING)       # 캡처에서만 빠졌을 수 있다.

    def test_blocked_or_covered_screen(self):
        for background in ("black", "gray"):
            self.assertEqual(self.judge(screen(background=background), overlay=False), WARNING)

    def test_empty_setting_does_not_match(self):
        self.assertEqual(w.judge(screen("logo"), True, {"계정": [""], "IP": []})[0], WARNING)


class PolicyTest(unittest.TestCase):
    """정책 이름은 환경마다 다르므로 '-'인지만 본다."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.policies, self.shown = {}, 0

        def watermark(_):
            self.shown += 1
            return PASS, "보임"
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
                      mock.patch.object(w.ScreenWatermarkTest, "check_watermark", watermark)):
            patch.start()
            self.addCleanup(patch.stop)

    def run_batch(self):
        item, _note = main.batch_item("스크린 워터마크", "start_screen_watermark")
        run = batch.BatchRun([item], threading.Event(), on_log=lambda _: None)
        run.execute()
        return run

    def test_not_applied_is_not_failure(self):
        self.policies = {w.POLICY_NAME: ("-", "-")}
        run = self.run_batch()
        results = run.entries[0].run.results
        self.assertEqual([(r.status, r.cause) for r in results], [(PASS, w.CAUSE_NOT_APPLIED), (NOT_TESTED, "")])
        self.assertEqual((self.shown, run.remaining()), (0, []))        # 이어서 진행에서 다시 하지 않는다.
        lines = main.report_lines(run, "")
        self.assertEqual((lines[0].category, lines[0].status), ("DiskLock Plus", NOT_TESTED))
        text = report.report_html("t", lines, [], 1, run.folder)
        self.assertIn("미실행 (정책 미적용)", text)
        self.assertIn("[정책 미적용] 정책 미적용 계정", text)
        self.assertIn("[정책 미적용]", run.report.read_text(encoding="utf-8"))

    def test_any_policy_name_is_applied(self):
        for name in ("02", "텍스트 워터마크", "0000. 모두허용"):
            self.policies = {w.POLICY_NAME: (name, "2026-09-23, 오전 10:14:08")}
            self.assertEqual([r.status for r in self.run_batch().entries[0].run.results], [PASS, PASS], name)
        self.assertEqual(self.shown, 3)

    def test_unread_policy_is_not_taken_as_not_applied(self):
        for policies, status in (({}, FAIL), ({w.POLICY_NAME: ("", "")}, FAIL), ({"인쇄 로그": ("사용", "-")}, WARNING)):
            self.policies = policies
            results = self.run_batch().entries[0].run.results
            self.assertEqual((results[0].status, results[1].status), (status, NOT_TESTED))
            self.assertNotEqual(results[0].cause, w.CAUSE_NOT_APPLIED)


class TrayTest(unittest.TestCase):
    """메뉴를 어떤 순서로 여는지 확인한다."""

    def open(self, names, by_message, by_mouse):
        item = object()
        with mock.patch.multiple(agent_tray, icon_name=lambda: "DEMO", close_policy=lambda _: True, close_menus=mock.DEFAULT,
                                 open_menu_by_message=by_message, open_menu_by_mouse=by_mouse, policy_windows=lambda: [9]), \
                mock.patch.multiple(agent_tray.uia, elements=lambda *_: names, name_of=lambda n: n, press=mock.DEFAULT,
                                    button=lambda *_: item if "정책 보기..." in names else None):
            return agent_tray.open_policy(threading.Event())

    def test_mouse_is_the_last_way(self):
        names, none, menu = ["정책 보기..."], mock.Mock(return_value=None), mock.Mock(return_value=5)
        self.assertEqual(self.open(names, menu, none), (9, True))
        none.assert_not_called()
        self.assertEqual(self.open(names, none, menu), (9, False))
        with self.assertRaises(StepFailed):
            self.open(names, none, none)

    def test_logged_out(self):
        menu = mock.Mock(return_value=5)
        with self.assertRaises(StepFailed) as caught:
            self.open(["서버 접속...", "정책 보기..."], menu, menu)
        self.assertEqual(caught.exception.cause, "로그인 안 됨")


if __name__ == "__main__":
    unittest.main()
