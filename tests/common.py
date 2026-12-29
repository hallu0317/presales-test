"""탐색기에서 파일이나 폴더를 골라 시작하는 테스트(반출 신청, 문서링크, 폴더 공유, 버전관리)의 공통 동작."""
import time
from pathlib import Path

import config
from automation import explorer, guide_shot
from automation.ui_inspect import MENU_CLASS, read_tree, visible_windows
from automation.window_control import DIALOG_CLASS, wait_until
from tests.base import PASS, StepFailed

TIMEOUT = 20            # 화면이 뜨기를 기다리는 최대 시간(초). 뜨면 바로 다음으로 넘어간다.


class FileMenuTest:
    timeout = TIMEOUT
    item_kind = "파일"      # 캡처 설명에 쓰는 말

    def __init__(self, stop_event, get_run):
        self.stop_event = stop_event
        self.get_run = get_run          # 실행 중인 TestRun을 돌려주는 함수
        self.file = Path(config.TEST_FILE)
        self.explorer_window = None

    @property
    def recorder(self):
        return self.get_run().recorder

    def wait(self, condition, timeout=None):
        return wait_until(condition, self.timeout if timeout is None else timeout, self.stop_event)

    # --- 파일 선택과 우클릭 메뉴 ---
    def select_file(self):
        if not config.TEST_FILE.strip() or not self.file.is_file():
            raise StepFailed("테스트 파일 없음", f"config_local.py의 TEST_FILE을 확인하세요: {config.TEST_FILE or '(비어 있음)'}")
        if not explorer.on_cloudoc_drive(self.file):
            raise StepFailed("테스트 경로 오류", f"ClouDoc 기능은 Y: 또는 Z: 드라이브에서만 가능함: {self.file}")
        self.select_item()
        return PASS, f"선택됨: {self.file}"

    def select_item(self) -> None:
        """탐색기에서 self.file(파일 또는 폴더) 하나만 선택한다."""
        with self.recorder.action(f"{self.item_kind} 선택", str(self.file)):
            self.explorer_window = explorer.select_file(self.file, self.timeout, self.stop_event)
        if not self.explorer_window:
            raise StepFailed("파일 선택 실패", f"탐색기에서 선택되지 않음: {self.file}")
        guide_shot.resize(self.explorer_window)     # 메뉴까지 한눈에 보이는 크기로 맞춘다.

    def open_context_menu(self, label: str) -> str:
        """우클릭 메뉴를 열어 label 항목이 있는지 확인한다."""
        with self.recorder.action("우클릭", self.file.name):
            clicked = explorer.right_click_selected(self.explorer_window, self.file, 5, self.stop_event)
        if not self.wait(lambda: explorer.find_menu_item(label)):
            # 원인 분석용으로 탐색기 화면 구조를 남긴다.
            lines, _ = read_tree(self.explorer_window, time.monotonic() + 15)
            (self.recorder.folder / "explorer_tree.txt").write_text("\n".join(lines), encoding="utf-8")
            raise StepFailed("메뉴 없음", f"'{label}' 메뉴를 찾지 못함. 표시된 메뉴: {explorer.menu_names()}")
        return f"'{label}' 메뉴 확인" + ("" if clicked else " (키보드로 메뉴를 엶)")

    def open_submenu(self, parent: str, label: str) -> str:
        """우클릭 메뉴에서 parent를 펼쳐 label 항목이 있는지 확인하고 캡처한다."""
        self.open_context_menu(parent)
        self.click_menu(parent)
        if not self.wait(lambda: explorer.find_menu_item(label), 10):
            raise StepFailed("메뉴 없음", f"'{label}' 메뉴를 찾지 못함. 표시된 메뉴: {explorer.menu_names()}")
        self.shoot_menu(parent, label)
        return f"'{parent}' → '{label}' 메뉴 확인"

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
        return bool(window)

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
