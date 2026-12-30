"""탐색기에서 파일이나 폴더를 골라 시작하는 테스트(반출 신청, 문서링크, 폴더 공유, 버전관리)의 공통 동작."""
import re
import time
from pathlib import Path

import config
from automation import agent_tray, desktop, drives, explorer, guide_shot, uia
from automation.ui_inspect import MENU_CLASS, read_tree, visible_windows
from automation.window_control import DIALOG_CLASS, wait_until
from tests.base import PASS, FeatureMissing, StepFailed, require_box

TIMEOUT = 20            # 화면이 뜨기를 기다리는 최대 시간(초). 뜨면 바로 다음으로 넘어간다.
MENU_SETTLE = 1         # 메뉴의 항목이 이 시간(초) 동안 그대로이면 다 그려진 것으로 본다.

# 찾는 항목이 들어 있을 수 있는 ClouDoc의 하위 메뉴
MENU_GROUPS = ("링크 공유", "파일 관리", "폴더 관리", "공유")
# ClouDoc이 추가하는 메뉴의 이름. 하나라도 있으면 ClouDoc 메뉴 자체는 정상이다. ('공유'는 Windows에도 있어 뺀다)
CLOUDOC_MENUS = ("반출 신청", "외부DRM 반출 신청", "링크 공유", "문서링크 복사", "대외용 웹링크 복사", "파일 관리", "폴더 관리",
                 "버전 관리", "현재 버전 저장", "대용량 서버 작업", "게스트 관리", "파일 검색", "UNC 복사")

OFFICE = ("excel.exe", "powerpnt.exe", "winword.exe")
NOTEPAD = ("notepad.exe",)


def windows_of(names) -> list[dict]:
    return [w for w in visible_windows() if w["exe"].lower().rsplit("\\", 1)[-1] in names]


def document_windows(path: Path, programs=OFFICE) -> list[int]:
    """path를 연 문서 창. (따로 정하지 않으면 Office만) 제목은 '1등급문서.xlsx - Excel' 또는 '1등급문서 - Excel'."""
    pattern = re.compile(rf"{re.escape(path.stem)}({re.escape(path.suffix)})?(\s.*)?", re.I)
    return [w["handle"] for w in windows_of(programs) if pattern.fullmatch(w["title"])]


def close_window(handle: int) -> None:
    """Office 창 하나를 닫는다. (오른쪽 위의 X와 같다)

    WM_CLOSE를 보내면 Excel은 프로그램 전체를 끝내 사용자가 열어 둔 다른 문서까지 닫으므로 쓰지 않는다.
    """
    import win32con
    import win32gui
    win32gui.PostMessage(handle, win32con.WM_SYSCOMMAND, win32con.SC_CLOSE, 0)


def applied_policy(name: str, recorder, stop_event) -> tuple[str, str, str]:
    """에이전트의 정책 보기에서 name의 (적용된 정책, 수정시간, 확인한 방법)을 읽고 창을 닫는다."""
    def row(handle: int) -> list:
        return [guide_shot.rect_of(r) for r in uia.elements(handle, "ListItem") if uia.name_of(r) == name]

    try:
        with recorder.action("에이전트 메뉴", agent_tray.POLICY_MENU):
            handle, background = agent_tray.open_policy(stop_event)
        policies = agent_tray.read_policies(handle, stop_event)
        recorder.guide(f"정책 보기에서 {name}의 '적용된 정책'을 확인합니다.", lambda: {
            "areas": [guide_shot.window_rect(handle)], "marks": row(handle)})
    finally:
        agent_tray.close_policy(stop_event)
    if not policies:
        raise StepFailed("정책 읽기 실패", "정책 보기 창의 목록을 읽지 못함")
    if name not in policies:
        raise FeatureMissing("정책 항목 없음", f"정책 보기에 '{name}' 항목이 없음. 표시된 정책: {', '.join(policies)}")
    policy, changed = policies[name]
    if not policy:
        raise StepFailed("정책 읽기 실패", f"'{name}'의 적용된 정책이 비어 있음")
    return policy, changed, "마우스와 키보드 없이 확인" if background else "에이전트 우클릭으로 확인"


