"""스크린 워터마크 테스트: 에이전트의 정책 보기에서 정책이 적용된 계정인지 확인하고, 적용됐으면 흰 화면에서 워터마크를 확인한다.

정책은 관리자가 웹에서 설정하며 정책 이름은 환경마다 다르다. 그래서 이름은 비교하지 않고 '-'인지만 본다.
"""
import socket
from datetime import datetime

from PIL import ImageGrab, ImageOps

import config
from automation import agent_tray, guide_shot, pdf_page
from automation.screenshot import is_blank
from automation.ui_inspect import visible_windows
from automation.white_screen import WhiteScreen
from automation.window_control import wait_until
from tests.base import FAIL, PASS, WARNING, FeatureMissing, Step, StepFailed
from tests.watermark_test import same_letters

TEST_NAME = "스크린 워터마크"
POLICY_NAME = "스크린 워터마크"         # 정책 보기의 '정책 타입'에 표시되는 이름
NOT_APPLIED = "-"
CAUSE_NOT_APPLIED = "정책 미적용"
DRAW_TIMEOUT = 10       # 흰 배경 위에 워터마크가 그려지기를 기다리는 최대 시간(초)
FAINT = 250             # 이 값보다 어두운 점을 찍힌 것으로 본다. 옅은 워터마크도 놓치지 않도록 흰색(255)에 가깝게 둔다.
WHOLE = (0, 0, 1, 1)


def applied(policy: str) -> bool:
    return policy.strip() != NOT_APPLIED


def identity() -> dict[str, list[str]]:
    """워터마크에 찍힐 수 있는 이 PC와 계정의 정보."""
    host = socket.gethostname()
    try:
        addresses = [a for a in socket.gethostbyname_ex(host)[2] if not a.startswith("127.")]
    except OSError:
        addresses = []
    return {"계정": [config.REQUESTER_ID], "날짜": [f"{datetime.now():%Y%m%d}"], "컴퓨터 이름": [host], "IP": addresses}


def marks_on(screen):
    """흰 화면에 찍힌 것이 있으면 글자를 읽기 좋게 진하게 만든 그림, 없으면 None."""
    gray = screen.convert("L")
    if sum(gray.histogram()[:FAINT]) < pdf_page.MIN_INK * gray.width * gray.height:
        return None
    return ImageOps.autocontrast(gray)


def is_white(screen) -> bool:
    """흰 배경이 화면의 절반 넘게 보이는지. (다른 창에 가려졌거나 캡처가 막혔으면 False)"""
    gray = screen.convert("L")
    return sum(gray.histogram()[FAINT:]) > gray.width * gray.height / 2


def judge(screen, overlay: bool, known: dict) -> tuple:
    """흰 배경의 캡처를 판정한다. overlay: ClouDoc이 화면 전체에 덮어 둔 창이 있는지. known: 워터마크에 있을 수 있는 정보"""
    if is_blank(screen) and not is_white(screen):
        return WARNING, "화면 캡처가 막혀 자동으로 판정하지 못함. 화면에 워터마크가 보이는지 직접 확인하세요", "추가 확인 필요"
    if not is_white(screen):
        return WARNING, "흰 배경이 다른 창에 가려져 판정하지 못함. 캡처를 확인하세요", "추가 확인 필요"
    marks = marks_on(screen)
    if marks is None:
        if overlay:
            return (WARNING, "ClouDoc의 워터마크 창은 떠 있지만 캡처에 찍히지 않음. 화면에 워터마크가 보이는지 직접 확인하세요",
                    "추가 확인 필요")
        return FAIL, "정책은 적용되어 있지만 흰 배경에 워터마크가 보이지 않음", "워터마크 없음"
    try:
        text = pdf_page.text_in(marks, pdf_page.marks_in(marks, WHOLE))
    except pdf_page.PdfError as error:
        return WARNING, f"화면에 찍힌 것이 있지만 글자를 읽지 못함 ({error}). 캡처를 확인하세요", "추가 확인 필요"
    letters = same_letters(text)
    found = [name for name, values in known.items() if any(same_letters(v) and same_letters(v) in letters for v in values)]
    if found:
        return PASS, f"흰 배경에 스크린 워터마크가 보임 ({', '.join(found)} 확인): {text[:200]}"
    return (WARNING, f"화면에 찍힌 것이 있지만 계정, 날짜, 컴퓨터 정보가 읽히지 않음. 캡처를 확인하세요: {text[:200] or '읽은 글자 없음'}",
            "추가 확인 필요")


