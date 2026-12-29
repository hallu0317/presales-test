"""반출 신청 테스트 (신청자 측).

파일 선택, 반출 신청, 반출함(DOC_EXPORT)의 파일 생성 확인까지 자동으로 진행한다.
주의: 실제 반출 신청이 서버에 등록된다.
"""
import re
import time
from datetime import datetime, timedelta
from pathlib import Path

import config
from automation import drives, explorer, guide_shot, test_data
from automation.screenshot import wait_settled
from automation.ui_inspect import read_tree
from automation.window_control import (DIALOG_CLASS, control, find_button, find_control,
                                       find_dialogs, is_open, list_rows, wait_until, window_texts)
from tests.base import PASS, WARNING, Step, StepFailed, StopRequested, require_box
from tests.common import FileMenuTest

TEST_NAME = "반출 신청"
DIALOG_TITLE = MENU_NAME = "반출 신청"

# VM의 UI 진단 결과(2026-12-28, Windows 10)에서 확인한 컨트롤 ID
ID_APPROVER, ID_FILE_LIST, ID_SUBMIT = 9310, 9108, 1

# config.py에 값이 없는 이전 설정 파일도 그대로 쓸 수 있게 기본값을 둔다.
APPROVAL_METHOD = getattr(config, "APPROVAL_METHOD", "후결재")
# 반출함은 신청한 파일과 같은 문서함에 생긴다. (부서문서함에서 신청하면 부서문서함\DOC_EXPORT)
EXPORT_BOX = getattr(config, "EXPORT_BOX", drives.split(config.TEST_FILE)[0] + r"\DOC_EXPORT")
# 반출함 폴더 이름 형식. 예: 2026-12-28[17.28.56]
FOLDER_PATTERN = re.compile(r"\d{4}-\d{2}-\d{2}\[\d{2}\.\d{2}\.\d{2}\]")
CLOCK_TOLERANCE = timedelta(minutes=5)  # 서버와 PC의 시계 차이 허용 범위

RESULT_TIMEOUT = 60     # 신청 후 처리를 기다리는 최대 시간(초)
RESULT_SETTLE = 3       # 신청 창이 닫힌 뒤 늦게 뜨는 알림이 있는지 지켜보는 시간(초)
EXPORT_TIMEOUT = 60     # 반출함에 폴더와 파일이 생기기를 기다리는 시간(초)

# Windows 표준 메시지 번호
BM_GETCHECK, BM_CLICK = 0x00F0, 0x00F5


