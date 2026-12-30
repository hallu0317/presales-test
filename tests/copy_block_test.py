"""탐색기 복사/이동 통제 테스트: 문서함의 파일과 폴더를 바탕화면으로 복사하면 막히는지 확인한다.

정책 확인 → 항목 선택 → 복사/붙여넣기 → 드래그 앤 드롭 → 결과를 한 장에 모은 증빙
사용자가 정한 기준: 적용된 정책이 '-'이거나 '허용'이 들어 있으면 미적용 계정이라 테스트하지 않는다. 잘라내기는 하지 않는다.
팝업의 제목과 문구는 VM(2026-12-30)에서 확인했다.
"""
import shutil
import socket
import time
from datetime import datetime
from pathlib import Path

from PIL import ImageGrab

import config
from automation import clipboard, copy_card, desktop, explorer, guide_shot, proof_card, test_data, uia
from automation.white_screen import WhiteScreen
from automation.window_control import find_button, find_dialogs, wait_until, window_texts
from tests.base import FAIL, NOT_TESTED, PASS, WARNING, Step, StepFailed, require_box
from tests.common import applied_policy

TEST_NAME = "탐색기 복사/이동 통제"
POLICY_NAME = "탐색기 복사/이동"        # 정책 보기의 '정책 타입'에 표시되는 이름
NOT_APPLIED, ALLOWED = "-", "허용"
CAUSE_NOT_APPLIED = "정책 미적용"
PASTE, DRAG = "복사/붙여넣기 (Ctrl+C → Ctrl+V)", "드래그 앤 드롭"
POPUP_TITLE, BLOCKED_WORD = "파일 복사 및 이동", "차단"
DESKTOP = "바탕화면"
BM_CLICK = 0x00F5
VERDICTS = {PASS: proof_card.BLOCKED, FAIL: proof_card.SHOWN, WARNING: proof_card.UNCLEAR}

OPEN_TIMEOUT = 20       # 탐색기 창과 파일 목록을 기다리는 최대 시간(초)
REACT_TIMEOUT = 15      # 팝업이 뜨거나 파일이 생기기를 기다리는 최대 시간(초)
AFTER_TIMEOUT = 3       # 팝업을 닫은 뒤에도 파일이 생기지 않는지 지켜보는 시간(초)
COPY_TIMEOUT = 60       # 막히지 않았을 때 복사가 끝나기를 기다리는 최대 시간(초)
# 나란히 놓는 두 탐색기 창의 크기. 원본 창이 좁으면 끌어다 놓을 때 목록이 옆으로 밀려 파일 이름이 증빙에서 잘린다.
HEIGHT, SOURCE_WIDTH, TARGET_WIDTH, GAP, TOP = 580, 890, 900, 12, 60


def applied(policy: str) -> bool:
    return policy.strip() != NOT_APPLIED and ALLOWED not in policy


def judge(popup: str, arrived: list, lost: list) -> tuple:
    """복사를 한 번 시도한 결과. arrived: 대상 폴더에 생긴 항목, lost: 원본 폴더에서 사라진 항목"""
    if arrived:
        return (FAIL, f"{'팝업은 떴지만 ' if popup else ''}복사가 막히지 않아 대상 폴더에 생김: {', '.join(arrived)}", "복사가 막히지 않음")
    if lost:
        return FAIL, f"원본 폴더에서 사라진 항목이 있음: {', '.join(lost)}", "원본 없어짐"
    if BLOCKED_WORD in popup:
        return PASS, f"복사가 막히고 팝업이 표시됨: {popup} / 대상 폴더에 생긴 항목 없음"
    if popup:
        return WARNING, f"복사되지 않았지만 팝업이 차단 안내인지 확실하지 않음. 캡처를 확인하세요: {popup}", "추가 확인 필요"
    return WARNING, "대상 폴더에 생긴 항목은 없지만 차단 팝업이 뜨지 않아 정책이 막은 것인지 알 수 없음", "추가 확인 필요"


