"""화면 캡처를 시도하고(Win+Shift+S, 캡처 도구, Print Screen), 정책이 막았는지 읽는다.

정책을 우회하지 않는다. 사용자가 하는 것과 같은 키와 프로그램만 쓰고, 막힌 화면은 막힌 그대로 읽는다.
VM(Windows 10)의 기능 모니터링 기록(2026-12-30 11:06)과 실제 동작에서 확인한 내용:
- Print Screen: '화면 캡처 금지 안내' 창이 뜨고 금지된 프로그램의 이름과 번호가 나온다. 클립보드는 바뀌지 않는다.
- Win+Shift+S, 캡처 도구: 안내 창 없이 문서 창이 캡처에서 제외된다. (창의 표시 속성이 바뀐다)
"""
import ctypes
import os
import shutil
import subprocess

from automation.ui_inspect import visible_windows
from automation.window_control import find_control, find_dialogs, window_texts

ALERT_TITLE, ALERT_PROCESS = "화면 캡처 금지 안내", "npSesMon.exe"
ID_OK, BM_CLICK, WM_CLOSE = 1, 0x00F5, 0x0010
SNIPPING_TOOL = "SnippingTool.exe"
TOOLS = ("snippingtool.exe", "screenclippinghost.exe", "screensketch.exe")      # Windows 10과 11의 캡처 화면
VK_SNAPSHOT, VK_LWIN, VK_SHIFT, VK_S, VK_ESCAPE = 0x2C, 0x5B, 0x10, 0x53, 0x1B
SAME = 0.9      # 두 그림의 모양이 이만큼 닮으면 같은 문서가 보이는 것으로 본다. 캡처 화면이 어두워져도 값은 그대로다.


# --- 캡처 시도 ---
def press(*keys: int) -> None:
    import win32api
    extended = (VK_SNAPSHOT, VK_LWIN)
    for key in keys:
        win32api.keybd_event(key, 0, 1 if key in extended else 0, 0)
    for key in reversed(keys):
        win32api.keybd_event(key, 0, (1 if key in extended else 0) | 2, 0)


def snip_shortcut() -> None:
    press(VK_LWIN, VK_SHIFT, VK_S)


def print_screen() -> None:
    press(VK_SNAPSHOT)


def snipping_tool() -> str:
    """캡처 도구의 실행 파일. 없으면 빈 값."""
    local = os.path.join(os.environ.get("LOCALAPPDATA", ""), "Microsoft", "WindowsApps")     # Windows 11
    return shutil.which(SNIPPING_TOOL) or shutil.which(SNIPPING_TOOL, path=local) or ""


def open_snipping_tool() -> None:
    subprocess.Popen([snipping_tool()])


# --- 화면 읽기 ---
def exe_of(handle: int) -> str:
    import psutil
    import win32process
    try:
        return psutil.Process(win32process.GetWindowThreadProcessId(handle)[1]).name().lower()
    except psutil.Error:
        return ""


def program_of(handle: int) -> tuple[str, int]:
    """창의 (프로그램 이름, 프로세스 번호)."""
    import win32process
    return exe_of(handle), win32process.GetWindowThreadProcessId(handle)[1]


def front_tool() -> int:
    """맨 앞에 있는 캡처 화면. Win+Shift+S의 화면은 창 목록에는 나오지 않고 맨 앞 창으로만 읽힌다."""
    import win32gui
    handle = win32gui.GetForegroundWindow()
    return handle if handle and exe_of(handle) in TOOLS else 0


def tool_windows() -> list[int]:
    return [w["handle"] for w in visible_windows() if w["exe"].lower().rsplit("\\", 1)[-1] in TOOLS]


def alerts() -> list[int]:
    return find_dialogs(ALERT_TITLE, ALERT_PROCESS)


def close_alerts() -> None:
    """안내 창의 [확인]을 누른다."""
    import win32gui
    for handle in alerts():
        button = find_control(handle, ID_OK)
        if button:
            win32gui.PostMessage(button, BM_CLICK, 0, 0)


def alert_text() -> str:
    return " ".join(" ".join(window_texts(handle) for handle in alerts()).split())


def names_program(text: str, program: str, pid: int) -> bool:
    """안내 창의 '금지된 프로그램'에 이 문서의 프로그램이 있는지. 번호가 적혀 있으면 번호까지 본다."""
    text, program = text.lower(), program.lower()
    return f"{program}({pid})" in text or (program in text and f"{program}(" not in text)


def hidden_from_capture(handle: int) -> bool:
    """창이 캡처에서 제외되거나 검게 나오도록 설정되어 있는지. (Windows의 창 표시 속성을 읽기만 한다)"""
    value = ctypes.c_uint(0)
    read = ctypes.windll.user32.GetWindowDisplayAffinity
    return bool(read(ctypes.c_void_p(handle), ctypes.byref(value)) and value.value)


def clipboard_image():
    """클립보드에 들어간 그림. 없으면 None."""
    from PIL import Image, ImageGrab
    try:
        found = ImageGrab.grabclipboard()
    except OSError:
        return None
    return found if isinstance(found, Image.Image) else None


def likeness(before, after) -> float:
    """두 그림의 모양이 닮은 정도(-1~1). 전체가 한 가지 색인 그림은 비교할 수 없어 0."""
    a, b = (list(i.convert("L").resize((240, 160)).tobytes()) for i in (before, after))
    mean_a, mean_b = sum(a) / len(a), sum(b) / len(b)
    spread = sum((x - mean_a) ** 2 for x in a) * sum((y - mean_b) ** 2 for y in b)
    return sum((x - mean_a) * (y - mean_b) for x, y in zip(a, b)) / spread ** 0.5 if spread else 0.0


# --- 정리 ---
def close_tools(keep=()) -> None:
    """테스트가 띄운 캡처 화면만 닫는다. keep: 사용자가 열어 둔 캡처 도구의 창"""
    import win32gui
    front = front_tool()
    if front and front not in keep and front not in tool_windows():
        press(VK_ESCAPE)        # Win+Shift+S의 화면
    for handle in tool_windows():
        if handle not in keep:
            win32gui.PostMessage(handle, WM_CLOSE, 0, 0)
