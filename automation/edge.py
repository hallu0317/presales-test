"""Microsoft Edge 제어: 테스트 전용 프로필로 열고, 주소창에 URL을 붙여넣어 이동한다.

전용 프로필을 쓰는 이유: 평소 쓰는 Edge의 로그인과 설정을 건드리지 않고,
다운로드 폴더를 테스트 폴더로 지정할 수 있으며, 이전 인증 기록이 남지 않는다.
"""
import json
import re
import shutil
import subprocess
import tempfile
import winreg
from pathlib import Path

from automation import clipboard, guide_shot, uia
from automation.ui_inspect import visible_windows
from automation.window_control import DIALOG_CLASS, wait_until
from tests.base import StepFailed

PROFILE_PREFIX = "ClouDoc_AutoTest_edge_"
ADDRESS_CLASS = "OmniboxViewViews"  # Edge와 Chrome 주소창의 클래스 이름
RESULT_TEXT = re.compile(r"인증에|일치하지|올바르지|실패|잘못")  # 인증 결과 문구

# InPrivate와 ImplicitSignin 옵션은 새 프로필이 Windows 계정으로 자동 로그인하거나 동기화하지 않게 한다.
# NativeWinOcclusion 옵션은 다른 창에 가려져도 페이지를 계속 읽을 수 있게 한다.
OPTIONS = ["--no-first-run", "--no-default-browser-check", "--inprivate", "--disable-sync",
           "--disable-features=msImplicitSignin,msEdgeImplicitSignIn,CalculateNativeWinOcclusion",
           "--force-renderer-accessibility", "--new-window"]


def edge_path() -> str:
    key_name = r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\msedge.exe"
    for root in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        try:
            with winreg.OpenKey(root, key_name) as key:
                path = winreg.QueryValueEx(key, "")[0].strip('"')
            if Path(path).is_file():
                return path
        except OSError:
            continue
    raise StepFailed("Edge 없음", "Microsoft Edge가 설치되어 있지 않음")


