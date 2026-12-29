"""ClouDoc 대화상자 제어.

컨트롤은 화면 좌표가 아니라 고유 번호(컨트롤 ID)로 찾는다.
"""
import time

from automation.ui_inspect import visible_windows
from tests.base import StopRequested

DIALOG_CLASS = "#32770"  # Windows 표준 대화상자의 창 클래스


def wait_until(condition, timeout: float, stop_event, interval: float = 0.3):
    """condition()이 참이 될 때까지 기다린다. 시간이 지나면 None을 돌려준다."""
    deadline = time.monotonic() + timeout
    while True:
        value = condition()
        if value:
            return value
        if time.monotonic() >= deadline:
            return None
        if stop_event.wait(interval):
            raise StopRequested


def find_dialogs(title: str, process_name: str) -> list[int]:
    """제목과 프로그램이 정확히 일치하는 대화상자의 창 번호 목록."""
    return [w["handle"] for w in visible_windows()
            if w["title"] == title and w["class"] == DIALOG_CLASS
            and w["exe"].lower().endswith("\\" + process_name.lower())]


def is_open(handle: int) -> bool:
    import win32gui
    return bool(win32gui.IsWindow(handle) and win32gui.IsWindowVisible(handle))


def find_control(dialog: int, control_id: int) -> int | None:
    """대화상자 안에서 화면에 보이는 컨트롤을 찾는다. 정확히 하나가 아니면 None."""
    import win32gui
    found = []

    def collect(handle, _):
        if win32gui.GetDlgCtrlID(handle) == control_id and win32gui.IsWindowVisible(handle):
            found.append(handle)
        return True

    if not is_open(dialog):
        return None
    win32gui.EnumChildWindows(dialog, collect, None)
    return found[0] if len(found) == 1 else None


def control(dialog: int, control_id: int) -> int:
    """find_control과 같지만, 찾지 못하면 오류를 낸다."""
    handle = find_control(dialog, control_id)
    if handle is None:
        raise RuntimeError(f"컨트롤 {control_id}번을 찾지 못함")
    return handle


def find_button(dialog: int, name: str) -> int | None:
    """이름으로 버튼을 찾는다. '후결재'는 '후결재(P)'와 일치한다. 정확히 하나가 아니면 None."""
    import win32gui
    found = []

    def collect(handle, _):
        text = win32gui.GetWindowText(handle).replace("&", "")
        if (win32gui.GetClassName(handle) == "Button" and win32gui.IsWindowVisible(handle)
                and text.split("(")[0].strip() == name):
            found.append(handle)
        return True

    if not is_open(dialog):
        return None
    win32gui.EnumChildWindows(dialog, collect, None)
    return found[0] if len(found) == 1 else None


def list_rows(list_handle: int) -> list[list[str]]:
    """목록의 각 행을 [이름, 크기, 경로, ...] 형태로 읽는다."""
    from pywinauto.uia_element_info import UIAElementInfo
    return [[cell.name for cell in row.children(control_type="Text")]
            for row in UIAElementInfo(list_handle).children(control_type="ListItem")]


def window_texts(handle: int) -> str:
    """창 안의 글자를 한 줄로 모은다. (팝업 문구 기록용, 입력창 값은 읽지 않음)"""
    from pywinauto.uia_element_info import UIAElementInfo
    names = [e.name.strip() for e in UIAElementInfo(handle).descendants(control_type="Text")[:50]]
    return " ".join(dict.fromkeys(n for n in names if n)).replace("\r", " ").replace("\n", " ")
