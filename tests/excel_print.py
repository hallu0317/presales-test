"""Excel 문서를 열어 인쇄를 누르기까지의 공통 동작. 인쇄하는 테스트마다 이 클래스를 바탕으로 따로 만든다.

창 제목과 요소 이름은 VM의 기능 모니터링 기록(2026-12-30 09:56, 15:23)에서 확인했다.
"""
import time

import config
from automation import guide_shot, uia
from automation.ui_inspect import visible_windows
from automation.window_control import find_dialogs, is_open
from tests.base import PASS, StepFailed, require_box
from tests.common import FileMenuTest, close_window, document_windows, windows_of

PRINTER = "Microsoft Print to PDF"
EXCEL = "excel.exe"
ID_FILE_TAB, ID_PRINT_PANEL = "FileTabButton", "GroupPrintSettings"
SAVE_TITLE, PRINTING_TITLE = "다음 이름으로 프린터 출력 저장", "인쇄 중"
ID_CANCEL = 2           # 저장 창의 [취소]
BM_CLICK = 0x00F5

OPEN_TIMEOUT = 60       # 문서가 열리기를 기다리는 최대 시간(초)
PRINT_TIMEOUT = 60      # 인쇄의 결과(저장 창, PDF 등)를 기다리는 최대 시간(초)


