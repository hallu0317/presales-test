"""버전관리 테스트: 자동으로 생긴 버전과 [현재 버전 저장]으로 만든 버전을 확인하고 복원한다.

자동: 파일 수정 → 저장 → 약 10분 대기 → 버전 목록 확인 → 복원
현재 버전 저장: 파일 수정 → 저장 → 현재 버전 저장 → 버전 목록 즉시 확인 → 복원 → 삭제
창 제목과 요소 이름은 VM의 UI 진단 결과(2026-12-29 13:40)에서 확인했다.
"""
import ctypes
import re
import time
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

from PIL import ImageChops, ImageFilter, ImageGrab

import config
from automation import drives, excel, guide_shot, test_data, uia
from automation.screenshot import wait_settled
from automation.window_control import find_dialogs, is_open, wait_until
from tests.base import PASS, WARNING, Step, StepFailed, require_box
from tests.common import FileMenuTest

AUTO_NAME, MANUAL_NAME = "버전관리 (자동)", "현재 버전 저장"
MENU_PARENT, MENU_LIST, MENU_SAVE = "파일 관리", "버전 관리", "현재 버전 저장"

# config.py에 아래 이름이 없으면 오른쪽의 기본값을 쓴다. (이전 config.py도 그대로 사용할 수 있다)
FILE = getattr(config, "VERSION_FILE", "") or str(Path(config.TEST_FOLDER) / "버전관리" / "버전관리_테스트파일.xlsx")
WAIT_MINUTES = getattr(config, "VERSION_WAIT_MINUTES", 10)      # 자동 버전이 목록에 나타나기까지 기다릴 시간(분)
# 테스트 선택실행에서는 이 시간(분) 동안 다른 테스트를 먼저 진행하고, 지나면 이어서 확인한다.
RESUME_MINUTES = max(WAIT_MINUTES, getattr(config, "VERSION_RESUME_MINUTES", 15))
EXTRA_MINUTES = 10      # 그래도 없으면 더 기다려 보는 시간(분). 서버가 10분마다 한꺼번에 반영하기 때문이다.
RETRY_SECONDS = 60      # 더 기다리는 동안 목록을 다시 열어 보는 간격(초)
NOTICE_SECONDS = 10     # 확인을 시작하기 몇 초 전에 마우스를 놓으라고 알릴지
SAVE_TIMEOUT = 60       # 버전 저장, 복원, 삭제가 끝나기를 기다리는 최대 시간(초)

# 버전 관리 창(웹 페이지)의 요소 이름. 뒤에 줄 번호가 붙는다. (예: list_restore0)
ROW_ID = re.compile(r"list_(name|deleteddate|restore|del)(\d+)")
ID_DELETE_BOX, ID_DELETE_OK = "policyModal", "modal_delete_item_ok"


def version_windows() -> list[int]:
    """열려 있는 '버전 관리' 창."""
    return find_dialogs("버전 관리", "explorer.exe")


def save_windows() -> list[int]:
    """'현재 버전 저장' 창과, 저장이 끝난 뒤의 안내 창. (제목이 같다)"""
    from automation.ui_inspect import visible_windows
    return [w["handle"] for w in visible_windows()
            if w["title"] == MENU_SAVE and w["exe"].lower().endswith("\\plusdrive.exe")]


def has_lightning(image) -> bool:
    """그림에 청록색 번개 아이콘이 있는지 본다.

    글자도 가장자리에 한 점 너비의 색 번짐이 있으므로, 아이콘의 색(대략 36, 198, 206)이
    가로세로 3점 넘게 뭉쳐 있는 곳이 있을 때만 아이콘으로 본다.
    """
    red, green, blue = image.convert("RGB").split()
    mask = ImageChops.darker(red.point(lambda v: 255 * (v < 90)),
                             ImageChops.darker(green.point(lambda v: 255 * (v > 160)), blue.point(lambda v: 255 * (v > 160))))
    return mask.filter(ImageFilter.MinFilter(3)).getbbox() is not None