class FileMenuTest:
    timeout = TIMEOUT
    item_kind = "파일"      # 캡처 설명에 쓰는 말
    file_setting = "TEST_FILE"      # 테스트할 파일을 적는 config.py의 이름

    def __init__(self, stop_event, get_run):
        self.stop_event = stop_event
        self.get_run = get_run          # 실행 중인 TestRun을 돌려주는 함수
        self.file = drives.resolve(getattr(config, self.file_setting))
        self.explorer_window = None

    @property
    def recorder(self):
        return self.get_run().recorder

    def wait(self, condition, timeout=None):
        return wait_until(condition, self.timeout if timeout is None else timeout, self.stop_event)

    # --- 파일 선택과 우클릭 메뉴 ---
    def select_file(self):
        self.file = require_box(getattr(config, self.file_setting), self.file_setting)
        if not self.file.is_file():
            raise StepFailed("테스트 파일 없음", f"config_local.py의 {self.file_setting}을 확인하세요: {self.file}")
        self.select_item()
        return PASS, f"선택됨: {self.file}"

    def select_item(self) -> None:
        """탐색기에서 self.file(파일 또는 폴더) 하나만 선택한다."""
        with self.recorder.action(f"{self.item_kind} 선택", str(self.file)):
            self.explorer_window = explorer.select_file(self.file, self.timeout, self.stop_event)
        if not self.explorer_window:
            raise StepFailed("파일 선택 실패", f"탐색기에서 선택되지 않음: {self.file}")
        guide_shot.resize(self.explorer_window)     # 메뉴까지 한눈에 보이는 크기로 맞춘다.

    def wait_menu(self, *labels: str, known=(), timeout=None) -> bool:
        """labels 중 하나가 보이거나, 메뉴가 다 그려질 때까지 기다린다. known: 새 메뉴로 보지 않을 이전의 항목들."""
        last, since = None, 0.0

        def ready():
            nonlocal last, since
            if any(explorer.find_menu_item(label) for label in labels):
                return True
            names = explorer.menu_names()
            if names != last:
                last, since = names, time.monotonic()
            return bool(names) and names not in known and time.monotonic() - since >= MENU_SETTLE

        return bool(self.wait(ready, timeout))

    def open_menu_item(self, label: str, parent: str = "", shoot: bool = True) -> str:
        """우클릭 메뉴를 열어 label 항목을 찾는다. 찾으면 누를 수 있게 메뉴를 연 채로 둔다.

        클라이언트 버전과 켜진 모듈에 따라 위치가 다르므로 첫 메뉴, parent 안, 나머지 ClouDoc 메뉴 안의 순서로 찾는다.
        """
        if self.recorder.clean:     # 메뉴를 연 뒤에 알림을 치우면 메뉴가 닫힌다.
            desktop.dismiss_notices()
        with self.recorder.action("우클릭", self.file.name):
            clicked = explorer.right_click_selected(self.explorer_window, self.file, 5, self.stop_event)
        self.wait_menu(label, *([parent] if parent else []))
        top = explorer.menu_names()
        if not top:
            raise StepFailed("메뉴 열기 실패", f"우클릭했지만 메뉴가 열리지 않음: {self.file}")
        seen, path = list(top), [label]
        if not self.menu_ready(label):
            for group in dict.fromkeys([parent, *MENU_GROUPS] if parent else MENU_GROUPS):
                item = explorer.find_menu_item(group)
                if not item or not explorer.has_submenu(item):
                    continue
                before = explorer.menu_names()
                self.click_menu(group)
                self.wait_menu(label, known=(top, before), timeout=10)
                seen += [name for name in explorer.menu_names() if name not in seen]
                if self.menu_ready(label):
                    path = [group, label]
                    break
            else:
                self.menu_missing(label, seen)
        if shoot:
            self.shoot_menu(*path)
        where = " → ".join(f"'{name}'" for name in path)
        note = "" if not parent or path[0] == parent else f" ('{parent}' 안이 아닌 곳에서 찾음)"
        return f"{where} 메뉴 확인{note}" + ("" if clicked else " (키보드로 메뉴를 엶)")

    def menu_ready(self, label: str) -> bool:
        """label을 누를 수 있으면 True, 없으면 False. 있지만 누를 수 없으면 이유를 남기고 멈춘다."""
        if explorer.find_menu_item(label):
            return True
        found = explorer.named(explorer.menu_items(), label)
        if not found:
            return False
        self.shoot_missing(f"'{label}' 메뉴를 누를 수 없습니다.")
        if len(found) > 1:
            raise StepFailed("메뉴 중복", f"이름이 '{label}'인 메뉴가 {len(found)}개라 누르지 않음")
        raise FeatureMissing("메뉴 비활성", f"'{label}' 메뉴가 회색으로 표시되어 누를 수 없음. 계정 권한과 서버 정책을 확인하세요")

    def menu_missing(self, label: str, seen: list[str]) -> None:
        """찾는 메뉴가 없을 때의 판정. ClouDoc 메뉴가 전혀 없는 것과 이 기능만 없는 것을 구분한다."""
        cloudoc = [name for name in seen if any(explorer.named([name], known) for known in CLOUDOC_MENUS)]
        if not cloudoc:     # 원인 분석용으로 탐색기 화면 구조를 남긴다.
            lines, _ = read_tree(self.explorer_window, time.monotonic() + 15)
            (self.recorder.folder / "explorer_tree.txt").write_text("\n".join(lines), encoding="utf-8")
        self.shoot_missing(f"우클릭 메뉴에 '{label}'이(가) 없습니다.")
        if not cloudoc:
            raise StepFailed("ClouDoc 메뉴 없음", "우클릭 메뉴에 ClouDoc 항목이 하나도 없음. ClouDoc 로그인 상태와 파일 위치를 "
                             f"확인하세요. 표시된 메뉴: {', '.join(seen) or '없음'}")
        raise FeatureMissing("메뉴 없음", f"다른 ClouDoc 메뉴는 있지만 '{label}'만 없음. 모듈이나 권한이 꺼진 환경이면 정상이고, "
                             f"켜져 있어야 하는 환경이면 제품 오류일 수 있음. 표시된 메뉴: {', '.join(seen)}")

    def shoot_missing(self, caption: str) -> None:
        """열려 있는 메뉴를 증빙으로 캡처하고 닫는다."""
        self.recorder.guide(caption, lambda: {
            "areas": [guide_shot.window_rect(self.explorer_window), *guide_shot.menu_rects()]})
        explorer.close_menu()

    def click_menu(self, label: str) -> None:
        item = explorer.find_menu_item(label)
        if not item:
            raise StepFailed("메뉴 닫힘", f"메뉴가 닫혀 '{label}'을(를) 누르지 못함")
        with self.recorder.action("메뉴 클릭", label):
            item.click_input()

    def shoot_menu(self, *labels: str) -> None:
        """열려 있는 우클릭 메뉴를 캡처한다. labels는 차례로 누를 메뉴 이름."""
        def view():
            items = [explorer.find_menu_item(label) for label in labels]
            return guide_shot.explorer_view(self.explorer_window, self.file,
                                            [guide_shot.rect_of(i) for i in items if i])

        path = " → ".join(f"[{label}]" for label in labels)
        self.recorder.guide(f"{self.file.name} {self.item_kind}{"를" if self.item_kind == "폴더" else "을"} 마우스 오른쪽 버튼으로 누르고 {path} 메뉴를 선택합니다.", view)

    def shoot_window(self, caption: str, handle: int, *targets) -> None:
        """창 하나를 캡처한다. targets는 빨간 테두리로 표시할 요소나 컨트롤."""
        self.recorder.guide(caption, lambda: {
            "areas": [guide_shot.window_rect(handle)],
            "marks": [guide_shot.rect_of(t) for t in targets if t]}, handle)

    def show_in_explorer(self, path, caption: str, files=()) -> bool:
        """탐색기에서 항목을 선택하고 캡처한다. files: 함께 표시할 파일들."""
        with self.recorder.action("탐색기에서 표시", str(path)):
            window = explorer.select_file(path, self.timeout, self.stop_event)
            if window:
                guide_shot.resize(window)
                explorer.bring_to_front(window)
        if window:
            self.recorder.guide(caption, lambda: guide_shot.explorer_view(window, Path(path), files=files), window)
            explorer.close_opened(keep=(window, self.explorer_window))      # 앞에서 보여 준 다른 폴더의 창은 닫는다.
        return bool(window)

    # --- 문서 열고 닫기 ---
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
        for handle in document_windows(self.file):
            with self.recorder.action("창 닫기", self.file.name):
                close_window(handle)
        if not self.wait(lambda: not document_windows(self.file)):
            raise StepFailed("화면 전환 실패", f"{self.file.name} 창이 닫히지 않음")

    # --- 창 비교 도우미 ---
    @staticmethod
    def window_keys() -> set:
        return {(w["handle"], w["title"]) for w in visible_windows()}

    @staticmethod
    def new_windows(known: set) -> list[dict]:
        """이전에 없던 창, 또는 제목이 바뀐 창(브라우저 페이지 이동 등)."""
        return [w for w in visible_windows()
                if (w["handle"], w["title"]) not in known and w["class"] != MENU_CLASS
                and (w["title"] or w["class"] == DIALOG_CLASS or "\\netid\\" in w["exe"].lower())]