class ExportTest(FileMenuTest):
    def __init__(self, stop_event, get_run):
        super().__init__(stop_event, get_run)
        self.dialog = None
        self.export_box = drives.resolve(EXPORT_BOX)
        self.approver = ""      # 선택한 승인권자 (신청 직전에 다시 확인)
        self.before = set()     # 신청 직전에 이미 열려 있던 창
        self.submitted_at = None  # 신청 버튼을 누른 시각
        self.old_folders = set()  # 신청 직전에 이미 있던 반출함 폴더
        self.exported = None    # 반출함에 새로 생긴 파일

    def steps(self) -> list[Step]:
        return [
            Step("테스트데이터", "테스트 폴더와 문서 4개가 준비됨", test_data.prepare),
            Step("파일선택", "탐색기에서 테스트 파일만 선택됨", self.select_file),
            Step("우클릭메뉴", "우클릭 메뉴에 '반출 신청'이 있음", self.open_menu),
            Step("반출신청화면", "신청 창의 반출 목록에 테스트 파일만 있음", self.open_dialog),
            Step("승인권자목록", "지정한 승인권자가 목록에 있고 선택됨", self.check_approver),
            Step("결재방법", f"{APPROVAL_METHOD}가 선택됨", self.check_approval_method),
            Step("신청버튼", "신청 버튼을 누르면 화면이 반응함", self.submit),
            Step("신청결과", "오류 팝업 없이 신청 처리가 끝남", self.watch_result),
            Step("반출함폴더", "반출함에 이번 신청의 새 폴더가 생성됨", self.open_export_box),
            Step("반출함파일", "새 폴더 안에 신청한 파일이 있음", self.open_export_folder),
        ]

    # --- 1~2. 파일 선택과 우클릭 메뉴 ---
    def select_file(self):
        if not config.APPROVER_ID.strip():
            raise StepFailed("설정 누락", "config_local.py의 APPROVER_ID가 비어 있음")
        if find_dialogs(DIALOG_TITLE, config.CLOUDOC_PROCESS):
            raise StepFailed("신청 창 중복", "반출 신청 창이 이미 열려 있음. 닫고 다시 실행하세요")
        # 신청한 뒤에 멈추지 않도록 반출함의 문서함도 미리 확인한다.
        self.export_box = require_box(EXPORT_BOX, "EXPORT_BOX")
        return super().select_file()

    def open_menu(self):
        message = self.open_context_menu(MENU_NAME)
        self.shoot_menu(MENU_NAME)
        return PASS, message

    # --- 3. 신청 대화상자 ---
    def open_dialog(self):
        before = self.window_keys()
        self.click_menu(MENU_NAME)
        dialogs = self.wait(lambda: find_dialogs(DIALOG_TITLE, config.CLOUDOC_PROCESS))
        if not dialogs:
            texts = [window_texts(w["handle"]) for w in self.new_windows(before)]
            raise StepFailed("신청 화면 미표시", f"반출 신청 창이 열리지 않음. 새로 뜬 창: {' / '.join(texts) or '없음'}")
        self.dialog = dialogs[0]
        # 엉뚱한 문서를 신청하지 않도록 목록에 테스트 파일 하나만 있는지 확인한다.
        # 신청 창은 틀이 먼저 뜨고 내용이 나중에 채워지므로 목록이 나올 때까지 기다린다.
        rows = self.wait(self.read_file_list) or []
        wait_settled()
        if not rows:
            raise StepFailed("반출 목록 미표시", f"신청 창은 열렸지만 {self.timeout}초 안에 반출 목록이 표시되지 않음")
        if len(rows) != 1 or len(rows[0]) < 3 or not explorer.same_path(
                Path(rows[0][2]) / rows[0][0], self.file):
            raise StepFailed("대상 파일 다름", f"반출 목록이 테스트 파일과 다름: {rows}")
        self.shoot_dialog("반출 목록에서 신청할 파일을 확인합니다.", find_control(self.dialog, ID_FILE_LIST))
        return PASS, f"반출 목록 확인: {rows[0][0]} ({rows[0][1]})"

    def shoot_dialog(self, caption: str, *controls) -> None:
        import win32gui
        self.recorder.guide(caption, lambda: {
            "areas": [guide_shot.window_rect(self.dialog)],
            "marks": [win32gui.GetWindowRect(c) for c in controls if c]}, self.dialog)

    def read_file_list(self):
        """반출 목록을 읽는다. 아직 준비되지 않았으면 None."""
        dialogs = find_dialogs(DIALOG_TITLE, config.CLOUDOC_PROCESS)
        if len(dialogs) != 1:
            return None
        self.dialog = dialogs[0]
        handle = find_control(self.dialog, ID_FILE_LIST)
        return list_rows(handle) if handle else None

    # --- 4. 승인권자 ---
    def check_approver(self):
        from pywinauto.controls.win32_controls import ComboBoxWrapper
        if not self.wait(lambda: find_control(self.dialog, ID_APPROVER)):
            raise StepFailed("승인권자 없음", "승인권자 선택란이 표시되지 않음")
        combo = ComboBoxWrapper(control(self.dialog, ID_APPROVER))
        # 승인권자는 서버에서 받아오므로 목록이 채워질 때까지 기다린다.
        names = self.wait(combo.item_texts) or []
        # test01이 test010과 섞이지 않도록 앞뒤에 글자가 없는 경우만 인정한다.
        pattern = re.compile(rf"(?<!\w){re.escape(config.APPROVER_ID.strip())}(?!\w)")
        matches = [i for i, name in enumerate(names) if pattern.search(name)]
        if len(matches) != 1:
            raise StepFailed("승인권자 없음", f"승인권자 {config.APPROVER_ID}와 일치하는 항목이 {len(matches)}개. 목록: {', '.join(names)}")
        if combo.selected_index() != matches[0]:
            with self.recorder.action("선택", f"승인권자 {names[matches[0]]}"):
                combo.select(matches[0])
        if combo.selected_index() != matches[0]:
            raise StepFailed("승인권자 선택 실패", f"승인권자를 선택하지 못함: {names[matches[0]]}")
        self.approver = names[matches[0]]
        return PASS, f"승인권자 {len(names)}명 중 {names[matches[0]]} 선택됨"

    # --- 5. 결재방법 ---
    def check_approval_method(self):
        import win32gui
        radio = find_button(self.dialog, APPROVAL_METHOD)
        if radio is None:
            raise StepFailed("결재방법 없음", f"결재방법에 '{APPROVAL_METHOD}' 항목이 없음. 서버의 반출 정책을 확인하세요")

        def is_checked():
            return win32gui.SendMessage(radio, BM_GETCHECK, 0, 0) == 1

        if not is_checked():
            with self.recorder.action("선택", f"결재방법 {APPROVAL_METHOD}"):
                win32gui.PostMessage(radio, BM_CLICK, 0, 0)
        if not self.wait(is_checked, 5):
            raise StepFailed("결재방법 선택 실패", f"{APPROVAL_METHOD}를 선택하지 못함")
        self.shoot_dialog(f"승인권자와 [{APPROVAL_METHOD}] 항목을 선택하고 [신청] 버튼을 누릅니다.",
                          find_control(self.dialog, ID_APPROVER), radio, find_control(self.dialog, ID_SUBMIT))
        return PASS, f"{APPROVAL_METHOD} 선택됨"

    # --- 6. 신청 ---
    def submit(self):
        import win32gui
        button = control(self.dialog, ID_SUBMIT)
        name = win32gui.GetWindowText(button).replace("&", "")
        if not name.startswith("신청") or not self.wait(lambda: win32gui.IsWindowEnabled(button)):
            raise StepFailed("신청 버튼 비활성", f"신청 버튼을 누를 수 없음: {name}")
        # 결재방법을 바꾸면서 승인권자가 달라지지 않았는지 신청 직전에 확인한다.
        combo = find_control(self.dialog, ID_APPROVER)
        if combo:
            from pywinauto.controls.win32_controls import ComboBoxWrapper
            current = ComboBoxWrapper(combo).selected_text()
            if current != self.approver:
                raise StepFailed("승인권자 변경됨", f"승인권자가 바뀌어 신청하지 않음: {self.approver} → {current}")
        # 반출함을 읽지 못하면 여기서 오류가 나며, 신청 버튼은 누르지 않는다.
        self.old_folders = self.export_folders()
        self.before = self.window_keys()
        # PostMessage는 버튼을 누르고 바로 돌아온다. (팝업이 떠도 프로그램이 멈추지 않음)
        self.submitted_at = datetime.now()
        win32gui.PostMessage(button, BM_CLICK, 0, 0)
        if not self.wait(lambda: not is_open(self.dialog) or self.new_windows(self.before)):
            raise StepFailed("신청 반응 없음", "신청 버튼을 눌렀지만 화면 변화가 없음")
        self.recorder.record("동작", "클릭", name, "수행")
        return PASS, f"{name} 버튼 누름"

    # --- 7. 결과 화면 ---
    def watch_result(self):
        """새로 뜨는 창을 모두 캡처하고 구조를 저장한다. 팝업 버튼은 누르지 않는다."""
        seen, texts = set(self.before), []
        deadline = time.monotonic() + RESULT_TIMEOUT
        closed_at = None
        while time.monotonic() < deadline:
            for window in self.new_windows(seen):
                seen.add((window["handle"], window["title"]))
                texts.append(self.record_window(window, len(texts) + 1))
            if closed_at is None and not is_open(self.dialog):
                closed_at = time.monotonic()
            if closed_at and time.monotonic() - closed_at >= RESULT_SETTLE:
                break
            if self.stop_event.wait(0.3):
                raise StopRequested
        message = " / ".join(texts) or "새로 뜬 창 없음"
        if closed_at is None:
            raise StepFailed("신청 오류", f"신청 창이 닫히지 않음. 표시된 화면: {message}")
        # 진행 창은 저절로 닫힌다. 남아 있는 대화상자는 오류나 확인 팝업일 수 있다.
        remaining = [w for w in self.new_windows(self.before)
                     if w["class"] == DIALOG_CLASS or "\\netid\\" in w["exe"].lower()]
        if remaining:
            return WARNING, f"신청 창은 닫혔지만 팝업이 남아 있음. 내용 확인 필요: {message}"
        return PASS, f"신청 처리가 끝나고 창이 닫힘. 표시된 화면: {message}"

    def record_window(self, window, number) -> str:
        folder = self.recorder.folder
        # 진행 창은 금방 닫히므로 글자를 먼저 읽고, 바로 캡처한다.
        try:
            text = window_texts(window["handle"])
            lines, _ = read_tree(window["handle"], time.monotonic() + 10)
        except Exception as error:  # 읽기 전에 닫힌 창도 캡처는 남아 있다.
            lines, text = [f"(읽기 실패: {error})"], ""
        self.recorder.record("화면 전환", f"신청 후 화면 {number}", window["title"])
        if lines[0].startswith("(읽기 실패") or not is_open(window["handle"]):
            return f"[{window['title']}] {text}".strip()    # 이미 닫힌 진행 창은 캡처하지 않는다.
        self.shoot_window(f"신청 후 표시된 화면입니다. {text[:60]}".strip(), window["handle"])
        with open(folder / "result_tree.txt", "a", encoding="utf-8") as file:
            file.write(f'[{number}] "{window["title"]}" | {window["class"]} | {window["exe"]}\n')
            file.write("\n".join(lines) + "\n\n")
        return f"[{window['title']}] {text}".strip()

    # --- 8. 반출함으로 이동 ---
    def export_folders(self) -> set:
        if not self.export_box.exists():  # 첫 반출 전에는 반출함이 없을 수 있다.
            return set()
        return {p.name for p in self.export_box.iterdir() if p.is_dir()}

    def new_export_folders(self) -> list[Path]:
        return [self.export_box / name for name in sorted(self.export_folders() - self.old_folders)]

    def find_exported_file(self):
        """새로 생긴 폴더에서 신청한 파일을 찾는다. 아직 내용이 없는(0바이트) 파일은 기다린다."""
        for folder in self.new_export_folders():
            file = folder / self.file.name
            if file.is_file() and file.stat().st_size > 0:
                return file
        return None

    def open_export_box(self):
        self.exported = wait_until(self.find_exported_file, EXPORT_TIMEOUT, self.stop_event, 1)
        folders = self.new_export_folders()
        if not folders:
            raise StepFailed("반출함 폴더 없음", f"{EXPORT_TIMEOUT}초 안에 {self.export_box}에 새 폴더가 생기지 않음")
        # 파일을 찾았으면 그 폴더를, 아니면 가장 최근 이름의 폴더를 보여준다.
        folder = self.exported.parent if self.exported else folders[-1]
        if not self.show_in_explorer(folder, "신청이 끝나면 반출함에 신청 시각으로 된 폴더가 생깁니다."):
            return WARNING, f"새 폴더는 생성됐지만 탐색기에서 선택하지 못함: {folder}"
        problem = self.check_folder_time(folder.name)
        if problem:
            return WARNING, f"새 폴더 생성됨: {folder}. {problem}"
        return PASS, f"새 폴더 생성됨: {folder} (신청 시각 {self.submitted_at:%H:%M:%S})"

    def check_folder_time(self, name: str) -> str:
        """폴더 이름의 시각이 이번 신청과 맞으면 빈 문자열, 아니면 이유를 돌려준다."""
        matched = FOLDER_PATTERN.match(name)
        if not matched:
            return "폴더 이름이 '날짜[시.분.초]' 형식이 아님"
        created = datetime.strptime(matched.group(), "%Y-%m-%d[%H.%M.%S]")
        if not self.submitted_at - CLOCK_TOLERANCE <= created <= datetime.now() + CLOCK_TOLERANCE:
            return f"폴더 시각이 신청 시각({self.submitted_at:%Y-%m-%d %H:%M:%S})과 다름"
        return ""

    # --- 9. 반출된 파일 확인 ---
    def open_export_folder(self):
        if not self.exported:
            names = [p.name for f in self.new_export_folders() for p in f.iterdir()]
            raise StepFailed("반출 파일 없음", f"새 폴더에 {self.file.name}이 없음. 폴더 내용: {', '.join(names) or '비어 있음'}")
        size = f"{self.exported.stat().st_size:,}바이트"
        if not self.show_in_explorer(self.exported, "폴더를 열어 반출된 파일을 확인합니다."):
            return WARNING, f"파일은 있지만 탐색기에서 선택하지 못함: {self.exported} ({size})"
        return PASS, f"반출 파일 확인: {self.exported} ({size})"


def build_steps(stop_event, get_run) -> list[Step]:
    return ExportTest(stop_event, get_run).steps()