class VersionTest(FileMenuTest):
    def __init__(self, stop_event, get_run, wait_minutes=WAIT_MINUTES, close_after=False):
        """close_after: 실패해도 버전 관리 창을 남기지 않는다. (뒤에 다른 테스트가 이어질 때)"""
        super().__init__(stop_event, get_run)
        self.wait_minutes, self.close_after = wait_minutes, close_after
        self.file = drives.resolve(FILE)
        self.window = 0             # '버전 관리' 창
        self.old = set()            # 수정하기 전에 있던 버전의 날짜
        self.version = ""           # 이번 테스트로 생긴 버전의 날짜
        self.previous = ""          # 수정하기 전 파일의 마지막 줄
        self.line = ""              # 이번에 추가한 줄
        self.saved_at = datetime.now()
        self.restored = None        # 복원된 파일

    def auto_steps(self) -> list[Step]:
        return [
            Step("버전파일준비", "버전관리 폴더와 테스트 파일이 있음", self.prepare_file),
            Step("이전버전확인", "수정하기 전의 버전 목록을 읽음", self.read_old),
            Step("파일수정저장", "Excel에서 한 줄을 추가하고 저장함", self.edit_file),
            Step("반영대기", f"저장 후 {self.wait_minutes}분이 지날 때까지 기다림", self.wait_auto, self.ready_at, True),
            Step("버전관리메뉴", f"우클릭 메뉴나 '{MENU_PARENT}' 아래의 '{MENU_LIST}'에서 버전 목록이 열림", self.open_list_step, repeatable=True),
            Step("버전목록확인", "이번에 저장한 뒤의 자동 버전이 목록에 있음", self.check_auto, repeatable=True),
            Step("버전복원", "복원이 완료되었다는 안내가 표시됨", self.restore),
            Step("복원파일확인", "같은 폴더에 복원된 파일이 있고 내용이 맞음", self.check_restored_auto),
        ]

    def manual_steps(self) -> list[Step]:
        return [
            Step("버전파일준비", "버전관리 폴더와 테스트 파일이 있음", self.prepare_file),
            Step("이전버전확인", "수정하기 전의 버전 목록을 읽음", self.read_old),
            Step("파일수정저장", "Excel에서 한 줄을 추가하고 저장함", self.edit_file),
            Step("현재버전저장메뉴", f"우클릭 메뉴에 '{MENU_SAVE}'이 있음", self.open_save_menu),
            Step("현재버전저장", "메모 없이 [확인]을 누르면 저장 안내가 표시됨", self.save_version),
            Step("버전관리메뉴", f"우클릭 메뉴나 '{MENU_PARENT}' 아래의 '{MENU_LIST}'에서 버전 목록이 열림", self.open_list_step),
            Step("버전목록확인", "저장한 버전이 번개 아이콘과 함께 바로 보임", self.check_manual),
            Step("버전복원", "복원이 완료되었다는 안내가 표시됨", self.restore),
            Step("복원파일확인", "같은 폴더에 복원된 파일이 있고 내용이 맞음", self.check_restored_manual),
            Step("버전삭제", "이번에 저장한 버전의 삭제 안내가 표시됨", self.delete_version),
            Step("삭제확인", "삭제한 버전이 목록에서 사라지고 나머지는 그대로임", self.check_deleted),
        ]

    # --- 공통 도우미 ---
    def click(self, handle: int, element, name: str) -> None:
        """handle 창을 맨 앞으로 가져온 뒤 찾은 요소를 누른다."""
        if not element:
            raise StepFailed("버튼 없음", f"[{name}] 버튼을 찾지 못함. 화면: {self.screen_text(handle)}")
        try:
            guide_shot.bring_to_front(handle)
        except RuntimeError as error:
            raise StepFailed("창 조작 실패", f"[{name}]을(를) 누르지 않음: {error}") from error
        with self.recorder.action("클릭", name):
            element.click_input()

    @staticmethod
    def screen_text(handle: int) -> str:
        return " / ".join(uia.texts(handle))[:500] or "없음"

    def folder_files(self) -> set:
        return {p.name for p in self.file.parent.iterdir()}

    # --- 1. 폴더와 파일 (이미 있으면 만들지 않는다) ---
    def prepare_file(self):
        if self.file.suffix.lower() != ".xlsx":
            raise StepFailed("설정 오류", f"VERSION_FILE은 xlsx 파일이어야 함: {self.file}")
        self.file = require_box(FILE, "VERSION_FILE")
        if version_windows() or save_windows():
            raise StepFailed("창 중복", f"'{MENU_LIST}' 또는 '{MENU_SAVE}' 창이 이미 열려 있음. 닫고 다시 실행하세요")
        if self.close_after:
            self.get_run().cleanup = self.close_leftover
        if self.file.is_file():
            return PASS, f"이미 있어 만들지 않음: {self.file}"
        try:
            self.file.parent.mkdir(parents=True, exist_ok=True)
        except OSError as error:
            raise StepFailed("테스트 데이터 생성 실패", f"{self.file.parent}를 만들지 못함: {error}") from error
        test_data.create_file(self.file)
        return PASS, f"새로 만듦: {self.file}"

    # --- 버전 관리 창 ---
    def rows(self) -> list[dict]:
        """버전 목록의 각 줄: 날짜와 이름 칸, 복원 버튼, 삭제 버튼(없으면 None)."""
        found = {}
        for item in uia.elements(self.window):
            match = ROW_ID.fullmatch(item.element_info.automation_id or "")
            if match:
                found.setdefault(int(match[2]), {})[match[1]] = item
        result = []
        for _, cells in sorted(found.items()):
            date = " ".join(uia.name_of(cells["deleteddate"]).split()) if "deleteddate" in cells else ""
            if date:
                result.append({"date": date, "name": cells.get("name"),
                               "restore": uia.only(uia.elements(cells["restore"], "Button")) if "restore" in cells else None,
                               "del": uia.only(uia.elements(cells["del"], "Button")) if "del" in cells else None})
        return result

    def row(self, date: str):
        return uia.only([r for r in self.rows() if r["date"] == date])

    def open_list(self, shoot: bool = False) -> list[str]:
        """파일 우클릭 → 파일 관리 → 버전 관리. 목록을 다 읽을 때까지 기다려 날짜들을 돌려준다."""
        self.select_item()
        self.open_menu_item(MENU_LIST, MENU_PARENT, shoot)      # 확인만 할 때는 캡처를 남기지 않는다.
        self.click_menu(MENU_LIST)
        self.window = self.wait(lambda: uia.only(version_windows())) or 0
        if not self.window:
            raise StepFailed("버전 관리 화면 미표시", f"'{MENU_LIST}' 창이 열리지 않음")
        return self.read_dates()

    def read_dates(self) -> list[str]:
        """목록이 더 늘어나지 않을 때까지 기다린 뒤 날짜들을 읽는다."""
        last, since = None, 0.0

        def settled():
            nonlocal last, since
            # 이 파일의 페이지가 다 열렸는지부터 본다. (열리는 동안에는 빈 페이지가 보인다)
            if not any(uia.normalize(t).endswith(uia.normalize(self.file.name)) for t in uia.texts(self.window)):
                return False
            dates = [r["date"] for r in self.rows()]
            if dates != last:
                last, since = dates, time.monotonic()
                return False
            return time.monotonic() - since >= (0.8 if dates else 3)    # 비어 있으면 늦게 채워지는지 더 지켜본다.

        if not self.wait(settled, 40):
            raise StepFailed("버전 목록 미표시", f"{self.file.name}의 버전 목록을 읽지 못함. 화면: {self.screen_text(self.window)}")
        return last

    def close_list(self) -> None:
        import win32con
        import win32gui
        with self.recorder.action("창 닫기", MENU_LIST):
            win32gui.PostMessage(self.window, win32con.WM_CLOSE, 0, 0)
        if not self.wait(lambda: not is_open(self.window), 10):
            raise StepFailed("화면 전환 실패", f"'{MENU_LIST}' 창이 닫히지 않음")
        self.window = 0

    def close_leftover(self) -> None:
        """테스트가 중간에 끝나 남은 버전 관리 창을 닫는다. 시작할 때 없었으므로 모두 이 테스트가 연 창이다."""
        import win32con
        import win32gui
        for _ in range(8 if self.stop_event.is_set() else 1):     # 메뉴를 누른 직후 중단하면 창이 늦게 뜬다.
            for window in version_windows():
                win32gui.PostMessage(window, win32con.WM_CLOSE, 0, 0)
            time.sleep(0.5)

    def alert(self):
        """페이지의 알림창 (문구, 확인 버튼). 없으면 None."""
        for box in uia.elements(self.window, "Window"):
            if uia.name_of(box).endswith("메시지"):
                confirm = uia.button(box, "확인")
                if confirm:
                    return " ".join(t for t in uia.texts(box) if not t.endswith("메시지")), confirm
        return None

    # --- 2. 수정하기 전의 목록 ---
    def read_old(self):
        self.old = set(self.open_list())
        self.close_list()
        return PASS, f"기존 버전 {len(self.old)}개" + (f" (최근 {max(self.old)})" if self.old else "")

    # --- 3. 수정과 저장 ---
    def edit_file(self):
        self.line = f"수정 {datetime.now():%Y-%m-%d %H:%M:%S}"
        before = self.file.stat().st_mtime_ns

        def shoot(handle):
            guide_shot.resize(handle)
            self.shoot_window(f"{self.file.name} 파일을 열어 내용을 수정한 뒤 저장합니다.", handle)

        with self.recorder.action("Excel에서 수정 후 저장", f"{self.file.name}: {self.line}"):
            self.previous = excel.add_line(self.file, self.line, self.stop_event, shoot)
        self.saved_at = datetime.now()
        if not self.wait(lambda: self.file.stat().st_mtime_ns != before, 10):
            raise StepFailed("저장 실패", "저장했지만 파일의 수정한 날짜가 바뀌지 않음")
        return PASS, f"추가하고 저장한 줄: {self.line}"

    # --- 자동 4. 대기 ---
    def countdown(self, until: float, message: str) -> None:
        """until까지 남은 시간을 팝업에 표시하며 기다린다. 끝나면 팝업을 닫는다."""
        notify, kernel = self.get_run().on_notice, ctypes.windll.kernel32
        # 기다리는 동안 화면이 꺼지거나 잠기지 않게 한다. (0x80000000 유지 | 1 절전 막기 | 2 화면 꺼짐 막기)
        kernel.SetThreadExecutionState(0x80000003)
        try:
            shown = warned = False
            while (left := until - time.monotonic()) > 0:
                clock = f"{int(left) // 60}분 {int(left) % 60:02d}초"
                if left > NOTICE_SECONDS:
                    notify(f"{message}\n\n남은 시간: {clock}\n기다리는 동안에는 PC를 사용해도 됩니다. "
                           f"단, {self.file.name}은 열지 마세요.", not shown)
                    shown = True
                else:       # 사용자가 팝업을 닫았어도 시작 직전에는 다시 보여 준다.
                    notify(f"{int(left) + 1}초 뒤에 버전 확인을 시작합니다.\n마우스와 키보드를 사용하지 마세요.", not warned)
                    warned = True
                self.wait(lambda: False, min(1, left))      # 중단을 누르면 여기서 멈춘다.
        finally:
            notify("", False)
            kernel.SetThreadExecutionState(0x80000000)
        time.sleep(0.5)     # 팝업이 화면에서 사라질 시간

    def ready_at(self) -> datetime:
        return self.saved_at + timedelta(minutes=self.wait_minutes)

    def wait_auto(self):
        ready = self.ready_at()
        self.recorder.record("안내", "자동 버전 반영 대기", f"{ready:%H:%M:%S}에 확인을 시작함")
        self.countdown(time.monotonic() + max(0, (ready - datetime.now()).total_seconds()),
                       f"파일을 {self.saved_at:%H:%M:%S}에 저장했습니다.\n"
                       f"자동 버전은 약 {WAIT_MINUTES}분 뒤에 만들어지므로, {ready:%H:%M:%S}에 자동으로 확인합니다.")
        return PASS, f"{self.saved_at:%H:%M:%S} 저장 → {datetime.now():%H:%M:%S}까지 기다림"

    # --- 현재 버전 저장 4~5 ---
    def open_save_menu(self):
        self.select_item()
        return PASS, self.open_menu_item(MENU_SAVE)

    def save_version(self):
        self.click_menu(MENU_SAVE)
        dialog = self.wait(lambda: uia.only([h for h in save_windows() if uia.by_id(h, "OK_Button")]))
        if not dialog:
            raise StepFailed("현재 버전 저장 화면 미표시", f"'{MENU_SAVE}' 창이 열리지 않음")
        if not any(uia.normalize(t).endswith(uia.normalize(self.file.name)) for t in uia.texts(dialog)):
            raise StepFailed("대상 파일 다름", f"저장하지 않음. 화면: {self.screen_text(dialog)}")
        ok = uia.by_id(dialog, "OK_Button")
        self.shoot_window("메모는 필요할 때만 입력하고 [확인] 버튼을 누릅니다.", dialog, ok)
        self.click(dialog, ok, "확인")

        def message_window():
            return uia.only([h for h in save_windows() if h != dialog and uia.by_id(h, "TextBlock_Message")])

        popup = self.wait(message_window, SAVE_TIMEOUT)
        if not popup:
            raise StepFailed("버전 저장 실패", f"{SAVE_TIMEOUT}초 안에 저장 결과가 표시되지 않음. 화면: "
                             + " / ".join(self.screen_text(h) for h in save_windows()))
        text = " ".join(uia.name_of(uia.by_id(popup, "TextBlock_Message")).split())
        if "성공적으로 저장" not in text:
            raise StepFailed("버전 저장 실패", f"표시된 안내: {text}")
        ok = uia.by_id(popup, "Button_OK")
        self.shoot_window("저장 완료 안내를 확인하고 [확인] 버튼을 누릅니다.", popup, ok)
        self.click(popup, ok, "확인")
        if not self.wait(lambda: not save_windows()):
            raise StepFailed("화면 전환 실패", f"'{MENU_SAVE}' 창이 닫히지 않음")
        return PASS, text

    # --- 버전 목록 ---
    def open_list_step(self):
        dates = self.open_list(shoot=True)
        return PASS, f"버전 목록 확인: {len(dates)}개"

    def new_row(self, manual: bool):
        """수정하기 전에는 없던 버전 중 가장 최근 것. 삭제 버튼은 직접 저장한 버전에만 있다."""
        found = [r for r in self.rows() if r["date"] not in self.old and bool(r["del"]) == manual]
        return max(found, key=lambda r: r["date"], default=None)

    def check_auto(self):
        deadline, tries = time.monotonic() + EXTRA_MINUTES * 60, 1
        while not (row := self.new_row(manual=False)):
            if time.monotonic() >= deadline:
                self.shoot_window("버전 목록에 새 자동 버전이 없습니다.", self.window)
                raise StepFailed("자동 버전 없음", f"저장 후 {(datetime.now() - self.saved_at).seconds // 60}분이 지났지만 새 자동 버전이 없음. "
                                 f"목록: {', '.join(r['date'] for r in self.rows()) or '없음'}")
            self.close_list()
            self.countdown(time.monotonic() + RETRY_SECONDS, "아직 자동 버전이 목록에 없어 조금 더 기다린 뒤 다시 확인합니다.")
            self.open_list()
            tries += 1
        self.version = row["date"]
        self.shoot_window("버전 목록에서 수정한 사람과 날짜를 확인하고, 되돌릴 버전의 복원 아이콘을 누릅니다. "
                          "(자동 버전은 저장하고 약 10분 뒤에 나타납니다)", self.window, row["name"], row["restore"])
        return PASS, f"자동 버전 확인: {self.version} (저장 {self.saved_at:%H:%M:%S}, 목록을 {tries}번 확인)"

    def check_manual(self):
        row = self.wait(lambda: self.new_row(manual=True), 10)
        if not row:
            raise StepFailed("저장한 버전 없음", f"방금 저장한 버전이 목록에 없음. 목록: {', '.join(r['date'] for r in self.rows()) or '없음'}")
        self.version = row["date"]
        guide_shot.bring_to_front(self.window)
        wait_settled()
        lightning = has_lightning(ImageGrab.grab(guide_shot.rect_of(row["name"]), all_screens=True))
        self.shoot_window("직접 저장한 버전은 번개 아이콘으로 표시되며 바로 목록에 나타납니다. 복원 아이콘을 누릅니다.",
                          self.window, row["name"], row["restore"])
        if not lightning:
            return WARNING, f"저장한 버전은 있지만 번개 아이콘을 확인하지 못함: {self.version}. 캡처를 확인하세요", "번개 아이콘 없음"
        return PASS, f"저장한 버전과 번개 아이콘 확인: {self.version}"

    # --- 복원 ---
    def restore(self):
        before = self.folder_files()
        row = self.row(self.version)
        self.click(self.window, row and row["restore"], f"복원 ({self.version})")
        asked = self.wait(self.alert)
        if not asked or "복원하시겠습니까" not in asked[0]:
            raise StepFailed("복원 실패", f"복원 확인 창이 표시되지 않음. 화면: {asked[0] if asked else self.screen_text(self.window)}")
        self.shoot_window("[확인] 버튼을 눌러 복원합니다.", self.window, asked[1])
        self.click(self.window, asked[1], "확인")

        def finished():
            box = self.alert()
            return box if box and "하시겠습니까" not in box[0] else None

        done = self.wait(finished, SAVE_TIMEOUT)
        if not done:
            raise StepFailed("복원 실패", f"{SAVE_TIMEOUT}초 안에 복원 결과가 표시되지 않음")
        text, confirm = done
        self.shoot_window("복원된 파일의 이름을 확인하고 [확인] 버튼을 누릅니다.", self.window, confirm)
        self.click(self.window, confirm, "확인")
        name = re.search(r"파일명\s*:\s*(.+\.xlsx)", text, re.I)
        if "완료" not in text or not name:
            raise StepFailed("복원 실패", f"표시된 안내: {text}")
        self.restored = self.file.with_name(name[1].strip())
        if self.restored.name in before:    # 이미 있던 파일이면 이번 복원의 결과인지 알 수 없다.
            raise StepFailed("복원 파일 중복", f"복원하기 전부터 같은 이름의 파일이 있었음: {self.restored.name}")
        self.close_list()
        return PASS, text

    def check_restored(self) -> str:
        """복원된 파일을 탐색기에서 보여 주고, 파일의 마지막 줄을 돌려준다."""
        if not self.wait(lambda: self.restored.is_file() and self.restored.stat().st_size > 0, SAVE_TIMEOUT):
            raise StepFailed("복원 파일 없음", f"{self.restored}가 없거나 0바이트임. 폴더의 파일: {', '.join(sorted(self.folder_files()))}")
        if not self.show_in_explorer(self.restored, "원본과 같은 폴더에 '파일 이름_버전 날짜' 형식으로 복원된 파일이 생깁니다."):
            self.recorder.shot_error = "탐색기에서 복원된 파일을 선택하지 못함"
        return excel.last_line(self.restored, self.stop_event)

    def check_restored_manual(self):
        line = self.check_restored()
        if line != self.line:
            raise StepFailed("복원 내용 다름", f"저장한 줄: {self.line} / 복원된 파일의 마지막 줄: {line}")
        return PASS, f"{self.restored.name}: 저장할 때의 내용과 같음 ({line})"

    def check_restored_auto(self):
        # 자동 버전에는 저장으로 덮어쓰기 직전의 내용이 들어간다. (VM 기록에서 확인)
        line = self.check_restored()
        if line == self.previous:
            return PASS, f"{self.restored.name}: 이번에 수정하기 전의 내용과 같음 ({line})"
        if line == self.line:
            return PASS, f"{self.restored.name}: 이번에 저장한 내용과 같음 ({line})"
        return WARNING, (f"복원된 파일은 있지만 이번 수정 전후의 내용과 다름. 마지막 줄: {line} / 수정 전: {self.previous} / "
                         f"수정 후: {self.line}"), "복원 내용 확인 필요"

    # --- 삭제 (이번에 저장한 버전만 지운다) ---
    def delete_version(self):
        self.open_list()
        row = self.row(self.version)
        if not row or not row["del"] or self.version in self.old:
            raise StepFailed("버전 삭제 실패", f"이번에 저장한 버전을 찾지 못해 삭제하지 않음: {self.version}")
        self.shoot_window("직접 저장한 버전은 삭제할 수 있습니다. 삭제할 버전의 휴지통 아이콘을 누릅니다.", self.window, row["name"], row["del"])
        self.click(self.window, row["del"], f"삭제 ({self.version})")
        ok = self.wait(lambda: uia.by_id(self.window, ID_DELETE_OK))
        box = uia.by_id(self.window, ID_DELETE_BOX)
        text = " ".join(" ".join(map(uia.name_of, uia.elements(box))).split()) if box else ""
        # 확인 화면에 적힌 파일과 날짜가 이번 버전일 때만 삭제한다.
        if not ok or self.version not in text or self.file.name not in text:
            raise StepFailed("버전 삭제 실패", f"삭제 확인 화면의 내용이 다르거나 없어 삭제하지 않음: {text or self.screen_text(self.window)}")
        wait_settled()
        self.shoot_window("파일명과 날짜를 확인하고 [삭제] 버튼을 누릅니다. 삭제한 버전은 복구할 수 없습니다.", self.window, ok)
        self.click(self.window, ok, "삭제")
        done = self.wait(self.alert, SAVE_TIMEOUT)
        if not done:
            raise StepFailed("버전 삭제 실패", f"{SAVE_TIMEOUT}초 안에 삭제 결과가 표시되지 않음")
        self.shoot_window("삭제 완료 안내를 확인하고 [확인] 버튼을 누릅니다.", self.window, done[1])
        self.click(self.window, done[1], "확인")
        if "삭제되었습니다" not in done[0]:
            raise StepFailed("버전 삭제 실패", f"표시된 안내: {done[0]}")
        return PASS, f"{self.version} 버전: {done[0]}"

    def check_deleted(self):
        # 화면을 그대로 믿지 않고, 목록을 새로 열어 서버에서도 지워졌는지 본다.
        self.close_list()
        dates = self.open_list()
        self.shoot_window("삭제한 버전이 목록에서 사라진 것을 확인합니다.", self.window)
        if self.version in dates:
            raise StepFailed("버전 삭제 실패", f"삭제한 버전이 아직 목록에 있음: {self.version}")
        lost = self.old - set(dates)
        self.close_list()
        if lost:
            return WARNING, f"삭제한 버전은 사라졌지만 이전 목록에 있던 버전도 보이지 않음: {', '.join(sorted(lost))}", "버전 목록 확인 필요"
        return PASS, f"{self.version} 버전이 사라지고 {len(dates)}개가 남음"


# main.py가 다른 테스트와 같은 방식으로 실행할 수 있게 이름과 단계를 묶는다.
AUTO = SimpleNamespace(TEST_NAME=AUTO_NAME, build_steps=lambda stop, get_run: VersionTest(stop, get_run).auto_steps())
AUTO_BATCH = SimpleNamespace(       # 테스트 선택실행용
    TEST_NAME=AUTO_NAME, build_steps=lambda stop, get_run: VersionTest(stop, get_run, RESUME_MINUTES, True).auto_steps())
MANUAL = SimpleNamespace(TEST_NAME=MANUAL_NAME, build_steps=lambda stop, get_run: VersionTest(stop, get_run).manual_steps())