class ExcelPrintTest(FileMenuTest):
    def __init__(self, stop_event, get_run):
        super().__init__(stop_event, get_run)
        self.window = 0         # 테스트가 연 문서의 Excel 창

    # --- 공통 도우미 ---
    def click(self, element, name: str) -> None:
        if not element:
            raise StepFailed("화면 구성 다름", f"Excel에서 [{name}]을(를) 찾지 못함. 화면: {self.screen_text()}")
        try:
            guide_shot.bring_to_front(self.window)
        except RuntimeError as error:
            raise StepFailed("창 조작 실패", f"[{name}]을(를) 누르지 않음: {error}") from error
        with self.recorder.action("클릭", name):
            element.click_input()

    def screen_text(self) -> str:
        return " / ".join(uia.texts(self.window))[:300] if is_open(self.window) else "창이 닫힘"

    def panel(self):
        """인쇄 화면의 왼쪽 부분 ([인쇄] 버튼과 프린터 목록이 있는 곳)."""
        return uia.by_id(self.window, ID_PRINT_PANEL)

    def printer_box(self):
        panel = self.panel()
        return uia.only([c for c in uia.elements(panel, "ComboBox") if uia.name_of(c) == "프린터"]) if panel else None

    def printer(self) -> str:
        box = self.printer_box()
        try:
            return (box.iface_value.CurrentValue or "") if box else ""
        except Exception:       # 화면이 바뀌는 중
            return ""

    # --- 파일 실행 ---
    def find_file(self) -> None:
        self.file = require_box(getattr(config, self.file_setting), self.file_setting)
        if self.file.suffix.lower() != ".xlsx" or not self.file.is_file():
            raise StepFailed("테스트 파일 없음", f"config_local.py의 {self.file_setting}에 있는 xlsx 파일이 필요함: {self.file}")

    def check_closed(self) -> None:
        if document_windows(self.file) or find_dialogs(SAVE_TITLE, EXCEL):
            raise StepFailed("창 중복", f"{self.file.name} 또는 '{SAVE_TITLE}' 창이 이미 열려 있음. 닫고 다시 실행하세요")

    def open_excel(self):
        self.get_run().cleanup = self.close_leftover
        self.double_click()
        self.window = self.wait(lambda: uia.only(document_windows(self.file)), OPEN_TIMEOUT) or 0
        if not self.window:
            raise StepFailed("문서 열기 실패", f"{OPEN_TIMEOUT}초 안에 {self.file.name}이 열리지 않음")
        guide_shot.resize(self.window)
        if not self.wait(lambda: uia.by_id(self.window, ID_FILE_TAB), OPEN_TIMEOUT):
            raise StepFailed("화면 구성 다름", f"Excel에서 [파일] 탭을 찾지 못함. 화면: {self.screen_text()}")
        self.shoot_window(f"{self.file.name} 파일을 열고 [파일] 탭을 누릅니다.", self.window, uia.by_id(self.window, ID_FILE_TAB))
        return PASS, f"열림: {self.file}"

    # --- 인쇄 화면과 프린터 ---
    def open_print(self):
        self.click(uia.by_id(self.window, ID_FILE_TAB), "파일")
        menu = self.wait(lambda: uia.button(self.window, "인쇄", "ListItem"))
        if menu:
            self.shoot_window("왼쪽 메뉴에서 [인쇄]를 누릅니다.", self.window, menu)
        self.click(menu, "인쇄 메뉴")
        if not self.wait(self.printer):
            raise StepFailed("인쇄 화면 미표시", f"프린터 목록이 보이지 않음. 화면: {self.screen_text()}")
        return PASS, f"인쇄 화면 표시됨 (처음 선택된 프린터: {self.printer()})"

    def printer_items(self) -> list:
        """펼친 프린터 목록에서 PRINTER. 목록은 Excel 창 안이나 별도의 작은 창에 그려진다."""
        import win32process
        process = win32process.GetWindowThreadProcessId(self.window)[1]
        found = {}
        for window in [w for w in visible_windows() if w["pid"] == process]:
            for item in uia.elements(window["handle"], "ListItem"):
                if uia.name_of(item).startswith(PRINTER):
                    found[tuple(item.element_info.runtime_id)] = item
        return list(found.values())

    def choose_printer(self):
        self.click(self.printer_box(), "프린터 목록")
        item = self.wait(lambda: uia.only(self.printer_items()), 10)
        if not item:
            raise StepFailed("프린터 없음", f"프린터 목록에 {PRINTER}가 없음. Windows의 프린터 설정을 확인하세요")
        self.recorder.guide(f"프린터 목록에서 [{PRINTER}]를 선택합니다.", lambda: {
            "areas": [guide_shot.window_rect(self.window)], "marks": [guide_shot.rect_of(item)]})
        with self.recorder.action("선택", PRINTER):
            item.click_input()
        if not self.wait(lambda: self.printer() == PRINTER, 10):
            raise StepFailed("프린터 선택 실패", f"선택된 프린터가 다름: {self.printer() or '읽지 못함'}")
        return PASS, f"선택됨: {PRINTER}"

    def press_print(self) -> None:
        """인쇄 화면에서 PRINTER가 선택되어 있을 때만 [인쇄]를 누른다."""
        panel = self.panel()
        button = uia.button(panel, "인쇄") if panel else None
        if self.printer() != PRINTER or not button:
            raise StepFailed("화면 구성 다름", f"{PRINTER}가 선택된 인쇄 화면이 아님. 화면: {self.screen_text()}")
        self.shoot_window("[인쇄] 버튼을 누릅니다.", self.window, button)
        self.click(button, "인쇄")

    # --- 저장 창 ---
    def save_dialog(self) -> int:
        return uia.only(find_dialogs(SAVE_TITLE, EXCEL)) or 0

    @staticmethod
    def controls(dialog: int, class_name: str) -> list[int]:
        """저장 창에서 화면에 보이는 class_name 종류의 컨트롤들."""
        import win32gui
        found = []

        def collect(handle, _):
            if win32gui.GetClassName(handle) == class_name and win32gui.IsWindowVisible(handle):
                found.append(handle)
            return True

        win32gui.EnumChildWindows(dialog, collect, None)
        return found

    def dialog_item(self, dialog: int, control_id: int, class_name: str) -> int | None:
        """저장 창의 컨트롤. 주소 표시줄도 번호가 같으므로 종류까지 확인한다."""
        import win32gui
        return uia.only([h for h in self.controls(dialog, class_name) if win32gui.GetDlgCtrlID(h) == control_id])

    # --- Excel 종료 ---
    def close_excel(self):
        """테스트가 연 문서의 창만 닫는다. 사용자가 연 다른 Excel 문서는 그대로 둔다."""
        self.wait(lambda: not self.save_dialog() and not self.printing(), PRINT_TIMEOUT)
        self.close_document()
        left = [w for w in windows_of((EXCEL,)) if w["class"] == "XLMAIN"]
        return PASS, f"{self.file.name} 닫음" + (f" (사용자가 연 Excel 창 {len(left)}개는 그대로 둠)" if left else "")

    # --- 정리 ---
    def close_leftover(self) -> None:
        """실패하거나 중단해서 남은 창을 닫는다. 시작할 때 없었으므로 모두 이 테스트가 연 창이다."""
        import win32gui
        dialog = self.save_dialog()
        cancel = self.dialog_item(dialog, ID_CANCEL, "Button") if dialog else None
        if cancel:
            win32gui.PostMessage(cancel, BM_CLICK, 0, 0)
            time.sleep(1)
        # 인쇄 중에 닫으면 Excel이 종료할 수 없다는 창을 띄우고 멈추므로, 끝나기를 기다린 뒤 닫는다.
        deadline = time.monotonic() + PRINT_TIMEOUT
        while self.printing() and time.monotonic() < deadline:
            time.sleep(0.5)
        for _ in range(8 if self.stop_event.is_set() else 1):   # 파일을 연 직후 중단하면 창이 늦게 뜬다.
            for handle in document_windows(self.file):
                close_window(handle)
            time.sleep(1)
        if document_windows(self.file):
            self.get_run().log(f"{self.file.name} 창이 닫히지 않음. 직접 닫아 주세요")

    @staticmethod
    def printing() -> bool:
        return any(w["title"] == PRINTING_TITLE for w in windows_of((EXCEL,)))