class ScreenWatermarkTest:
    def __init__(self, stop_event, get_run):
        self.stop_event, self.get_run = stop_event, get_run
        self.policy = ""

    @property
    def recorder(self):
        return self.get_run().recorder

    def steps(self) -> list[Step]:
        return [Step("정책확인", f"정책 보기에서 {POLICY_NAME} 정책의 적용 여부를 확인함", self.check_policy),
                Step("워터마크확인", "흰 배경의 화면에 스크린 워터마크가 보임", self.check_watermark)]

    # --- 1. 정책 ---
    def check_policy(self):
        try:
            with self.recorder.action("에이전트 메뉴", agent_tray.POLICY_MENU):
                handle, background = agent_tray.open_policy(self.stop_event)
            policies = agent_tray.read_policies(handle, self.stop_event)
            self.recorder.guide(f"정책 보기에서 {POLICY_NAME}의 '적용된 정책'을 확인합니다.", lambda: {
                "areas": [guide_shot.window_rect(handle)], "marks": self.policy_row(handle)})
        finally:
            agent_tray.close_policy(self.stop_event)
        if not policies:
            raise StepFailed("정책 읽기 실패", "정책 보기 창의 목록을 읽지 못함")
        if POLICY_NAME not in policies:
            raise FeatureMissing("정책 항목 없음", f"정책 보기에 '{POLICY_NAME}' 항목이 없음. 표시된 정책: {', '.join(policies)}")
        self.policy, changed = policies[POLICY_NAME]
        if not self.policy:
            raise StepFailed("정책 읽기 실패", f"'{POLICY_NAME}'의 적용된 정책이 비어 있음")
        how = "마우스와 키보드 없이 확인" if background else "에이전트 우클릭으로 확인"
        if not applied(self.policy):
            self.get_run().skip_reason = f"{POLICY_NAME} 정책이 적용되지 않은 계정이라 확인하지 않음"
            return PASS, f"정책 미적용 계정. 적용된 정책: '{self.policy}' ({how})", CAUSE_NOT_APPLIED
        return PASS, f"정책 적용 계정. 적용된 정책: '{self.policy}', 수정시간: {changed} ({how})"

    @staticmethod
    def policy_row(handle: int) -> list:
        from automation import uia
        return [guide_shot.rect_of(row) for row in uia.elements(handle, "ListItem") if uia.name_of(row) == POLICY_NAME]

    # --- 2. 워터마크 ---
    def check_watermark(self):
        with WhiteScreen() as handle:
            area = guide_shot.rect_of(handle)       # 작업 표시줄을 뺀 주 모니터
            wait_until(lambda: marks_on(ImageGrab.grab(area)) is not None, DRAW_TIMEOUT, self.stop_event)
            self.recorder.guide("흰 배경에서 스크린 워터마크를 확인합니다.", lambda: {"areas": [area]})
            screen, overlay = ImageGrab.grab(area), self.has_overlay()
        return judge(screen, overlay, identity())

    @staticmethod
    def has_overlay() -> bool:
        """ClouDoc 프로그램이 주 모니터 전체를 덮어 둔 창이 있는지. 워터마크는 이런 창에 그려진다."""
        import win32api
        import win32gui
        width, height = win32api.GetSystemMetrics(0), win32api.GetSystemMetrics(1)
        for window in visible_windows():
            if "\\netid\\" in window["exe"].lower():
                left, top, right, bottom = win32gui.GetWindowRect(window["handle"])
                if left <= 0 and top <= 0 and right >= width and bottom >= height:
                    return True
        return False


def build_steps(stop_event, get_run) -> list[Step]:
    return ScreenWatermarkTest(stop_event, get_run).steps()
