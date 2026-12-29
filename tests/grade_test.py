"""문서보안등급 테스트: 파일에 등급을 지정하고, 열 때 취급 권한 알림이 뜨는지 확인한다.

1등급문서.xlsx에는 1등급, 2등급문서.pptx에는 2등급을 지정한다. 일반문서.docx는 등급 없이 두고 알림이 없는지 본다.
창 제목과 요소 이름은 VM의 UI 진단 결과(2026-12-29 15:07)에서 확인했다.
"""
import re
import time
from pathlib import Path

import config
from automation import explorer, guide_shot, test_data, uia
from automation.screenshot import wait_settled
from automation.ui_inspect import visible_windows
from automation.window_control import DIALOG_CLASS, find_button, is_open, wait_until, window_texts
from tests.base import PASS, WARNING, Step, StepFailed
from tests.common import FileMenuTest

TEST_NAME = "문서보안등급"
MENU_PARENT, MENU_ITEM = "파일 관리", "문서 보안등급 설정"
WINDOW_TITLE = "문서 보안등급 설정"
WARNING_TITLE = re.compile(r"'(.+)' 보안 문서 열기")
NO_GRADE = "등급 없음"
CLOUDOC, OFFICE = ("plusdrive.exe",), ("excel.exe", "powerpnt.exe", "winword.exe")

# config.py에 GRADE_FOLDER가 없으면 테스트 폴더 아래의 '문서보안등급' 폴더를 쓴다.
FOLDER = getattr(config, "GRADE_FOLDER", str(Path(config.TEST_FOLDER) / "문서보안등급"))
GRADED = (("1등급문서.xlsx", "1등급"), ("2등급문서.pptx", "2등급"))
PLAIN = "일반문서.docx"
FILE_NAMES = (*(name for name, _ in GRADED), PLAIN)

ID_APPLY = "ApplyBtn"
# 취급 권한 알림에서 권한이 적힌 글자의 컨트롤 번호
PERMISSION_IDS = {str(n) for n in (7162, 7163, 7164, 7165, 7166, 7167, 7168, 7181)}

APPLY_TIMEOUT = 60      # 등급 적용을 기다리는 최대 시간(초)
ICON_WAIT = 5           # 아이콘이 저절로 바뀌기를 기다리는 시간(초). 그대로이면 F5를 한 번 누른다.
OPEN_TIMEOUT = 60       # 알림이나 문서가 열리기를 기다리는 최대 시간(초)
WATCH = 5               # 일반 문서가 열린 뒤 늦게 뜨는 알림이 있는지 지켜보는 시간(초)
BM_CLICK = 0x00F5


def windows_of(names) -> list[dict]:
    return [w for w in visible_windows() if w["exe"].lower().rsplit("\\", 1)[-1] in names]


def grade_windows() -> list[int]:
    return [w["handle"] for w in windows_of(CLOUDOC) if w["title"] == WINDOW_TITLE]


def warning_windows() -> list[dict]:
    """'<등급>' 보안 문서 열기 (취급 권한 알림) 창."""
    return [w for w in windows_of(CLOUDOC) if w["class"] == DIALOG_CLASS and WARNING_TITLE.fullmatch(w["title"])]


def document_windows(path: Path) -> list[int]:
    """path를 연 Office 창. 제목은 '1등급문서.xlsx - Excel' 또는 '1등급문서 - Excel'."""
    pattern = re.compile(rf"{re.escape(path.stem)}({re.escape(path.suffix)})?(\s.*)?", re.I)
    return [w["handle"] for w in windows_of(OFFICE) if pattern.fullmatch(w["title"])]


