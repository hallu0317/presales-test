"""폴더 공유 테스트: 폴더를 다른 사용자와 공유하고, 공유문서함에서 파일이 보이는지 확인한다.

주의: 실제 공유가 서버에 설정된다. 테스트 폴더와 테스트 계정으로만 실행한다.
컨트롤 번호와 창 제목은 VM의 UI 진단 결과(2026-12-29 11:46)에서 확인했다.
"""
import re
import shutil
import time
from pathlib import Path

import config
from automation import drives, explorer, guide_shot, test_data, uia
from automation.screenshot import wait_settled
from automation.window_control import (DIALOG_CLASS, find_button, find_control, find_dialogs,
                                       is_open, list_rows, wait_until, window_texts)
from tests.base import PASS, WARNING, Step, StepFailed, require_box
from tests.common import FileMenuTest

TEST_NAME = "폴더 공유"
MENU_PARENT, MENU_ITEM = "공유", "공유 설정"
PICKER_TITLE = "부서(그룹) 및 사용자 선택"
WINDOW_PROCESS = "explorer.exe"     # 공유 창은 탐색기 안에서 열린다.

FOLDER, SHARE_NAME, SHARE_BOX = config.SHARE_FOLDER, config.SHARE_NAME, config.SHARE_BOX
# 공유할 계정: (검색할 이름, 계정 ID). 검색 창은 이름으로만 찾으므로, 결과의 계정 ID는 맞는 계정인지 확인하는 데 쓴다.
# 이름을 잘못 적어도 프로그램은 켜지도록 여기서는 멈추지 않고, 테스트의 '공유폴더준비' 단계에서 확인한다.
NAMES = config.SHARE_SEARCH_NAMES
NAMES_OK = isinstance(NAMES, (list, tuple)) and len(NAMES) == 2 and all(isinstance(n, str) and n.strip() for n in NAMES)
TARGETS = list(zip([n.strip() for n in NAMES] if NAMES_OK else ["이름 오류", "이름 오류"],
                   (config.REQUESTER_ID.strip(), config.APPROVER_ID.strip())))
TARGET_IDS = ", ".join(f"{name}({account})" for name, account in TARGETS)

# '<폴더> 속성' 창의 컨트롤 번호
ID_SHARE, ID_NAME, ID_TARGETS, ID_ADD, ID_FULL = 9005, 9006, 9007, 9019, 9165
# '부서(그룹) 및 사용자 선택' 창의 컨트롤 번호
ID_TREE, ID_SEARCH, ID_PICKED = 9106, 9083, 9007
# 사용자 선택 창의 [검색]을 누르면 열리는 창의 컨트롤 번호. [추가]와 [닫기]는 Windows 표준 번호(1, 2)를 쓴다.
ID_FIND_TEXT, ID_FIND, ID_FOUND, ID_FIND_ADD, ID_FIND_CLOSE = 9044, 9050, 9108, 1, 2
ID_OK, ID_CANCEL = 1, 2

SHARE_TIMEOUT = 60      # 공유 처리와 공유문서함 반영을 기다리는 최대 시간(초)
# 처음 공유하는 폴더는 공유문서함을 열기 전까지 ClouDoc이 '공유 안 됨'으로 답해 F5를 눌러도 아이콘이 그대로이다.
# (VM에서 2026-12-29 확인) 그래서 오래 기다리지 않고, 공유문서함을 연 뒤 '아이콘재확인'에서 다시 본다.
ICON_TIMEOUT = 15       # 공유 직후 폴더 아이콘이 바뀌기를 기다리는 최대 시간(초)
RECHECK_TIMEOUT = 20    # 공유문서함을 연 뒤 아이콘이 바뀌기를 기다리는 최대 시간(초)
REFRESH_INTERVAL = 5    # 아이콘이 그대로이면 이 간격(초)으로 탐색기에서 F5를 누른다.
SETTLE = 2              # 창이 닫힌 뒤 늦게 뜨는 오류 창이 있는지 지켜보는 시간(초)
IGNORED_FILES = {"desktop.ini", "thumbs.db"}    # Windows가 만드는 숨김 파일