class Edge:
    extra_args: list[str] = []  # 시험용 추가 옵션

    def __init__(self, download_folder: Path, stop_event):
        self.download_folder, self.stop_event = download_folder, stop_event
        self.process = None
        self.handle = 0

    # --- 시작과 종료 ---
    def start(self, timeout: float, url: str = "about:blank") -> None:
        path = edge_path()
        # 이전 실행에서 남은 전용 프로필을 지운다. (사용 중이면 그대로 둔다)
        for old in Path(tempfile.gettempdir()).glob(PROFILE_PREFIX + "*"):
            shutil.rmtree(old, ignore_errors=True)
        profile = Path(tempfile.mkdtemp(prefix=PROFILE_PREFIX))
        settings = {"download": {"default_directory": str(self.download_folder),
                                 "prompt_for_download": False, "directory_upgrade": True},
                    "savefile": {"default_directory": str(self.download_folder)}}
        (profile / "Default").mkdir()
        (profile / "Default" / "Preferences").write_text(json.dumps(settings), encoding="utf-8")
        self.process = subprocess.Popen([
            path, f"--user-data-dir={profile}", *OPTIONS, *self.extra_args, url])
        self.handle = wait_until(self._main_window, timeout, self.stop_event) or 0
        if not self.handle:
            raise StepFailed("Edge 실행 실패", f"{timeout}초 안에 Edge 창이 열리지 않음")
        guide_shot.resize(self.handle)

    def _main_window(self):
        found = [w["handle"] for w in self.windows() if self.address_bar(w["handle"])]
        return found[0] if found else None

    def close(self) -> None:
        import win32con
        import win32gui
        if self.handle and win32gui.IsWindow(self.handle):
            win32gui.PostMessage(self.handle, win32con.WM_CLOSE, 0, 0)

    # --- 읽기 ---
    def windows(self) -> list[dict]:
        """이 프로그램이 연 Edge의 창만. (사용자가 열어 둔 Edge는 건드리지 않는다)"""
        return [w for w in visible_windows() if self.process and w["pid"] == self.process.pid]

    @staticmethod
    def address_bar(handle: int):
        found = [e for e in uia.elements(handle, "Edit") if e.element_info.class_name == ADDRESS_CLASS]
        return found[0] if found else None

    def page(self):
        """현재 웹 페이지. 아직 없으면 None."""
        found = [d for d in uia.elements(self.handle, "Document") if d.rectangle().height() > 0]
        return found[0] if found else None

    def page_texts(self) -> str:
        page = self.page()
        return " ".join(uia.texts(page))[:500] if page else ""

    # --- 클릭 ---
    def in_front(self) -> bool:
        """맨 앞 창이 이 Edge의 창인지 확인한다. (알림창과 다운로드 표시줄도 포함)"""
        import win32gui
        import win32process
        return win32process.GetWindowThreadProcessId(win32gui.GetForegroundWindow())[1] == self.process.pid

    def bring_to_front(self) -> None:
        if not self.in_front():
            uia.window(self.handle).set_focus()
        if not wait_until(self.in_front, 5, self.stop_event):
            raise StepFailed("Edge 조작 실패", "Edge 창이 맨 앞에 있지 않아 클릭이나 입력을 하지 않음")

    def click(self, element) -> None:
        """찾은 요소를 실제 마우스로 누른다.

        Edge는 팝업과 다운로드를 사용자의 실제 클릭일 때만 허용하는 경우가 있어,
        UI Automation 명령 대신 요소가 표시된 자리를 클릭한다.
        """
        self.bring_to_front()
        element.click_input()

    def press_enter(self, element) -> None:
        """입력란에 커서를 두고 Enter를 누른다."""
        from pywinauto.keyboard import send_keys
        self.bring_to_front()
        element.set_focus()
        send_keys("{ENTER}")

    # --- 이동 ---
    def go(self, url: str, timeout: float) -> None:
        from pywinauto.keyboard import send_keys
        clipboard.write_text(url)  # 정리된 URL만 클립보드에 넣는다.
        self.bring_to_front()
        send_keys("^l")
        send_keys("^v")

        def pasted():
            bar = self.address_bar(self.handle)
            return bar and bar.iface_value.CurrentValue == url

        if not wait_until(pasted, 5, self.stop_event):
            raise StepFailed("Edge 이동 실패", "주소창의 내용이 정리된 URL과 다름")
        if not self.in_front():
            raise StepFailed("Edge 이동 실패", "붙여넣는 동안 다른 창이 앞으로 나와 중단함")
        send_keys("{ENTER}")

    # --- 웹 팝업 ---
    def popup(self, page_button_id):
        """인증 결과 팝업의 (문구, 확인 버튼). 없으면 None.

        브라우저 알림창과, 웹 페이지 안에 그려진 팝업을 모두 찾는다.
        page_button_id는 암호 화면에 원래 있던 확인 버튼이며, 팝업으로 착각하지 않게 제외한다.
        """
        for box in uia.elements(self.handle, "Window"):  # 브라우저 알림창 (alert)
            confirm = uia.button(box, "확인")
            if confirm:
                lines = [t for t in uia.texts(box) if not t.endswith("메시지")]  # '서버의 메시지' 제목 제외
                return " ".join(lines), confirm
        page = self.page()
        for text in uia.elements(page, "Text") if page else []:
            if RESULT_TEXT.search(uia.name_of(text)):
                box = text
                for _ in range(6):  # 문구를 감싼 상자를 위로 올라가며 확인 버튼을 찾는다.
                    box = box.parent()
                    if box is None:
                        break
                    found = [b for b in uia.elements(box, "Button", "Hyperlink")
                             if uia.normalize(uia.name_of(b)) == "확인"
                             and b.element_info.runtime_id != page_button_id]
                    if len(found) == 1:
                        return uia.name_of(text), found[0]
        return None

    # --- 다운로드 질문 ---
    def save_button(self):
        """Edge가 저장 여부를 물을 때 다운로드 표시줄에 나오는 [저장]. (웹 페이지의 버튼은 제외)"""
        # 표시줄은 본창과 별도 창 양쪽에서 읽히므로, 요소의 고유 번호로 중복을 없앤다.
        found = {tuple(b.element_info.runtime_id): b
                 for w in self.windows() for b in uia.elements(w["handle"], "Button")
                 if uia.name_of(b) == "저장" and b.element_info.class_name == "save"}
        return uia.only(list(found.values()))

    def save_dialog_open(self) -> bool:
        """Windows의 '다른 이름으로 저장' 창이 떠서 저장 위치를 묻고 있는지 확인한다."""
        return any(w["class"] == DIALOG_CLASS for w in self.windows())
