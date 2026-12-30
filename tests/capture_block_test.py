"""화면캡처 금지 테스트: 정책 보기에서 정책이 적용된 계정인지 확인하고, 적용됐으면 문서마다 세 가지 방법으로 캡처를 시도한다.

사용자가 정한 기준: 적용된 정책이 '-'이거나 '허용'이 들어 있으면 미적용 계정이다. 그 밖에는 문서가 캡처에서 가려지거나
캡처할 수 없다는 알림이 떠야 정상이다. 막혔는지 확실하지 않으면 PASS로 세지 않는다.
"""
import os
import socket
import time
from datetime import datetime
from pathlib import Path

from PIL import Image, ImageGrab, ImageStat

import config
from automation import capture_tools, clipboard, desktop, guide_shot, proof_card, test_data
from automation.white_screen import WhiteScreen
from automation.window_control import wait_until
from tests.base import FAIL, NOT_TESTED, PASS, WARNING, Step, StepFailed, require_box
from tests.common import NOTEPAD, OFFICE, applied_policy, close_window, document_windows

TEST_NAME = "화면캡처 금지"
POLICY_NAME = "화면 캡처 금지"      # 정책 보기의 '정책 타입'에 표시되는 이름
NOT_APPLIED, ALLOWED = "-", "허용"
CAUSE_NOT_APPLIED = "정책 미적용"
KINDS = {".xlsx": "엑셀", ".pptx": "파워포인트", ".docx": "워드", ".txt": "메모장"}
SHORTCUT, TOOL, PRINT_SCREEN = "Win+Shift+S", "캡처도구", "PrintScreen"
METHODS = (SHORTCUT, TOOL, PRINT_SCREEN)        # 사용자가 적은 순서

OPEN_TIMEOUT = 60       # 문서가 열리기를 기다리는 최대 시간(초)
REACT_TIMEOUT = 6       # 캡처 화면이나 알림이 뜨기를 기다리는 최대 시간(초)
TOOLBAR = (340, 60)     # Win+Shift+S의 도구 모음이 뜨는 화면 위쪽 가운데의 크기
VERDICTS = {PASS: proof_card.BLOCKED, FAIL: proof_card.SHOWN, WARNING: proof_card.UNCLEAR}
SETTLE = 0.7            # 캡처 화면이 다 그려지고 정책이 반응할 시간(초)
FAST = 0.1
SIZE, TOP = (640, 460), 90      # 문서 창의 크기와 위치. 증빙에서 크게 보이게 작게 열고, 위쪽의 캡처 도구 모음과 겹치지 않게 둔다.


def applied(policy: str) -> bool:
    return policy.strip() != NOT_APPLIED and ALLOWED not in policy


def judge(method: str, alert: str, listed: bool, hidden: bool, reacted: bool, likeness: float | None) -> tuple:
    """캡처를 한 번 시도한 결과를 판정한다.

    alert: 캡처 금지 안내의 글자. listed: 그 안내에 이 문서의 프로그램이 있는지. hidden: 문서 창이 캡처에서 제외되었는지.
    reacted: 캡처 화면이 뜨거나 클립보드에 그림이 들어갔는지. likeness: 캡처된 화면이 원래 문서와 닮은 정도 (모르면 None)
    """
    seen = likeness is not None and likeness >= capture_tools.SAME
    if alert and listed:
        return PASS, f"캡처할 수 없다는 알림이 뜸: {alert[:200]}"
    if hidden and seen:
        return WARNING, "문서 창은 캡처에서 제외되어 있지만 캡처된 화면에 문서가 보임. 캡처를 확인하세요", "추가 확인 필요"
    if hidden:
        return PASS, "문서 창이 캡처에서 제외되어 캡처 화면에 문서가 보이지 않음"
    if seen:
        return FAIL, f"정책은 적용되어 있지만 {method} 캡처 화면에 문서가 그대로 보임", "캡처가 막히지 않음"
    if alert:
        return WARNING, f"캡처 금지 알림에 이 문서의 프로그램이 없어 막혔는지 알 수 없음: {alert[:200]}", "추가 확인 필요"
    if not reacted:
        return WARNING, f"{method}을(를) 실행했지만 캡처 화면도 알림도 뜨지 않아 정책이 막은 것인지 알 수 없음", "추가 확인 필요"
    return WARNING, "문서가 캡처 화면에 보이는지 자동으로 판정하지 못함. 캡처를 확인하세요", "추가 확인 필요"


