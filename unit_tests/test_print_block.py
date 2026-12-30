"""인쇄 제어 판정 확인. 팝업 문구는 VM의 기능 모니터링 기록(2026-12-30 15:23)에서 가져왔으며, 화면을 조작하지 않는다."""
import threading
import unittest
from pathlib import Path
from unittest import mock

import config
import main
from tests import print_block_test as p
from tests.base import FAIL, PASS, WARNING

POPUP = ("인쇄 제어 정책 또는 문서보안등급별 사용자 권한 정책에 의하여 인쇄가 금지되었습니다."
         "    프로세스 : EXCEL.EXE(1448)    프린터 : Microsoft Print To PDF")


class JudgeTest(unittest.TestCase):
    def test_blocked(self):
        status, actual, *_ = p.judge(POPUP, False, 1448)
        self.assertEqual(status, PASS)
        self.assertIn("Microsoft Print To PDF", actual)

    def test_save_window_means_not_blocked(self):
        for popup in ("", POPUP):       # 안내가 떴어도 저장 창까지 열리면 막힌 것이 아니다.
            status, actual, cause = p.judge(popup, True, 1448)
            self.assertEqual((status, cause), (FAIL, "인쇄가 막히지 않음"))
            self.assertIn("등록", actual)

    def test_popup_of_other_print_is_not_pass(self):
        for popup in (POPUP.replace("EXCEL.EXE", "WINWORD.EXE"), POPUP.replace("1448", "14480"),
                      POPUP.replace("Microsoft Print To PDF", "Fax"), "알 수 없는 안내"):
            self.assertEqual(p.judge(popup, False, 1448)[0], WARNING, popup)

    def test_nothing_shown(self):
        status, actual, _ = p.judge("", False, 1448, "[Microsoft Excel] 오류")
        self.assertEqual(status, WARNING)
        self.assertIn("[Microsoft Excel] 오류", actual)


class WiringTest(unittest.TestCase):
    def test_button_runs_without_plan(self):
        action = dict(b for _, buttons in main.CATEGORIES for b in buttons)["인쇄 제어"]
        self.assertEqual(action, "start_print_block")
        self.assertTrue(callable(getattr(main.MainWindow, action)))
        with mock.patch.object(main.policy_test, "load_plan", side_effect=AssertionError):
            item, _note = main.batch_item("인쇄 제어", action)
            steps = item.build(threading.Event(), lambda: None)
        self.assertEqual([s.name for s in steps], ["파일실행", "인쇄화면", "프린터선택", "인쇄차단확인", "엑셀종료"])

    def test_independent_of_print_watermark(self):
        """별개의 테스트이다. 한쪽을 고쳐도 다른 쪽이 바뀌지 않게 서로 가져다 쓰지 않는다."""
        tests = Path(p.__file__).parent
        self.assertNotIn("watermark", (tests / "print_block_test.py").read_text(encoding="utf-8").lower())
        self.assertNotIn("print_block", (tests / "watermark_test.py").read_text(encoding="utf-8").lower())
        self.assertEqual(p.PrintBlockTest.file_setting, "PRINT_BLOCK_FILE")
        self.assertEqual(config.PRINT_BLOCK_FILE, config.TEST_FILE)


if __name__ == "__main__":
    unittest.main()
