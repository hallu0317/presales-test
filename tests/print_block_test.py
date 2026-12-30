"""인쇄 제어 테스트: ClouDoc 웹페이지에 등록하지 않은 프린터로 인쇄하면 막히는지 확인한다.

테스트문서1.xlsx 실행 → 인쇄 → Microsoft Print to PDF 선택 → 인쇄 → '인쇄 금지 안내' 팝업 확인 → Excel 종료
창 제목과 문구는 VM의 기능 모니터링 기록(2026-12-30 15:23)에서 확인했다.
"""
import re

from automation import guide_shot, uia
from automation.window_control import find_button, find_dialogs, window_texts
from tests.base import FAIL, PASS, WARNING, Step, StepFailed
from tests.common import windows_of
from tests.excel_print import BM_CLICK, EXCEL, PRINT_TIMEOUT, PRINTER, ExcelPrintTest

TEST_NAME = "인쇄 제어"
POPUP_TITLE, POPUP_PROGRAM = "인쇄 금지 안내", "npSesMon.exe"
ERROR_TITLE, ERROR_CLASS = "Microsoft Excel", "NUIDialog"       # 인쇄가 막힌 뒤 Excel이 띄우는 오류 창
CAUSE_NOT_BLOCKED = "인쇄가 막히지 않음"
AFTER_TIMEOUT = 15      # 안내를 닫은 뒤 Excel이 인쇄를 포기하거나 저장 창을 열기를 기다리는 최대 시간(초)


def judge(popup: str, saving: bool, process: int, others: str = "") -> tuple:
    """인쇄를 누른 뒤의 판정. popup: 안내 팝업의 문구, saving: PDF 저장 창이 열렸는지, process: 인쇄한 Excel의 프로세스 번호"""
    if saving:
        return (FAIL, f"{'안내 팝업은 떴지만 ' if popup else ''}인쇄가 진행되어 PDF 저장 창이 열림. 저장하지 않고 취소함. "
                      f"ClouDoc 웹페이지에 {PRINTER}가 등록되어 있는지, 이 계정에 인쇄 제어 정책이 적용되어 있는지 확인하세요", CAUSE_NOT_BLOCKED)
    if not popup:
        return (WARNING, f"안내 팝업도 PDF 저장 창도 뜨지 않아 판정하지 못함. 새로 뜬 창: {others or '없음'}", "추가 확인 필요")
    ours = re.search(rf"프로세스\s*:\s*{re.escape(EXCEL)}\s*\({process}\)", popup, re.I)
    if not ours or not re.search(rf"프린터\s*:\s*{re.escape(PRINTER)}\s*$", popup, re.I):
        return WARNING, f"안내 팝업의 프로그램이나 프린터가 이번 인쇄와 다름. 캡처를 확인하세요: {popup}", "추가 확인 필요"
    return PASS, f"인쇄가 막히고 '{POPUP_TITLE}' 팝업이 표시됨: {popup}"


class PrintBlockTest(ExcelPrintTest):
    file_setting = "PRINT_BLOCK_FILE"

    def steps(self) -> list[Step]:
        return [
            Step("파일실행", "테스트 파일이 Excel에서 열림", self.open_file),
            Step("인쇄화면", "파일 → 인쇄 화면이 표시됨", self.open_print),
            Step("프린터선택", f"프린터 목록에서 {PRINTER}가 선택됨", self.choose_printer),
            Step("인쇄차단확인", f"인쇄가 막히고 '{POPUP_TITLE}' 팝업이 표시됨", self.check_block),
            Step("엑셀종료", "오류 창을 닫고, 테스트가 연 Excel 문서가 닫힘", self.close_excel),
        ]

    # --- 1. 파일 실행 ---
    def open_file(self):
        self.find_file()
        self.check_closed()
        if self.popups():
            raise StepFailed("창 중복", f"'{POPUP_TITLE}' 팝업이 이미 떠 있음. 닫고 다시 실행하세요")
        return self.open_excel()

    # --- 4. 인쇄 차단 ---
    @staticmethod
    def popups() -> list[int]:
        return find_dialogs(POPUP_TITLE, POPUP_PROGRAM)

    @staticmethod
    def error_boxes() -> list[int]:
        """이 프린터로 인쇄할 수 없다는 Excel의 오류 창. 다른 내용의 창은 건드리지 않는다."""
        return [w["handle"] for w in windows_of((EXCEL,))
                if w["class"] == ERROR_CLASS and w["title"] == ERROR_TITLE and PRINTER in window_texts(w["handle"])]

    def check_block(self):
        import win32process
        process = win32process.GetWindowThreadProcessId(self.window)[1]
        known = self.window_keys()
        self.press_print()
        self.wait(lambda: self.popups() or self.save_dialog(), PRINT_TIMEOUT)
        popups = self.popups()
        text = " / ".join(window_texts(p) for p in popups)
        others = " / ".join(f"[{w['title']}] {window_texts(w['handle'])}" for w in self.new_windows(known))
        if popups:
            # 캡처가 금지된 계정에서는 Excel 자리에 뒤의 다른 창이 찍히므로 팝업만 담는다.
            self.recorder.guide(f"인쇄가 막히고 [{POPUP_TITLE}] 팝업이 표시됩니다.", lambda: {
                "areas": [guide_shot.window_rect(p) for p in popups]})
            self.close_popups()
            # 안내만 뜨고 인쇄는 계속되는 경우를 가려내기 위해, 닫은 뒤의 화면까지 본다.
            self.wait(lambda: self.save_dialog() or self.error_boxes(), AFTER_TIMEOUT)
        saving = self.save_dialog()
        if saving:
            self.shoot_window("인쇄가 막히지 않고 PDF 저장 창이 열렸습니다.", saving)
        return judge(text, bool(saving), process, others)

    def close_popups(self) -> None:
        import win32gui
        for popup in self.popups():
            button = find_button(popup, "확인")
            if button:
                with self.recorder.action("클릭", f"{POPUP_TITLE} 확인"):
                    win32gui.PostMessage(button, BM_CLICK, 0, 0)
        if not self.wait(lambda: not self.popups(), 5):
            raise StepFailed("화면 전환 실패", f"'{POPUP_TITLE}' 팝업이 닫히지 않음. 직접 닫아 주세요")

    # --- 5. Excel 종료 ---
    def close_error_boxes(self) -> None:
        for box in self.error_boxes():
            button = uia.button(box, "확인")
            if button:
                with self.recorder.action("클릭", "Excel 인쇄 오류 확인"):
                    uia.press(button)

    def close_excel(self):
        self.close_error_boxes()
        return super().close_excel()

    # --- 정리 ---
    def close_leftover(self) -> None:
        """남은 팝업과 오류 창을 먼저 닫는다. 오류 창이 있으면 Excel 문서가 닫히지 않는다."""
        import win32gui
        for popup in self.popups():
            button = find_button(popup, "확인")
            if button:
                win32gui.PostMessage(button, BM_CLICK, 0, 0)
        self.close_error_boxes()
        super().close_leftover()


def build_steps(stop_event, get_run) -> list[Step]:
    return PrintBlockTest(stop_event, get_run).steps()