def step_names(files) -> list[str]:
    """문서마다 쓰는 이름. 같은 종류가 둘 이상이면 파일 이름을 쓴다."""
    kinds = [KINDS.get(Path(f).suffix.lower(), Path(f).name) for f in files]
    return [kind if kinds.count(kind) == 1 else Path(f).stem for kind, f in zip(kinds, files)]


class CaptureBlockTest:
    def __init__(self, stop_event, get_run):
        self.stop_event, self.get_run = stop_event, get_run
        self.files = list(config.CAPTURE_BLOCK_FILES)
        self.screen = None          # 뒤에 까는 흰 배경. 다른 창의 내용이 증빙에 찍히지 않게 한다.
        self.path, self.window = None, 0        # 지금 열어 둔 문서
        self.launched = False       # self.path를 이 테스트가 열었는지
        self.policy = ""
        self.opened = None          # 문서가 보일 때의 화면
        self.text = ""              # 파일에서 읽은 문서 내용
        self.placement = None       # 크기를 바꾸기 전의 문서 창
        self.attempts: list[proof_card.Attempt] = []
        self.user_tools = []        # 시작하기 전부터 열려 있던 캡처 도구

    @property
    def recorder(self):
        return self.get_run().recorder

    def wait(self, condition, timeout):
        return wait_until(condition, timeout, self.stop_event, FAST)

    def steps(self) -> list[Step]:
        steps = [Step("정책확인", f"정책 보기에서 {POLICY_NAME} 정책의 적용 여부를 확인함", self.check_policy)]
        for name, title in zip(self.files, step_names(self.files)):
            steps += [Step(f"{title}_{method}", f"{name}을(를) 연 상태에서 {method} 캡처가 막힘",
                           lambda name=name, method=method: self.check(name, method)) for method in METHODS]
        return steps + [Step("증빙요약", "문서와 캡처 방법별 결과를 한 장에 모은 증빙이 저장됨", self.summarize)]

    # --- 1. 정책 ---
    def check_policy(self):
        run = self.get_run()
        run.skip_reason = "정책을 확인하지 못해 실행하지 않음"      # 아래에서 오류가 나도 나머지 단계를 하지 않는다.
        policy, changed, how = applied_policy(POLICY_NAME, self.recorder, self.stop_event)
        self.policy = policy
        if not applied(policy):
            run.skip_reason = f"{POLICY_NAME} 정책이 적용되지 않은 계정이라 확인하지 않음"
            return PASS, f"정책 미적용 계정. 적용된 정책: '{policy}' ({how})", CAUSE_NOT_APPLIED
        run.skip_reason = ""
        return PASS, f"정책 적용 계정. 적용된 정책: '{policy}', 수정시간: {changed} ({how})"

    # --- 2. 문서마다 캡처 시도 ---
    def check(self, name: str, method: str):
        if method == METHODS[0]:
            self.close_document()
            self.open_document(name)
        elif not self.window or self.path.name != name:
            return NOT_TESTED, f"{name}이(가) 열리지 않아 실행하지 않음"
        try:
            return self.try_capture(method)
        finally:
            if method == METHODS[-1]:
                self.close_document()

    def windows(self) -> list[int]:
        return document_windows(self.path, OFFICE + NOTEPAD)

    def open_document(self, name: str) -> None:
        folder = require_box(config.CAPTURE_BLOCK_FOLDER, "CAPTURE_BLOCK_FOLDER")
        path = folder / name
        try:
            folder.mkdir(parents=True, exist_ok=True)
        except OSError as error:
            raise StepFailed("테스트 데이터 생성 실패", f"{folder}를 만들지 못함: {error}") from error
        if not path.exists():
            test_data.create_file(path)
        self.path, self.launched, self.opened = path, False, None
        try:
            self.text = test_data.read_document(path)
        except Exception as error:      # 읽지 못하면 증빙에 창 제목만 적는다.
            self.text = ""
            self.get_run().log(f"{name}의 내용을 읽지 못함: {error}")
        if self.windows():
            raise StepFailed("창 중복", f"{name}이(가) 이미 열려 있음. 닫고 다시 실행하세요")
        run = self.get_run()
        if self.screen is None:
            self.user_tools = capture_tools.tool_windows()
            run.cleanup = self.clean_up
            screen = WhiteScreen()
            screen.__enter__()
            self.screen = screen
        with self.recorder.action("문서 실행", str(path)):
            try:
                os.startfile(path)
            except OSError as error:
                raise StepFailed("문서 열기 실패", f"{name}을(를) 여는 프로그램이 없거나 실행되지 않음: {error}") from error
        self.launched = True
        found = self.wait(self.windows, OPEN_TIMEOUT)
        if not found:
            raise StepFailed("문서 열기 실패", f"{OPEN_TIMEOUT}초 안에 {name}이(가) 열리지 않음")
        self.window = found[0]
        self.place()

    def place(self) -> None:
        import win32con
        import win32gui
        self.placement = win32gui.GetWindowPlacement(self.window)
        win32gui.ShowWindow(self.window, win32con.SW_RESTORE)
        left, top, right, _ = self.area()
        win32gui.SetWindowPos(self.window, 0, (left + right - SIZE[0]) // 2, top + TOP, *SIZE, win32con.SWP_NOZORDER | win32con.SWP_NOACTIVATE)
        self.stop_event.wait(1)     # 늦게 그려지는 리본 메뉴까지 원래 모습에 담는다.

    def area(self) -> tuple:
        """증빙에 담는 화면. 흰 배경이 덮은 곳이라 다른 창의 내용이 찍히지 않는다."""
        return guide_shot.rect_of(self.screen.handle)

    def inside(self, box: tuple) -> tuple:
        """화면 좌표를 area() 그림 안의 좌표로 바꾼다."""
        left, top = self.area()[:2]
        return box[0] - left, box[1] - top, box[2] - left, box[3] - top

    def picture(self, screen):
        """화면 그림에서 문서 창이 있는 자리."""
        return screen.crop(self.inside(guide_shot.window_rect(self.window)))

    def try_capture(self, method: str) -> tuple:
        capture_tools.close_alerts()
        capture_tools.close_tools(self.user_tools)       # 앞 단계에서 늦게 뜬 캡처 화면
        try:
            guide_shot.bring_to_front(self.window)
        except RuntimeError as error:
            raise StepFailed("창 조작 실패", f"문서를 맨 앞으로 가져오지 못해 캡처하지 않음: {error}") from error
        if self.recorder.clean:
            desktop.dismiss_notices()
        self.screen.put_behind(self.window)     # 문서를 닫을 때 앞으로 나온 다른 창이 증빙에 찍히지 않게 한다.
        if method == TOOL and not capture_tools.snipping_tool():
            return WARNING, "이 PC에 캡처 도구가 없어 확인하지 못함", "추가 확인 필요"
        already = capture_tools.hidden_from_capture(self.window)
        # 문서가 보일 때의 모습. 이미 캡처에서 제외되어 있으면 알 수 없다.
        before = None if already else ImageGrab.grab(self.area(), all_screens=True)
        if before is not None and self.opened is None:
            self.opened = before
        number, text = clipboard.change_number(), clipboard.read_text()
        action = {SHORTCUT: capture_tools.snip_shortcut, TOOL: capture_tools.open_snipping_tool,
                  PRINT_SCREEN: capture_tools.print_screen}[method]
        try:
            started = datetime.now()
            action()
            self.recorder.record("동작", "캡처 시도", method, "수행")

            def reacted():
                return capture_tools.alerts() or capture_tools.front_tool() or clipboard.change_number() != number

            self.wait(reacted, REACT_TIMEOUT)
            self.stop_event.wait(SETTLE)
            return self.read_result(method, before, already, number, started)
        finally:
            capture_tools.close_alerts()
            capture_tools.close_tools(self.user_tools)
            time.sleep(0.5)
            if clipboard.change_number() != number and text:        # 글자가 들어 있었으면 되돌려 놓는다.
                clipboard.write_text(text)

    def read_result(self, method: str, before, already: bool, number: int, started: datetime) -> tuple:
        alert, tool = capture_tools.alert_text(), capture_tools.front_tool()
        hidden = capture_tools.hidden_from_capture(self.window)
        copied = capture_tools.clipboard_image() if clipboard.change_number() != number else None
        boxes = [*capture_tools.tool_windows(), *capture_tools.alerts()]
        shown = None
        if copied is not None and not tool:
            screen = self.cut(copied)
        else:
            screen = ImageGrab.grab(self.area(), all_screens=True)
        if tool or copied is not None:
            shown = self.masked(self.picture(screen), boxes)
        likeness = None
        if before is not None and shown is not None:
            likeness = capture_tools.likeness(self.masked(self.picture(before), boxes), shown)
        result = judge(method, alert, capture_tools.names_program(alert, *capture_tools.program_of(self.window)), hidden,
                       bool(tool or copied is not None), likeness)
        note = " (문서를 연 뒤 이미 캡처에서 제외된 상태였음)" if already and result[0] == PASS and hidden and not alert else ""
        if method == TOOL and self.user_tools:
            note += " (이미 열려 있던 캡처 도구로 확인했고, 닫지 않음)"
        actual = result[1] + note
        if method == PRINT_SCREEN and alert and copied is None:
            actual += " / 클립보드에 그림이 들어가지 않음"
        self.prove(method, result[0], screen, bool(alert), hidden, tool, started)
        return (result[0], actual, *result[2:])

    # --- 증빙 ---
    def prove(self, method: str, status: str, screen, alerted: bool, hidden: bool, tool: int, started: datetime) -> None:
        """실제 캡처를 그대로 이 단계의 증빙으로 저장하고, 마지막에 한 장으로 모을 내용을 남긴다."""
        import win32gui
        kind = step_names(self.files)[self.files.index(self.path.name)]
        alert = next(iter(capture_tools.alerts()), 0)
        short = {PASS: "캡처 금지 알림이 뜸" if alerted else "캡처 화면에서 문서가 가려짐", FAIL: "캡처 화면에 문서가 보임",
                 WARNING: "자동으로 판정하지 못함"}[status]
        middle = screen.width // 2
        attempt = proof_card.Attempt(
            kind, self.path.name, method, VERDICTS[status], short, f"{started:%Y-%m-%d %H:%M:%S}", self.opened,
            screen, self.inside(guide_shot.window_rect(self.window)), self.inside(guide_shot.window_rect(alert)) if alert else None,
            hidden, win32gui.GetWindowText(self.window), "{}({})".format(*capture_tools.program_of(self.window)),
            extra=[(middle - TOOLBAR[0] // 2, 0, middle + TOOLBAR[0] // 2, TOOLBAR[1])] if method == SHORTCUT and tool else
            [self.inside(guide_shot.window_rect(t)) for t in capture_tools.tool_windows() if method == TOOL],
            extra_name="캡처 도구 창" if method == TOOL else "", text=self.text)
        self.attempts.append(attempt)
        self.recorder.prove(screen, f"{self.path.name}: {method} 캡처 시도 - {attempt.verdict}. {short}")

    def summarize(self):
        if not self.attempts:
            return NOT_TESTED, "캡처를 시도한 문서가 없어 만들지 않음"
        customer = f"고객사: {config.CUSTOMER_NAME}  |  " if config.CUSTOMER_NAME.strip() else ""
        files = ", ".join(dict.fromkeys(a.file for a in self.attempts))
        lines = [f"{customer}문서: {files}  |  계정: {config.REQUESTER_ID}  |  PC: {socket.gethostname()}",
                 f"적용된 정책: {self.policy}  |  확인 시각: {self.attempts[0].time}"]
        image = proof_card.sheet(self.attempts, METHODS, f"{TEST_NAME} 기능 확인 결과", lines)
        self.recorder.proofs.append(self.recorder.prove(image, "문서와 캡처 방법별 결과를 한 장에 모은 증빙입니다."))
        count = {word: sum(a.verdict == word for a in self.attempts) for word in VERDICTS.values()}
        return PASS, f"캡처 시도 {len(self.attempts)}건: " + ", ".join(f"{word} {n}건" for word, n in count.items() if n)

    def masked(self, image, boxes):
        """문서 위에 뜬 캡처 도구와 알림 창의 자리를 그림의 평균 밝기로 덮어 비교에서 뺀다."""
        area, image = guide_shot.window_rect(self.window), image.convert("L")
        average = round(ImageStat.Stat(image).mean[0])
        for box in boxes:
            part = guide_shot.overlap(guide_shot.window_rect(box), area)
            if part:
                image.paste(average, (part[0] - area[0], part[1] - area[1], part[2] - area[0], part[3] - area[1]))
        return image

    def cut(self, copied: Image.Image) -> Image.Image:
        """클립보드에 들어간 전체 화면에서 area()만큼."""
        import win32api
        left, top = win32api.GetSystemMetrics(76), win32api.GetSystemMetrics(77)      # 모니터가 여러 대일 때의 왼쪽 위
        area = self.area()
        return copied.convert("RGB").crop((area[0] - left, area[1] - top, area[2] - left, area[3] - top))

    # --- 정리 ---
    def close_document(self) -> None:
        """테스트가 연 문서 창만 닫는다. 사용자가 연 다른 문서는 그대로 둔다."""
        handle, self.window, self.launched = self.window, 0, False
        if handle and handle in self.windows():
            with self.recorder.action("창 닫기", self.path.name):
                self.restore(handle)
                close_window(handle)
            if not wait_until(lambda: handle not in self.windows(), 10, self.stop_event, FAST):
                self.get_run().log(f"{self.path.name} 창이 닫히지 않음. 직접 닫아 주세요")

    def restore(self, handle: int) -> None:
        """원래 크기로 되돌린다. Office는 마지막 창 크기를 기억해, 그대로 닫으면 사용자가 여는 다음 문서도 작게 뜬다."""
        import win32gui
        placement, self.placement = self.placement, None
        if placement:
            try:
                win32gui.SetWindowPlacement(handle, placement)
            except win32gui.error:
                pass

    def clean_up(self) -> None:
        self.stop_event = _Never()      # 중단한 뒤에도 정리는 끝까지 한다.
        try:
            capture_tools.close_alerts()
            capture_tools.close_tools(self.user_tools)
            if not self.window and self.launched:   # 문서를 연 직후 중단하면 창이 늦게 뜬다.
                self.window = next(iter(self.windows()), 0)
            self.close_document()
        finally:
            if self.screen:
                self.screen.__exit__()
                self.screen = None


class _Never:
    """켜지지 않는 중단 신호."""
    @staticmethod
    def wait(seconds) -> bool:
        time.sleep(seconds)
        return False


def build_steps(stop_event, get_run) -> list[Step]:
    return CaptureBlockTest(stop_event, get_run).steps()