# Windows 표준 메시지 번호
BM_GETCHECK, BM_CLICK = 0x00F0, 0x00F5


def account_pattern(account: str):
    """계정 ID를 찾는 정규식. test01이 test010과 섞이지 않도록 앞뒤에 글자가 없는 경우만 인정한다."""
    return re.compile(rf"(?<!\w){re.escape(account)}(?!\w)", re.I)


def is_checked(handle) -> bool:
    import win32gui
    return bool(handle) and win32gui.SendMessage(handle, BM_GETCHECK, 0, 0) == 1


def share_box(source: Path) -> Path:
    """source를 공유하면 나타나는 위치. 공유문서함에는 원래 문서함의 이름으로 된 폴더가 있다."""
    box, name = drives.resolve(SHARE_BOX), drives.box_of(source)
    if name in drives.DEPARTMENT and box.name in drives.DEPARTMENT:
        return box.with_name(name)      # 전사문서함을 쓰는 환경이면 공유문서함\전사문서함
    return box


class ShareTest(FileMenuTest):
    item_kind = "폴더"

    def __init__(self, stop_event, get_run):
        super().__init__(stop_event, get_run)
        self.file = drives.resolve(FOLDER)  # 우클릭할 대상
        self.shared = share_box(self.file) / SHARE_NAME     # 공유문서함에 나타날 폴더
        self.dialog = 0                     # '<폴더> 속성' 창
        self.picker = 0                     # 사용자 선택 창
        self.finder = 0                     # 사용자 선택 창에서 연 검색 창
        self.before = set()                 # 공유 설정 창을 열기 전에 있던 창
        self.old_icon = None                # 공유하기 전의 폴더 아이콘
        self.icon_window = 0                # 공유할 폴더를 선택한 탐색기 창
        self.shared_at = 0.0                # 공유 확인 창에서 [예]를 누른 시각

    def steps(self) -> list[Step]:
        return [
            Step("테스트데이터", "테스트 폴더와 문서 4개가 준비됨", test_data.prepare),
            Step("공유폴더준비", "공유할 폴더에 테스트 문서 4개만 있음", self.prepare_folder),
            Step("폴더선택", "탐색기에서 공유할 폴더만 선택됨", self.select_file),
            Step("공유메뉴", f"우클릭 메뉴나 '{MENU_PARENT}' 아래에 '{MENU_ITEM}'이 있음", self.open_menu),
            Step("공유설정화면", "공유하지 않은 상태의 공유 설정 창이 열림", self.open_dialog),
            Step("공유이름", f"공유가 켜지고 공유 이름이 '{SHARE_NAME}'으로 입력됨", self.set_name),
            Step("공유대상선택", f"이름으로 검색해 {TARGET_IDS}가 추가됨", self.pick_target),
            Step("공유대상확인", f"공유 대상 목록에 {TARGET_IDS}만 있음", self.confirm_target),
            Step("사용권한", "공유 대상마다 모든 권한이 허용으로 체크됨", self.set_permission),
            Step("공유적용", "확인 창에서 [예]를 누르면 오류 없이 창이 닫힘", self.apply),
            Step("아이콘확인", "공유 직후 폴더의 아이콘이 바뀜", self.check_icon),
            Step("공유문서함", f"{self.shared.parent}에 '{SHARE_NAME}' 폴더가 보임", self.open_share_box),
            Step("공유파일확인", "공유된 폴더 안에 테스트 문서 4개가 모두 있음", self.check_files),
            Step("아이콘재확인", "공유문서함을 연 뒤에는 공유한 폴더의 아이콘이 바뀌어 있음", self.recheck_icon),
        ]

    # --- 공통 도우미 ---
    def press(self, handle: int, name: str) -> None:
        """버튼이나 체크박스를 누른다. PostMessage라서 새 창이 떠도 멈추지 않는다."""
        import win32gui
        if not handle or not self.wait(lambda: win32gui.IsWindowEnabled(handle), 5):
            raise StepFailed("버튼 비활성", f"[{name}]을(를) 누를 수 없음. 화면: {self.screen_text()}")
        with self.recorder.action("클릭", name):
            win32gui.PostMessage(handle, BM_CLICK, 0, 0)

    def screen_text(self) -> str:
        return " / ".join(window_texts(h) for h in (self.finder, self.picker, self.dialog) if h and is_open(h))[:500] or "없음"

    def dialogs(self) -> list[dict]:
        """공유 설정 창을 연 뒤에 새로 뜬 대화상자."""
        return [w for w in self.new_windows(self.before) if w["class"] == DIALOG_CLASS
                and w["handle"] not in (self.dialog, self.picker, self.finder)]

    # --- 2. 공유할 폴더와 파일 ---
    def prepare_folder(self):
        empty = [name for name, value in (("SHARE_FOLDER", FOLDER), ("SHARE_NAME", SHARE_NAME), ("SHARE_BOX", SHARE_BOX),
                                          ("REQUESTER_ID", TARGETS[0][1]), ("APPROVER_ID", TARGETS[1][1])) if not value]
        if empty:
            raise StepFailed("설정 누락", f"config_local.py의 값이 비어 있음: {', '.join(empty)}")
        if not NAMES_OK:
            raise StepFailed("설정 오류", 'SHARE_SEARCH_NAMES에는 신청자와 승인권자의 이름 두 개를 적어야 함. '
                             f'예: ["신청자", "승인권자"] (지금은 {NAMES!r})')
        if TARGETS[0][1].lower() == TARGETS[1][1].lower():
            raise StepFailed("설정 오류", f"REQUESTER_ID와 APPROVER_ID가 같은 계정임: {TARGETS[0][1]}")
        self.file = require_box(FOLDER, "SHARE_FOLDER")
        require_box(SHARE_BOX, "SHARE_BOX", drives.SHARED)
        self.shared = share_box(self.file) / SHARE_NAME
        created = []
        try:
            self.file.mkdir(parents=True, exist_ok=True)
            # 테스트 문서가 아닌 파일까지 다른 사람에게 공유하지 않도록 먼저 확인한다.
            others = [p.name for p in self.file.iterdir()
                      if p.name not in test_data.FILE_NAMES and p.name.lower() not in IGNORED_FILES]
            if others:
                raise StepFailed("다른 파일 있음", f"공유할 폴더에 테스트 문서가 아닌 항목이 있어 멈춤: {', '.join(others[:10])}")
            for name in test_data.FILE_NAMES:
                if not (self.file / name).exists():     # 이미 있는 파일은 덮어쓰지 않는다.
                    shutil.copyfile(drives.resolve(config.TEST_FOLDER) / name, self.file / name)
                    created.append(name)
        except OSError as error:
            raise StepFailed("테스트 데이터 생성 실패", f"{self.file}에 준비하지 못함: {error}") from error
        return PASS, f"{self.file}: 복사 {', '.join(created) or '없음'} (나머지는 이미 있음)"

    # --- 3~4. 폴더 선택과 메뉴 ---
    def select_file(self):
        if find_dialogs(f"{self.file.name} 속성", WINDOW_PROCESS) or find_dialogs(PICKER_TITLE, WINDOW_PROCESS):
            raise StepFailed("창 중복", f"'{self.file.name} 속성' 또는 사용자 선택 창이 이미 열려 있음. 닫고 다시 실행하세요")
        self.select_item()
        guide_shot.bring_to_front(self.explorer_window)
        wait_settled()
        self.icon_window = self.explorer_window
        self.old_icon = guide_shot.row_icon(self.explorer_window, self.file)    # 11, 14단계에서 비교한다.
        return PASS, f"선택됨: {self.file}"

    def open_menu(self):
        return PASS, self.open_menu_item(MENU_ITEM, MENU_PARENT)

    # --- 5. 공유 설정 창 ---
    def open_dialog(self):
        self.before = self.window_keys()
        self.click_menu(MENU_ITEM)
        title = f"{self.file.name} 속성"

        def share_window():
            # Windows의 일반 속성 창도 제목이 같으므로 공유 체크박스가 있는지까지 본다.
            found = [h for h in find_dialogs(title, WINDOW_PROCESS) if find_control(h, ID_SHARE)]
            return found[0] if len(found) == 1 else None

        self.dialog = self.wait(share_window) or 0
        if not self.dialog:
            texts = " / ".join(f"[{w['title']}] {window_texts(w['handle'])}" for w in self.new_windows(self.before))
            raise StepFailed("공유 설정 화면 미표시", f"'{title}' 창이 열리지 않음. 새로 뜬 창: {texts or '없음'}")
        wait_settled()
        share = find_control(self.dialog, ID_SHARE)
        if is_checked(share):
            self.shoot_window("이미 공유된 폴더의 공유 설정 화면입니다.", self.dialog, share)
            self.press(find_control(self.dialog, ID_CANCEL), "취소")
            raise StepFailed("이미 공유된 폴더", "바꾸지 않고 멈춤. 폴더 우클릭 → [공유] → [공유 폴더 목록]에서 "
                             "공유를 해제한 뒤 다시 실행하세요")
        # 같은 이름의 공유가 이미 있으면 이번 공유의 결과인지 구분할 수 없다.
        if not self.wait(lambda: not self.shared.exists(), 5):
            self.press(find_control(self.dialog, ID_CANCEL), "취소")
            raise StepFailed("공유 이름 중복", f"{self.shared}가 이미 있음. 그 공유를 해제하거나 SHARE_NAME을 바꾸세요")
        return PASS, f"'{title}' 창 확인. 아직 공유하지 않은 폴더임"

    # --- 6. 공유 켜기와 이름 ---
    def share_name(self) -> str:
        edit = uia.by_id(self.dialog, str(ID_NAME))
        return edit.iface_value.CurrentValue if edit else ""

    def set_name(self):
        import win32gui
        share, edit = find_control(self.dialog, ID_SHARE), find_control(self.dialog, ID_NAME)
        self.press(share, "이 폴더를 다른 사람과 공유")
        if not self.wait(lambda: is_checked(share) and win32gui.IsWindowEnabled(edit), 5):
            raise StepFailed("공유 선택 실패", f"공유를 켜지 못함. 화면: {self.screen_text()}")
        with self.recorder.action("입력", f"공유 이름: {SHARE_NAME}"):
            uia.set_value(uia.by_id(self.dialog, str(ID_NAME)), SHARE_NAME)
        if self.share_name() != SHARE_NAME:
            raise StepFailed("공유 이름 입력 실패", f"입력란의 값이 다름: {self.share_name()}")
        add = find_control(self.dialog, ID_ADD)
        self.shoot_window(f"[이 폴더를 다른 사람과 공유]를 체크하고 공유 이름에 '{SHARE_NAME}'를 입력한 뒤 [추가] 버튼을 누릅니다.",
                          self.dialog, share, edit, add)
        return PASS, f"공유 켜짐, 공유 이름: {SHARE_NAME}"

    # --- 7. 공유 대상 선택 ---
    @staticmethod
    def only_targets(rows) -> bool:
        """목록에 신청자와 승인권자가 한 줄씩만 있는지 확인한다."""
        names = [row[0] if row else "" for row in rows]
        return len(names) == len(TARGETS) and all(
            sum(bool(account_pattern(account).search(name)) for name in names) == 1 for _, account in TARGETS)

    @staticmethod
    def row_text(rows) -> str:
        return ", ".join(" ".join(row).strip() for row in rows) or "없음"

    def picked(self) -> list[list[str]]:
        handle = find_control(self.picker, ID_PICKED)
        return list_rows(handle) if handle else []

    def open_finder(self) -> None:
        """사용자 선택 창의 [검색]을 눌러 검색 창을 연다. 이미 열려 있으면 그대로 쓴다."""
        if self.finder and is_open(self.finder):
            return
        self.press(find_control(self.picker, ID_SEARCH), "검색")

        def finder():
            found = [w["handle"] for w in self.dialogs() if find_control(w["handle"], ID_FIND_TEXT)
                     and find_control(w["handle"], ID_FOUND)]
            return found[0] if len(found) == 1 else None

        self.finder = self.wait(finder) or 0
        if not self.finder:
            raise StepFailed("사용자 검색 화면 미표시", f"[검색]을 눌렀지만 검색 창이 열리지 않음. 화면: {self.screen_text()}")

    def search_and_add(self, name: str, account: str) -> None:
        """이름으로 검색해 결과에서 고르고 선택된 목록에 추가한다."""
        self.open_finder()
        with self.recorder.action("입력", f"검색할 이름: {name}"):
            uia.set_value(uia.by_id(self.finder, str(ID_FIND_TEXT)), name)
        find = find_control(self.finder, ID_FIND)
        # 이 버튼은 press()의 메시지로 누르면 ClouDoc(npUI.dll)의 오류로 탐색기가 종료된다. 마우스로 누르면 정상이다.
        # (2026-12-29 VM에서 확인)
        with self.recorder.action("클릭", "검색"):
            uia.by_id(self.finder, str(ID_FIND)).click_input()
        results = find_control(self.finder, ID_FOUND)
        pattern = account_pattern(account)

        def matches():
            """검색 결과(이름, 아이디, 직위, 부서명)에서 이름과 계정 ID가 모두 일치하는 줄."""
            return [row for row in uia.elements(results, "ListItem")
                    if [uia.name_of(cell).lower() for cell in uia.elements(row, "Text")[:2]] == [name.lower(), account.lower()]]

        found = self.wait(matches, 10) or []
        if len(found) != 1:
            raise StepFailed("공유 대상 없음", f"'{name}' 검색 결과에서 계정 ID가 {account}인 사용자가 {len(found)}명. "
                             f"결과: {self.row_text(list_rows(results))}")
        user = found[0]
        with self.recorder.action("선택", uia.name_of(user) or account):
            uia.select(user)
        if not self.wait(lambda: uia.is_selected(user), 5):
            raise StepFailed("공유 대상 선택 실패", f"검색 결과에서 {account}를 선택하지 못함")
        wait_settled()
        add = find_control(self.finder, ID_FIND_ADD)
        self.shoot_window(f"검색할 이름에 '{name}'를 입력하고 [검색] 버튼을 누른 뒤, 결과에서 계정을 선택하고 [추가] 버튼을 누릅니다.",
                          self.finder, find_control(self.finder, ID_FIND_TEXT), find, user, add)
        self.press(add, "추가")
        if not self.wait(lambda: any(row and pattern.search(row[0]) for row in self.picked()), 10):
            raise StepFailed("공유 대상 추가 실패", f"{account}가 선택된 목록에 추가되지 않음. 목록: {self.row_text(self.picked())}")

    def pick_target(self):
        self.press(find_control(self.dialog, ID_ADD), "추가")

        def picker():
            found = [h for h in find_dialogs(PICKER_TITLE, WINDOW_PROCESS) if find_control(h, ID_TREE)]
            return found[0] if len(found) == 1 else None

        self.picker = self.wait(picker) or 0
        if not self.picker:
            raise StepFailed("사용자 선택 화면 미표시", f"'{PICKER_TITLE}' 창이 열리지 않음. 화면: {self.screen_text()}")
        wait_settled()
        self.shoot_window("[검색] 버튼을 누릅니다.", self.picker, find_control(self.picker, ID_SEARCH))
        for name, account in TARGETS:
            self.search_and_add(name, account)
        if is_open(self.finder):
            self.press(find_control(self.finder, ID_FIND_CLOSE), "닫기")
            if not self.wait(lambda: not is_open(self.finder), 10):
                raise StepFailed("화면 전환 실패", f"검색 창이 닫히지 않음. 화면: {self.screen_text()}")
        rows = self.picked()
        if not self.only_targets(rows):
            raise StepFailed("공유 대상 다름", f"선택된 목록이 {TARGET_IDS}와 다름: {self.row_text(rows)}")
        return PASS, f"선택된 목록: {self.row_text(rows)}"

    # --- 8. 공유 대상 확인 ---
    def confirm_target(self):
        ok = find_control(self.picker, ID_OK)
        wait_settled()
        self.shoot_window("현재 선택된 목록에서 신청자와 승인권자를 확인하고 [확인] 버튼을 누릅니다.",
                          self.picker, *uia.elements(find_control(self.picker, ID_PICKED), "ListItem"), ok)
        self.press(ok, "확인")
        if not self.wait(lambda: not is_open(self.picker)):
            raise StepFailed("화면 전환 실패", f"사용자 선택 창이 닫히지 않음. 화면: {self.screen_text()}")
        self.wait(lambda: self.only_targets(self.targets()), 10)
        rows = self.targets()
        if not self.only_targets(rows):
            raise StepFailed("공유 대상 다름", f"공유 대상 목록이 {TARGET_IDS}와 다름: {self.row_text(rows)}")
        return PASS, f"공유 대상: {self.row_text(rows)}"

    def targets(self):
        handle = find_control(self.dialog, ID_TARGETS)
        return list_rows(handle) if handle else []

    # --- 9. 사용 권한 ---
    def select_row(self, row) -> None:
        """공유 대상 목록에서 한 줄을 선택하고, 아래의 권한 칸이 그 사용자의 값으로 바뀌기를 기다린다."""
        if not uia.is_selected(row):
            with self.recorder.action("선택", uia.name_of(row)):
                uia.select(row)
            if not self.wait(lambda: uia.is_selected(row), 5):
                raise StepFailed("공유 대상 선택 실패", f"{uia.name_of(row)}을 선택하지 못함")
            wait_settled()

    def set_permission(self):
        # 권한은 목록에서 선택된 사용자에게 적용되므로 한 명씩 선택해 체크한다.
        rows = uia.elements(find_control(self.dialog, ID_TARGETS), "ListItem")
        if len(rows) != len(TARGETS):
            raise StepFailed("공유 대상 다름", f"공유 대상 목록을 읽지 못함: {self.row_text(self.targets())}")
        full = find_control(self.dialog, ID_FULL)
        for row in rows:
            name = uia.name_of(row)
            self.select_row(row)
            if not is_checked(full):
                self.press(full, f"모든 권한 - 허용 ({name})")
            if not self.wait(lambda: is_checked(full), 5):
                raise StepFailed("권한 선택 실패", f"{name}: 모든 권한의 허용이 체크되지 않음")
            wait_settled()
            last = row is rows[-1]
            self.shoot_window(f"{name}을 선택하고 사용 권한에서 [모든 권한]의 허용을 체크합니다."
                              + (" 모두 체크했으면 [확인] 버튼을 누릅니다." if last else ""),
                              self.dialog, row, full, find_control(self.dialog, ID_OK) if last else None)
        # 다른 사용자를 고른 뒤에도 앞에서 체크한 권한이 남아 있는지 확인한다.
        for row in rows:
            self.select_row(row)
            if not self.wait(lambda: is_checked(full), 5):
                raise StepFailed("권한 선택 실패", f"{uia.name_of(row)}: 모든 권한의 허용이 유지되지 않음")
        return PASS, f"모든 권한 허용됨: {TARGET_IDS}"

    # --- 10. 적용 ---
    def apply(self):
        # 저장 직전에 이름, 대상, 권한이 그대로인지 다시 확인한다.
        if (self.share_name() != SHARE_NAME or not self.only_targets(self.targets())
                or not is_checked(find_control(self.dialog, ID_FULL))):
            raise StepFailed("설정 변경됨", f"저장하지 않음. 이름: {self.share_name()}, 대상: {self.row_text(self.targets())}")
        self.press(find_control(self.dialog, ID_OK), "확인")
        if not self.wait(lambda: self.dialogs() or not is_open(self.dialog), SHARE_TIMEOUT):
            raise StepFailed("공유 적용 실패", "[확인]을 눌렀지만 화면 변화가 없음")
        answered, message = set(), ""
        popups = self.dialogs()
        if popups:
            popup = popups[0]["handle"]
            message = self.wait(lambda: window_texts(popup), 5) or ""
            yes = find_button(popup, "예")
            if len(popups) != 1 or not yes or "공유하시겠습니까" not in message:
                raise StepFailed("공유 적용 실패", f"예상과 다른 창이 표시됨: {message or popups[0]['title']}")
            wait_settled()
            self.shoot_window("안내 내용을 확인하고 [예] 버튼을 누릅니다.", popup, yes)
            self.press(yes, "예")
            self.shared_at = time.monotonic()
            answered.add(popup)

        def finished():
            others = [w for w in self.dialogs() if w["handle"] not in answered]
            return others or not is_open(self.dialog)

        done = self.wait(finished, SHARE_TIMEOUT)
        # 창이 닫힌 뒤 늦게 뜨는 오류 창까지 확인한다.
        others = done if isinstance(done, list) else wait_until(
            lambda: [w for w in self.dialogs() if w["handle"] not in answered], SETTLE, self.stop_event)
        if others:
            raise StepFailed("공유 적용 실패", "공유 후 창이 표시됨: "
                             + " / ".join(f"[{w['title']}] {window_texts(w['handle'])}" for w in others))
        if not done:
            raise StepFailed("공유 적용 실패", f"공유 설정 창이 닫히지 않음. 화면: {self.screen_text()}")
        return PASS, "공유 설정 창이 닫힘" + (f" (안내: {message})" if message else "")

    # --- 11. 아이콘 ---
    def wait_icon(self, timeout: float) -> tuple[bool, int]:
        """폴더 아이콘이 공유 전과 달라질 때까지 F5를 누르며 기다린다. (바뀌었는지, F5를 누른 횟수)"""
        refreshed, next_refresh = 0, time.monotonic() + REFRESH_INTERVAL

        def changed():
            nonlocal refreshed, next_refresh
            try:
                guide_shot.bring_to_front(self.icon_window)
            except RuntimeError:    # 다른 창에 가려져 있으면 다음 차례에 다시 확인한다.
                return False
            icon = guide_shot.row_icon(self.icon_window, self.file)
            if guide_shot.icon_changed(self.old_icon, icon):
                return True
            # 공유가 끝나도 탐색기가 아이콘을 다시 그리지 않는 경우가 있어 새로 고친다.
            if time.monotonic() >= next_refresh and explorer.refresh(self.icon_window):
                self.recorder.record("동작", "새로 고침", "탐색기에서 F5", "수행")
                refreshed, next_refresh = refreshed + 1, time.monotonic() + REFRESH_INTERVAL
            return False

        return bool(wait_until(changed, timeout, self.stop_event, 1)), refreshed

    def shoot_icon(self, caption: str) -> None:
        wait_settled()
        self.recorder.guide(caption, lambda: guide_shot.explorer_view(self.icon_window, self.file), self.icon_window)

    def icon_problem(self, when: str, refreshed: int):
        """아이콘이 그대로일 때의 판정. ClouDoc에 직접 물어 제품이 늦는 것인지 화면만 그대로인지 구분한다."""
        if explorer.marked_as_shared(self.file) is False:
            return (WARNING, f"{when} 아이콘이 그대로임 (F5 {refreshed}번). ClouDoc 클라이언트가 아직 '공유 안 됨'으로 "
                    "답하고 있어 새로 고침으로는 바뀌지 않음", "아이콘 반영 지연 (제품)")
        return WARNING, f"{when} 아이콘이 바뀐 것을 확인하지 못함 (F5 {refreshed}번). 캡처를 확인하세요", "아이콘 변화 없음"

    def check_icon(self):
        found, refreshed = self.wait_icon(ICON_TIMEOUT)
        if not found:   # 공유 여부는 다음 단계에서 확인하므로 멈추지 않는다.
            self.shoot_icon("공유한 직후에는 폴더 아이콘이 바로 바뀌지 않을 수 있습니다. 공유문서함을 연 뒤 다시 확인합니다.")
            return self.icon_problem(f"공유 후 {ICON_TIMEOUT}초 동안", refreshed)
        self.shoot_icon(f"공유가 끝나면 {self.file.name} 폴더의 아이콘에 공유 표시가 추가됩니다.")
        return PASS, "폴더 아이콘이 공유 전과 달라짐" + (f" (F5 {refreshed}번)" if refreshed else "")

    def recheck_icon(self):
        found, refreshed = self.wait_icon(RECHECK_TIMEOUT)
        self.shoot_icon(f"공유문서함을 연 뒤 원래 위치로 돌아오면 {self.file.name} 폴더의 아이콘에 공유 표시가 보입니다. "
                        "(보이지 않으면 F5 키를 눌러 새로 고칩니다)")
        if not found:
            return self.icon_problem("공유문서함을 연 뒤에도", refreshed)
        return PASS, (f"폴더 아이콘이 공유 전과 달라짐. 공유 후 {time.monotonic() - self.shared_at:.0f}초가 지난 때 확인"
                      + (f" (F5 {refreshed}번)" if refreshed else ""))

    # --- 12~13. 공유문서함 ---
    def open_share_box(self):
        if not wait_until(self.shared.is_dir, SHARE_TIMEOUT, self.stop_event, 1):
            names = [p.name for p in self.shared.parent.iterdir()] if self.shared.parent.is_dir() else []
            raise StepFailed("공유 폴더 없음", f"{SHARE_TIMEOUT}초 안에 {self.shared}가 보이지 않음. 폴더 목록: {', '.join(names) or '없음'}")
        if not self.show_in_explorer(self.shared, f"공유문서함({self.shared.drive})으로 이동하면 공유한 폴더가 보입니다."):
            return WARNING, f"공유된 폴더는 있지만 탐색기에서 선택하지 못함: {self.shared}"
        return PASS, f"공유된 폴더 확인: {self.shared}"

    def check_files(self):
        def missing() -> list[str]:
            """공유한 폴더의 원본과 크기가 같은 파일이 아직 없는 문서 이름."""
            result = []
            for name in test_data.FILE_NAMES:
                file = self.shared / name
                if not file.is_file() or file.stat().st_size != (self.file / name).stat().st_size:
                    result.append(name)
            return result

        if not wait_until(lambda: not missing(), SHARE_TIMEOUT, self.stop_event, 1):
            raise StepFailed("공유 파일 없음", f"공유된 폴더에 없거나 크기가 다른 파일: {', '.join(missing())}")
        files = [self.shared / name for name in test_data.FILE_NAMES]
        if not self.show_in_explorer(files[0], "공유된 폴더를 열어 파일 목록을 확인합니다.", files):
            return WARNING, f"파일은 모두 있지만 탐색기에서 표시하지 못함: {self.shared}"
        return PASS, f"공유된 파일 {len(files)}개 확인 (원본과 크기 같음): {', '.join(test_data.FILE_NAMES)}"


def build_steps(stop_event, get_run) -> list[Step]:
    return ShareTest(stop_event, get_run).steps()