class GradeTest(FileMenuTest):
    def __init__(self, stop_event, get_run):
        super().__init__(stop_event, get_run)
        self.folder = Path(FOLDER)
        self.window = 0             # '문서 보안등급 설정' 창
        self.old_icon = None        # 등급을 지정하기 전의 파일 아이콘

    def steps(self) -> list[Step]:
        steps = [Step("등급파일준비", f"문서보안등급 폴더에 {', '.join(FILE_NAMES)}가 있음", self.prepare_files)]
        for name, grade in GRADED:
            steps += [
                Step(f"메뉴_{grade}", f"{name}의 '{MENU_PARENT}' 아래에 '{MENU_ITEM}'이 있음", lambda n=name: self.open_menu(n)),
                Step(f"지정_{grade}", f"변경 후 보안등급을 {grade}으로 적용하면 오류 없이 창이 닫힘", lambda g=grade: self.set_grade(g)),
                Step(f"아이콘_{grade}", "파일 아이콘이 저절로 또는 새로 고침 한 번으로 바뀜", lambda g=grade: self.check_icon(g)),
            ]
        steps += [Step(f"열기_{grade}", f"'{grade}' 취급 권한 알림이 뜨고 [예]를 누르면 문서가 열림",
                       lambda n=name, g=grade: self.open_graded(n, g)) for name, grade in GRADED]
        return [*steps, Step("일반문서열기", "취급 권한 알림 없이 문서가 열림", self.open_plain)]

    # --- 1. 예시 파일 ---
    def prepare_files(self):
        if not explorer.on_cloudoc_drive(self.folder):
            raise StepFailed("테스트 경로 오류", f"GRADE_FOLDER는 Y: 또는 Z: 경로여야 함: {self.folder}")
        if not Path(self.folder.anchor).exists():
            raise StepFailed("드라이브 없음", f"{self.folder.drive} 드라이브가 보이지 않음. ClouDoc 로그인 상태를 확인하세요")
        opened = [n for n in FILE_NAMES if document_windows(self.folder / n)]
        if grade_windows() or warning_windows() or opened:
            raise StepFailed("창 중복", f"'{WINDOW_TITLE}' 창, 보안 문서 알림 또는 테스트 문서({', '.join(opened) or '없음'})가 "
                             "이미 열려 있음. 닫고 다시 실행하세요")
        created = []
        try:
            self.folder.mkdir(parents=True, exist_ok=True)
        except OSError as error:
            raise StepFailed("테스트 데이터 생성 실패", f"{self.folder}를 만들지 못함: {error}") from error
        for name in FILE_NAMES:
            if not (self.folder / name).exists():       # 이미 있는 파일은 덮어쓰지 않는다.
                test_data.create_file(self.folder / name)
                created.append(name)
        return PASS, f"{self.folder}: 생성 {', '.join(created) or '없음'} (나머지는 이미 있음)"

    def select_item(self) -> None:
        """파일이 모두 같은 폴더에 있으므로, 처음에 연 탐색기 창 하나를 계속 쓴다."""
        with self.recorder.action("파일 선택", str(self.file)):
            window = explorer.select_file(self.file, self.timeout, self.stop_event, self.explorer_window)
        if not window:
            raise StepFailed("파일 선택 실패", f"탐색기에서 선택되지 않음: {self.file}")
        if window != self.explorer_window:
            guide_shot.resize(window)
        self.explorer_window = window

    # --- 등급 설정 창 ---
    def screen_text(self) -> str:
        return " / ".join(uia.texts(self.window))[:500] if is_open(self.window) else "창이 닫힘"

    def row(self):
        """파일 목록에서 self.file의 줄. 다른 파일이 함께 있으면 None."""
        rows = uia.elements(self.window, "DataItem")
        return rows[0] if len(rows) == 1 and self.file.name in uia.texts(rows[0]) else None

    def grades(self) -> tuple[str, str]:
        """(현재 보안등급, 변경 후 보안등급). 줄은 체크 상자, 파일명, 현재, 변경 후, ... 순서의 칸으로 되어 있다."""
        cells = [" ".join(uia.name_of(t) for t in cell.descendants(control_type="Text")).strip()
                 for cell in self.row().children() if cell.element_info.control_type == "Custom"]
        return cells[2], cells[3]

    def combo(self):
        return uia.only([c for c in uia.elements(self.window, "ComboBox") if c.is_enabled()])

    def open_window(self) -> None:
        self.click_menu(MENU_ITEM)
        self.window = self.wait(lambda: uia.only([h for h in grade_windows() if uia.by_id(h, ID_APPLY)])) or 0
        if not self.window:
            raise StepFailed("보안등급 화면 미표시", f"'{WINDOW_TITLE}' 창이 열리지 않음")
        if not self.wait(self.row, 10):
            raise StepFailed("대상 파일 다름", f"목록이 {self.file.name} 하나가 아님. 화면: {self.screen_text()}")

    def choose(self, grade: str):
        """파일을 체크하고 변경 후 보안등급에서 grade를 고른다. (줄, 선택 상자)를 돌려준다."""
        box = uia.only(uia.elements(self.row(), "CheckBox"))
        if not box:
            raise StepFailed("화면 구성 다름", f"파일의 체크 상자를 찾지 못함. 화면: {self.screen_text()}")
        with self.recorder.action("파일 선택", self.file.name):
            uia.set_checked(box)
        combo = self.wait(self.combo, 10)
        if not combo:
            raise StepFailed("화면 구성 다름", "파일을 선택했지만 '변경 후 보안등급'을 고를 수 없음")
        with self.recorder.action("선택", f"변경 후 보안등급: {grade}"):
            combo.iface_expand_collapse.Expand()
            time.sleep(0.5)
            names = [i for i in combo.descendants(control_type="ListItem")]
            # 항목의 이름은 '[1, 1등급]' 형태이다.
            item = uia.only([i for i in names if re.fullmatch(rf"\[\d+, {re.escape(grade)}\]", uia.name_of(i))])
            if item:
                uia.select(item)
            combo.iface_expand_collapse.Collapse()
        if not item:
            raise StepFailed("보안등급 없음", f"'{grade}'이 목록에 없음. 목록: {', '.join(map(uia.name_of, names)) or '없음'}")
        if not self.wait(lambda: self.grades()[1] == grade, 5):
            raise StepFailed("보안등급 선택 실패", f"변경 후 보안등급이 다름: {self.grades()[1] or '비어 있음'}")
        return self.row(), combo

    def apply(self) -> None:
        before = {w["handle"] for w in visible_windows()}
        button = uia.by_id(self.window, ID_APPLY)
        if not button or not button.is_enabled():
            raise StepFailed("버튼 비활성", f"[적용]을 누를 수 없음. 화면: {self.screen_text()}")
        with self.recorder.action("클릭", "적용"):
            guide_shot.bring_to_front(self.window)
            button.click_input()

        def popups():
            return [w for w in windows_of(CLOUDOC) if w["handle"] not in before and w["title"]]

        if not self.wait(lambda: popups() or not is_open(self.window), APPLY_TIMEOUT):
            raise StepFailed("보안등급 적용 실패", f"{APPLY_TIMEOUT}초 안에 창이 닫히지 않음. 화면: {self.screen_text()}")
        # 창이 닫힌 뒤 늦게 뜨는 오류 창까지 확인한다.
        others = wait_until(popups, 1.5, self.stop_event)
        if others:
            raise StepFailed("보안등급 적용 실패", "적용 후 창이 표시됨: "
                             + " / ".join(f"[{w['title']}] {window_texts(w['handle'])}" for w in others))

    # --- 등급 지정 ---
    def read_icon(self):
        guide_shot.bring_to_front(self.explorer_window)
        wait_settled()
        return guide_shot.row_icon(self.explorer_window, self.file)

    def open_menu(self, name: str):
        self.file = self.folder / name
        self.select_item()
        self.open_context_menu(MENU_PARENT)
        self.click_menu(MENU_PARENT)
        if not self.wait(lambda: explorer.find_menu_item(MENU_ITEM), 10):
            raise StepFailed("메뉴 없음", f"'{MENU_ITEM}' 메뉴를 찾지 못함. 표시된 메뉴: {explorer.menu_names()}")
        self.open_window()
        current, note = self.grades()[0], ""
        if current != NO_GRADE:     # 다시 실행한 경우: 등급을 없앤 뒤 처음부터 지정해야 결과를 확인할 수 있다.
            self.choose(NO_GRADE)
            self.apply()
            note = f" (이전 실행에서 지정된 {current}을 먼저 해제함)"
        else:
            with self.recorder.action("창 닫기", WINDOW_TITLE):
                uia.press(uia.by_id(self.window, "CancelBtn"))
            if not self.wait(lambda: not is_open(self.window), 10):
                raise StepFailed("화면 전환 실패", f"'{WINDOW_TITLE}' 창이 닫히지 않음")
        guide_shot.bring_to_front(self.explorer_window)
        explorer.refresh(self.explorer_window)
        time.sleep(1.5)
        self.select_item()
        self.old_icon = self.read_icon()
        result = self.open_submenu(MENU_PARENT, MENU_ITEM)
        return PASS, result + note

    def set_grade(self, grade: str):
        self.open_window()
        current = self.grades()[0]
        if current != NO_GRADE:
            raise StepFailed("이미 지정된 등급", f"현재 보안등급이 '{NO_GRADE}'이 아님: {current}")
        row, combo = self.choose(grade)
        wait_settled()
        self.shoot_window(f"파일을 선택하고 변경 후 보안등급에서 [{grade}]을 고른 뒤 [적용] 버튼을 누릅니다.",
                          self.window, row, combo, uia.by_id(self.window, ID_APPLY))
        self.apply()
        return PASS, f"{self.file.name}: {current} → {grade}"

    def check_icon(self, grade: str):
        def changed():
            try:
                return guide_shot.icon_changed(self.old_icon, self.read_icon())
            except RuntimeError:    # 다른 창에 가려져 있으면 다음 차례에 다시 확인한다.
                return False

        found, how = wait_until(changed, ICON_WAIT, self.stop_event, 1), "저절로 바뀜"
        if not found:
            guide_shot.bring_to_front(self.explorer_window)
            with self.recorder.action("새로 고침", "탐색기에서 F5"):
                explorer.refresh(self.explorer_window)
            found, how = wait_until(changed, ICON_WAIT, self.stop_event, 1), "새로 고침 한 번으로 바뀜"
        self.recorder.guide(f"{grade}을 지정하면 {self.file.name}의 아이콘에 등급 표시가 추가됩니다. "
                            "(보이지 않으면 F5 키를 눌러 새로 고칩니다)",
                            lambda: guide_shot.explorer_view(self.explorer_window, self.file), self.explorer_window)
        if not found:       # 등급이 적용됐는지는 파일을 열 때 확인하므로 멈추지 않는다.
            return WARNING, "새로 고침 한 번 뒤에도 아이콘이 바뀐 것을 확인하지 못함. 캡처를 확인하세요", "아이콘 변화 없음"
        return PASS, f"파일 아이콘이 {how}"

    # --- 파일 열기 ---
    def double_click(self) -> None:
        self.select_item()
        guide_shot.bring_to_front(self.explorer_window)
        row = self.wait(lambda: guide_shot.find_row(guide_shot.explorer_rows(uia.elements(self.explorer_window)), self.file), 5)
        if not row:
            raise StepFailed("파일 선택 실패", f"탐색기에서 {self.file.name}을 찾지 못함")
        # 이미 선택된 파일의 이름을 누르면 이름 바꾸기가 시작될 수 있어, 이름 왼쪽의 아이콘을 누른다.
        cells = [c for c in row.children() if c.element_info.automation_id == "System.ItemNameDisplay"]
        area = row.rectangle()
        icon = cells[0].rectangle().left - area.left if cells else 0
        if icon < 10:
            raise StepFailed("화면 구성 다름", f"{self.file.name}의 아이콘 위치를 읽지 못함")
        with self.recorder.action("더블클릭", self.file.name):
            row.double_click_input(coords=(icon // 2, area.height() // 2))

    def close_document(self) -> None:
        import win32con
        import win32gui
        for handle in document_windows(self.file):
            with self.recorder.action("창 닫기", self.file.name):
                win32gui.PostMessage(handle, win32con.WM_CLOSE, 0, 0)
        if not self.wait(lambda: not document_windows(self.file)):
            raise StepFailed("화면 전환 실패", f"{self.file.name} 창이 닫히지 않음")

    def open_graded(self, name: str, grade: str):
        import win32gui
        self.file = self.folder / name
        self.double_click()
        shown = self.wait(lambda: warning_windows() or document_windows(self.file), OPEN_TIMEOUT)
        warnings = warning_windows()
        if not warnings:
            if shown:
                self.close_document()
                raise StepFailed("취급 권한 알림 없음", f"알림 없이 {name}이 열림")
            raise StepFailed("문서 열기 실패", f"{OPEN_TIMEOUT}초 안에 알림도 문서도 열리지 않음")
        dialog, title = warnings[0]["handle"], warnings[0]["title"]
        wait_settled()
        message, yes = window_texts(dialog), find_button(dialog, "예")
        permissions = [uia.name_of(t) for t in uia.elements(dialog, "Text") if t.element_info.automation_id in PERMISSION_IDS]
        self.shoot_window("취급 권한을 확인하고 [예] 버튼을 누르면 문서가 열립니다.", dialog, yes)
        if len(warnings) != 1 or WARNING_TITLE.fullmatch(title)[1] != grade or f"'{name}'" not in message or not yes:
            raise StepFailed("취급 권한 알림 다름", f"'{grade}', '{name}'의 알림이 아님. 표시된 창: [{title}] {message}")
        with self.recorder.action("클릭", "예"):
            win32gui.PostMessage(yes, BM_CLICK, 0, 0)
        if not self.wait(lambda: document_windows(self.file), OPEN_TIMEOUT):
            raise StepFailed("문서 열기 실패", f"[예]를 눌렀지만 {OPEN_TIMEOUT}초 안에 {name}이 열리지 않음")
        # 화면 캡처가 금지된 등급이면 문서 창은 캡처에 나오지 않으므로, 열린 창의 제목으로 확인한다.
        opened = win32gui.GetWindowText(document_windows(self.file)[0])
        time.sleep(1.5)
        self.close_document()
        return PASS, f"[{title}] 알림 확인 ({', '.join(permissions)}) → [예] → '{opened}' 열림"

    def open_plain(self):
        import win32gui
        self.file = self.folder / PLAIN
        self.double_click()
        shown = self.wait(lambda: warning_windows() or document_windows(self.file), OPEN_TIMEOUT)
        if not shown:
            raise StepFailed("문서 열기 실패", f"{OPEN_TIMEOUT}초 안에 {PLAIN}이 열리지 않음")
        warning = warning_windows() or wait_until(warning_windows, WATCH, self.stop_event)
        if warning:
            self.shoot_window("등급이 없는 문서인데 취급 권한 알림이 표시되었습니다.", warning[0]["handle"])
            raise StepFailed("취급 권한 알림 표시됨", f"등급이 없는 문서에 알림이 뜸: [{warning[0]['title']}] {window_texts(warning[0]['handle'])}")
        windows = document_windows(self.file)
        if not windows:
            raise StepFailed("문서 열기 실패", f"{PLAIN} 창이 열렸다가 닫힘")
        opened = win32gui.GetWindowText(windows[0])
        guide_shot.resize(windows[0])
        self.recorder.guide("등급이 없는 문서는 취급 권한 알림 없이 바로 열립니다.",
                            lambda: {"areas": [guide_shot.window_rect(windows[0])]}, windows[0])
        self.close_document()
        return PASS, f"알림 없이 '{opened}' 열림 (열린 뒤 {WATCH}초 동안 지켜봄)"


def build_steps(stop_event, get_run) -> list[Step]:
    return GradeTest(stop_event, get_run).steps()