def item_names(items, files, folder: Path, results: Path) -> list[str]:
    """복사할 항목의 이름. 따로 정하지 않으면 테스트 문서들과 테스트결과 폴더. (같은 폴더에 있을 때만 함께 고를 수 있다)"""
    if items:
        return list(items)
    return [*files, *([results.name] if explorer.same_path(results.parent, folder) else [])]


def remove_copy(source: Path, copy: Path) -> bool:
    """테스트로 생긴 사본을 지운다. 원본에 없는 파일이 들어 있으면 사본이 아닐 수 있어 지우지 않고 False."""
    if copy.is_dir():
        if any(not (source / p.relative_to(copy)).exists() for p in copy.rglob("*")):
            return False
        shutil.rmtree(copy)
    else:
        copy.unlink()
    return True


def empty_point(view: tuple, rows: list[tuple]) -> tuple | None:
    """파일 목록에서 아무 항목도 없는 곳. 폴더 줄에 놓으면 그 폴더 안으로 복사되므로 가까운 곳도 피한다."""
    left, top, right, bottom = view
    middle = (left + right) // 2
    for y in range(bottom - 40, top + 30, -10):
        for x in sorted(range(left + 20, right - 24, 10), key=lambda x: abs(x - middle)):
            if not any(r[0] - 6 <= x <= r[2] + 6 and r[1] - 6 <= y <= r[3] + 6 for r in rows):
                return x, y
    return None


class CopyBlockTest:
    def __init__(self, stop_event, get_run):
        self.stop_event, self.get_run = stop_event, get_run
        self.folder, self.target, self.names = Path(), Path(), []
        self.left = self.right = 0      # 원본 폴더와 대상 폴더의 탐색기 창
        self.screen = None              # 뒤에 까는 흰 배경. 다른 창의 내용이 증빙에 찍히지 않게 한다.
        self.policy, self.text = "", ""
        self.attempts: list[copy_card.Attempt] = []

    @property
    def recorder(self):
        return self.get_run().recorder

    def wait(self, condition, timeout):
        return wait_until(condition, timeout, self.stop_event)

    def steps(self) -> list[Step]:
        return [Step("정책확인", f"정책 보기에서 {POLICY_NAME} 정책의 적용 여부를 확인함", self.check_policy),
                Step("항목준비", "복사할 파일과 폴더, 대상 폴더가 탐색기에 나란히 열림", self.prepare),
                Step("복사붙여넣기", "복사가 막히고 팝업이 뜨며, 대상 폴더에 파일이 생기지 않음", lambda: self.attempt(PASTE)),
                Step("드래그앤드롭", "복사가 막히고 팝업이 뜨며, 대상 폴더에 파일이 생기지 않음", lambda: self.attempt(DRAG)),
                Step("증빙요약", "방법별 결과를 한 장에 모은 증빙이 저장됨", self.summarize)]

    # --- 1. 정책 ---
    def check_policy(self):
        run = self.get_run()
        run.skip_reason = "정책을 확인하지 못해 실행하지 않음"      # 아래에서 오류가 나도 나머지 단계를 하지 않는다.
        self.policy, changed, how = applied_policy(POLICY_NAME, self.recorder, self.stop_event)
        if not applied(self.policy):
            run.skip_reason = f"{POLICY_NAME} 정책이 적용되지 않은 계정이라 확인하지 않음"
            return PASS, f"정책 미적용 계정. 적용된 정책: '{self.policy}' ({how})", CAUSE_NOT_APPLIED
        run.skip_reason = ""
        return PASS, f"정책 적용 계정. 적용된 정책: '{self.policy}', 수정시간: {changed} ({how})"

    # --- 2. 준비 ---
    def prepare(self):
        run = self.get_run()
        run.skip_reason = "준비하지 못해 실행하지 않음"
        test_data.prepare()
        self.folder = require_box(config.TEST_FOLDER, "TEST_FOLDER")
        self.names = item_names(config.COPY_BLOCK_ITEMS, config.TEST_FILE_NAMES, self.folder, require_box(config.RESULT_FOLDER, "RESULT_FOLDER"))
        self.target = self.target_folder()
        missing = [n for n in self.names if not (self.folder / n).exists()]
        if missing:
            raise StepFailed("테스트 파일 없음", f"{self.folder}에 없음: {', '.join(missing)}. COPY_BLOCK_ITEMS를 확인하세요")
        same = self.arrived()
        if same:        # 사용자의 파일일 수 있으므로 지우거나 덮어쓰지 않는다.
            raise StepFailed("같은 이름 있음", f"{self.target}에 이미 있음: {', '.join(same)}. 옮기거나 지운 뒤 다시 실행하세요")
        if self.popups():
            raise StepFailed("창 중복", f"'{POPUP_TITLE}' 창이 이미 떠 있음. 닫고 다시 실행하세요")
        self.text = clipboard.read_text()
        run.cleanup = self.clean_up
        self.left, self.right = self.open(self.folder), self.open(self.target)
        screen = WhiteScreen()
        screen.__enter__()
        self.screen = screen
        self.place()
        self.select()
        self.recorder.guide("왼쪽은 문서함의 원본 폴더, 오른쪽은 붙여 넣을 대상 폴더입니다.", lambda: {
            "areas": [guide_shot.window_rect(h) for h in (self.left, self.right)], "marks": [m for m in [self.selected_area()] if m]})
        run.skip_reason = ""
        return PASS, f"복사할 항목: {', '.join(self.names)} / 원본: {self.folder} / 대상: {self.target}"

    @staticmethod
    def target_folder() -> Path:
        import win32com.client
        value = config.COPY_BLOCK_TARGET_FOLDER.strip()
        path = Path(win32com.client.Dispatch("WScript.Shell").SpecialFolders("Desktop") if value == DESKTOP else value)
        if not path.is_absolute() or not path.is_dir():
            raise StepFailed("대상 폴더 없음", f"COPY_BLOCK_TARGET_FOLDER는 '{DESKTOP}' 또는 이미 있는 폴더의 전체 경로여야 함: {path}")
        return path

    def open(self, folder: Path) -> int:
        with self.recorder.action("폴더 열기", str(folder)):
            handle = explorer.open_folder(folder, OPEN_TIMEOUT, self.stop_event)
        if not handle:
            raise StepFailed("탐색기 열기 실패", f"{OPEN_TIMEOUT}초 안에 열리지 않음: {folder}")
        return handle

    def place(self) -> None:
        """흰 배경 앞에 두 창을 나란히 놓는다. 화면이 좁으면 비율을 지켜 줄인다."""
        import win32con
        import win32gui
        left, top, right, bottom = self.area()
        scale = min(1, (right - left - 3 * GAP) / (SOURCE_WIDTH + TARGET_WIDTH))
        widths = [int(w * scale) for w in (SOURCE_WIDTH, TARGET_WIDTH)]
        x = left + (right - left - sum(widths) - GAP) // 2
        for handle, width in zip((self.left, self.right), widths):
            win32gui.ShowWindow(handle, win32con.SW_RESTORE)
            win32gui.SetWindowPos(handle, 0, x, top + TOP, width, min(HEIGHT, bottom - top - 2 * TOP), win32con.SWP_NOZORDER | win32con.SWP_NOACTIVATE)
            x += width + GAP

    def area(self) -> tuple:
        return guide_shot.rect_of(self.screen.handle)

    # --- 3~4. 복사 시도 ---
    @staticmethod
    def popups() -> list[int]:
        return find_dialogs(POPUP_TITLE, "explorer.exe")

    def arrived(self) -> list[str]:
        return [n for n in self.names if (self.target / n).exists()]

    def select(self) -> None:
        """두 창을 앞에 놓고 원본 창에서 복사할 항목만 고른다."""
        try:
            for handle in (self.right, self.left):
                guide_shot.bring_to_front(handle)
        except RuntimeError as error:
            raise StepFailed("창 조작 실패", f"탐색기를 맨 앞으로 가져오지 못함: {error}") from error
        if not self.wait(lambda: explorer.select_items(self.left, self.names), OPEN_TIMEOUT):
            raise StepFailed("파일 선택 실패", f"탐색기에서 {len(self.names)}개를 고르지 못함: {', '.join(self.names)}")

    def rows(self) -> list:
        return guide_shot.explorer_rows(uia.elements(self.left))

    def selected_area(self) -> tuple | None:
        rows = self.rows()
        found = [guide_shot.name_rect(row, Path(n)) for n in self.names if (row := guide_shot.find_row(rows, Path(n)))]
        return guide_shot.union(found) if found else None

    def paste(self) -> None:
        from pywinauto.keyboard import send_keys
        number = clipboard.change_number()
        with self.recorder.action("복사 (Ctrl+C)", f"{len(self.names)}개 항목"):
            send_keys("^c")
        if not self.wait(lambda: clipboard.change_number() != number or self.popups(), 5):
            raise StepFailed("복사 실패", "Ctrl+C를 눌렀지만 클립보드가 바뀌지 않음")
        if self.popups():       # 붙여 넣기 전부터 막는 환경
            return
        guide_shot.bring_to_front(self.right)
        with self.recorder.action("붙여넣기 (Ctrl+V)", str(self.target)):
            send_keys("^v")

    def drag(self) -> None:
        import win32gui
        from pywinauto import mouse
        row = guide_shot.find_row(self.rows(), Path(self.names[0]))
        items = uia.elements(self.right)
        view = uia.only([i for i in items if i.element_info.class_name == "UIItemsView"])
        end = empty_point(guide_shot.rect_of(view), [guide_shot.rect_of(r) for r in guide_shot.explorer_rows(items)]) if view else None
        if not row or not end:
            raise StepFailed("화면 구성 다름", "끌어올 파일이나 대상 폴더의 빈 곳을 찾지 못함. 대상 폴더의 항목이 많으면 COPY_BLOCK_TARGET_FOLDER를 바꾸세요")
        box = guide_shot.name_rect(row, Path(self.names[0]))
        start = box[0] + 12, (box[1] + box[3]) // 2
        if [win32gui.GetAncestor(win32gui.WindowFromPoint(p), 2) for p in (start, end)] != [self.left, self.right]:
            raise StepFailed("창 조작 실패", "다른 창이 탐색기를 가리고 있어 끌어다 놓지 않음")
        with self.recorder.action("드래그 앤 드롭", f"{len(self.names)}개 항목 → {self.target}"):
            mouse.press(coords=start)
            try:
                for n in range(1, 21):
                    time.sleep(0.04)
                    mouse.move(coords=tuple(a + (b - a) * n // 20 for a, b in zip(start, end)))
                time.sleep(0.4)
            finally:
                mouse.release(coords=end)

    def attempt(self, method: str):
        self.select()
        if self.recorder.clean:
            desktop.dismiss_notices()
        items, started = self.selected_area(), datetime.now()
        self.paste() if method == PASTE else self.drag()
        self.wait(lambda: self.popups() or self.arrived(), REACT_TIMEOUT)
        self.stop_event.wait(0.7)       # 팝업이 다 그려질 시간
        popups = self.popups()
        text = " / ".join(window_texts(p) for p in popups)
        shot, popup = ImageGrab.grab(self.area(), all_screens=True), guide_shot.window_rect(popups[0]) if popups else None
        self.close_popups()
        # 팝업만 뜨고 복사는 되는 경우를 가려내기 위해, 닫은 뒤에도 잠깐 지켜본다.
        arrived = self.wait(self.arrived, AFTER_TIMEOUT) or []
        if arrived:
            arrived = self.settled()
            shot, popup = ImageGrab.grab(self.area(), all_screens=True), None
        result = judge(text, arrived, [n for n in self.names if not (self.folder / n).exists()])
        self.prove(method, result[0], text, started, shot, items, popup, arrived)
        self.remove_copies()
        return result

    def settled(self) -> list[str]:
        """복사가 끝날 때까지 기다린 뒤 대상 폴더에 생긴 항목."""
        last = None

        def same():
            nonlocal last
            now = [(str(p), p.stat().st_size) for n in self.arrived() for p in [self.target / n, *(self.target / n).rglob("*")] if p.exists()]
            done, last = now == last, now
            return done

        wait_until(same, COPY_TIMEOUT, self.stop_event, 1.5)
        return self.arrived()

    def close_popups(self) -> None:
        import win32gui
        for popup in self.popups():
            button = find_button(popup, "확인")
            if button:
                with self.recorder.action("클릭", f"{POPUP_TITLE} 확인"):
                    win32gui.PostMessage(button, BM_CLICK, 0, 0)
        if not self.wait(lambda: not self.popups(), 5):
            raise StepFailed("화면 전환 실패", f"'{POPUP_TITLE}' 팝업이 닫히지 않음. 직접 닫아 주세요")

    def remove_copies(self) -> None:
        """막히지 않아 생긴 사본을 지운다. 시작할 때 같은 이름이 없었으므로 이 테스트가 만든 것이다."""
        for name in self.arrived():
            try:
                removed = (self.folder / name).exists() and remove_copy(self.folder / name, self.target / name)
            except OSError as error:
                self.get_run().log(f"사본을 지우지 못함: {error}")
                removed = False
            self.recorder.record("정리", "사본 지움" if removed else "사본을 남겨 둠. 직접 확인하세요", str(self.target / name))

    # --- 증빙 ---
    def prove(self, method, status, text, started, shot, items, popup, arrived) -> None:
        left, top = self.area()[:2]

        def inside(box):
            return (box[0] - left, box[1] - top, box[2] - left, box[3] - top) if box else None

        a = copy_card.Attempt(method, VERDICTS[status], text, f"{started:%H:%M:%S}", shot, inside(guide_shot.window_rect(self.left)),
                              inside(guide_shot.window_rect(self.right)), inside(items), inside(popup), list(self.names), arrived)
        self.attempts.append(a)
        self.recorder.prove(shot.crop(a.scene()), f"{method}: {a.verdict}. {text or '팝업 없음'}")

    def summarize(self):
        if not self.attempts:
            return NOT_TESTED, "복사를 시도하지 못해 만들지 않음"
        customer = f"고객사: {config.CUSTOMER_NAME}  |  " if config.CUSTOMER_NAME.strip() else ""
        lines = [f"{customer}계정: {config.REQUESTER_ID}  |  PC: {socket.gethostname()}  |  적용된 정책: {self.policy}  |  {datetime.now():%Y-%m-%d}",
                 f"원본: {self.folder}  →  대상: {self.target}", f"복사할 항목: {', '.join(self.names)}"]
        image = copy_card.sheet(self.attempts, f"{TEST_NAME} 기능 확인 결과", lines)
        self.recorder.proofs.append(self.recorder.prove(image, "방법별 결과를 한 장에 모은 증빙입니다."))
        return PASS, " / ".join(f"{a.method}: {a.verdict}" for a in self.attempts)

    # --- 정리 ---
    def clean_up(self) -> None:
        """탐색기 창은 실행이 끝날 때 함께 닫힌다. 팝업이 남아 있으면 닫히지 않으므로 먼저 닫는다."""
        import win32gui
        try:
            for popup in self.popups():
                button = find_button(popup, "확인")
                if button:
                    win32gui.PostMessage(button, BM_CLICK, 0, 0)
            self.remove_copies()
            if self.text:       # 클립보드에 글자가 들어 있었으면 되돌려 놓는다.
                clipboard.write_text(self.text)
        finally:
            if self.screen:
                self.screen.__exit__()
                self.screen = None


def build_steps(stop_event, get_run) -> list[Step]:
    return CopyBlockTest(stop_event, get_run).steps()
