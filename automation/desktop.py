"""캡처에 테스트와 관련 없는 창이 찍히지 않게 화면을 정리한다.

테스트를 시작할 때: 탐색기 창은 닫고, 다른 프로그램의 창은 최소화했다가 끝나면 되돌린다. (tidy, restore)
캡처하기 직전: Windows 알림을 알림 센터로 보내고, 캡처할 창을 가린 다른 창을 뒤로 보낸다. (clear)
저장하지 않은 내용이 있을 수 있어 다른 프로그램은 끄지 않는다. ClouDoc의 창과 팝업은 테스트 대상이므로 건드리지 않는다.
"""
import ctypes
import time
from ctypes import wintypes

import config
from automation import explorer, guide_shot, uia
from automation.capture_tools import TOOLS, exe_of
from automation.ui_inspect import MENU_CLASS, visible_windows

KEEP, MINIMIZE, LOWER = "그대로 둠", "최소화", "뒤로 보냄"
EXPLORER_CLASS, CORE_CLASS = "CabinetWClass", "Windows.UI.Core.CoreWindow"      # CoreWindow: 시작 메뉴, 입력기, 알림 같은 Windows의 화면
SHELL_CLASSES = {"Progman", "WorkerW", "Shell_TrayWnd", "Shell_SecondaryTrayWnd", CORE_CLASS, MENU_CLASS}
NOTICE_PROGRAM, NOTICE_TITLES = "shellexperiencehost.exe", ("새 알림", "New notification")
DISMISS_ID = "DismissButton"    # 알림의 [이 알림을 알림 센터로 이동] 버튼
NOTICE_WAIT = 6                 # 버튼으로 보내지 못한 알림이 스스로 사라지기를 기다리는 최대 시간(초)

minimized: list[tuple[int, int]] = []       # tidy가 최소화한 창: (창 번호, 프로세스 번호)


def program(window: dict) -> str:
    return window["exe"].lower().rsplit("\\", 1)[-1]


def is_cloudoc(window: dict) -> bool:
    return "\\netid\\" in window["exe"].lower() or program(window) == config.CLOUDOC_PROCESS.lower()


def is_cloaked(handle: int) -> bool:
    """창은 열려 있지만 Windows가 화면에서만 숨긴 상태 (DWMWA_CLOAKED). 닫은 알림의 창도 이렇게 남아 있다."""
    hidden = wintypes.DWORD()
    ctypes.windll.dwmapi.DwmGetWindowAttribute(wintypes.HWND(handle), 14, ctypes.byref(hidden), ctypes.sizeof(hidden))
    return bool(hidden.value)


def windows() -> list[dict]:
    """화면에 보이는 창과 그 상태. 앞에 있는 창부터 차례로 나온다."""
    import win32con
    import win32gui
    found = []
    for w in visible_windows():
        try:
            style, extra = win32gui.GetWindowLong(w["handle"], win32con.GWL_STYLE), win32gui.GetWindowLong(w["handle"], win32con.GWL_EXSTYLE)
            found.append({**w, "rect": guide_shot.window_rect(w["handle"]), "cloaked": is_cloaked(w["handle"]),
                          "overlay": bool(extra & win32con.WS_EX_TRANSPARENT), "minimizable": bool(style & win32con.WS_MINIMIZEBOX),
                          "minimized": bool(win32gui.IsIconic(w["handle"])), "owner": win32gui.GetWindow(w["handle"], win32con.GW_OWNER)})
        except win32gui.error:      # 읽는 사이에 닫힌 창
            continue
    return found


def what_to_do(w: dict) -> str:
    left, top, right, bottom = w["rect"]
    if (w["cloaked"] or w["overlay"] or w["minimized"] or right - left < 10 or bottom - top < 10
            or w["class"] in SHELL_CLASSES or is_cloudoc(w) or program(w) in TOOLS):
        return KEEP
    return MINIMIZE if w["minimizable"] else LOWER


def over(found: list[dict], areas, front: dict) -> list[dict]:
    """front보다 앞에 있으면서 캡처할 영역을 가린 창. areas에 들어 있는 창과 같은 프로그램의 창은 테스트하는 화면이다."""
    ahead = found[:next((n for n, w in enumerate(found) if w["handle"] == front["handle"]), 0)]
    return [w for w in ahead if w["pid"] != front["pid"] and w["rect"] not in [tuple(a) for a in areas]
            and what_to_do(w) in (MINIMIZE, LOWER) and any(guide_shot.overlap(w["rect"], a) for a in areas)]


def lower(handle: int) -> None:
    """'항상 위' 창이어도 맨 뒤로 보낸다. 닫지 않는다."""
    import win32con
    import win32gui
    flags = win32con.SWP_NOMOVE | win32con.SWP_NOSIZE | win32con.SWP_NOACTIVATE
    for place in (win32con.HWND_NOTOPMOST, win32con.HWND_BOTTOM):
        try:
            win32gui.SetWindowPos(handle, place, 0, 0, 0, 0, flags)
        except win32gui.error:      # 관리자 권한으로 실행된 창
            return


def notices() -> list[int]:
    """화면에 뜬 Windows 알림. 일반 창 목록(EnumWindows)에는 나오지 않아 클래스와 제목으로 찾는다. (VM에서 2026-12-30 확인)"""
    import win32gui
    found = []
    for title in NOTICE_TITLES:
        handle = win32gui.FindWindow(CORE_CLASS, title)
        if handle and win32gui.IsWindowVisible(handle) and not is_cloaked(handle) and exe_of(handle) == NOTICE_PROGRAM:
            found.append(handle)
    return found


def dismiss_notices() -> int:
    """화면에 뜬 Windows 알림을 알림 센터로 보낸다. 내용은 지워지지 않는다.

    열려 있는 우클릭 메뉴가 함께 닫히므로, 메뉴를 열기 전에 부른다. (VM에서 2026-12-30 확인)
    """
    count, deadline = 0, time.monotonic() + NOTICE_WAIT
    while (found := notices()) and time.monotonic() < deadline:
        for handle in found:
            button = uia.by_id(handle, DISMISS_ID)
            if button:
                try:
                    uia.press(button)
                    count += 1
                except Exception:       # 누르는 사이에 사라진 알림
                    pass
        time.sleep(0.5)
    return count


def clear(areas) -> list[str]:
    """캡처 직전에 부른다. 치운 창의 제목을 돌려준다."""
    import win32gui
    sent = []
    if guide_shot.menu_rects():     # 알림을 누르면 메뉴가 닫힌다. 캡처할 곳을 가렸을 때만 스스로 사라지기를 기다린다.
        deadline = time.monotonic() + NOTICE_WAIT
        while any(guide_shot.overlap(guide_shot.window_rect(n), a) for n in notices() for a in areas) and time.monotonic() < deadline:
            time.sleep(0.3)
    else:
        sent = ["Windows 알림"] * dismiss_notices()
    found, handle = windows(), win32gui.GetForegroundWindow()
    front = next((w for w in found if w["handle"] == handle), None)
    covering = over(found, areas, front) if front else []
    for w in covering:
        lower(w["handle"])
    if sent or covering:
        time.sleep(0.4)     # 가려졌던 창이 다시 그려질 시간
    return sent + [w["title"] or program(w) for w in covering]


def close_explorers() -> int:
    """열려 있는 탐색기 창을 닫는다. 대화상자가 떠 있는 탐색기는 작업 중일 수 있어 닫지 않는다."""
    import win32con
    import win32gui
    closed = 0
    for handle in {number for number, _, _ in explorer.shell_windows()}:
        if win32gui.IsWindow(handle) and win32gui.GetClassName(handle) == EXPLORER_CLASS and not explorer.has_dialog(explorer.process_of(handle)):
            win32gui.PostMessage(handle, win32con.WM_CLOSE, 0, 0)
            closed += 1
    deadline = time.monotonic() + 3
    while closed and time.monotonic() < deadline and any(w["class"] == EXPLORER_CLASS for w in visible_windows()):
        time.sleep(0.2)
    return closed


def tidy() -> str:
    """테스트를 시작하기 전에 관련 없는 창을 치우고, 한 일을 글로 돌려준다."""
    import win32con
    import win32gui
    closed, sent, names = close_explorers(), dismiss_notices(), []
    for w in windows():
        todo = what_to_do(w)
        if todo == MINIMIZE and not w["owner"]:
            ctypes.windll.user32.ShowWindowAsync(w["handle"], win32con.SW_SHOWMINNOACTIVE)      # 응답이 없는 프로그램을 기다리지 않는다.
            minimized.append((w["handle"], w["pid"]))
            names.append(w["title"] or program(w))
        elif todo == LOWER:
            lower(w["handle"])
    return f"화면 정리: 탐색기 창 {closed}개 닫음, 다른 창 {len(names)}개 최소화, 알림 {sent}개를 알림 센터로 보냄"


def restore() -> None:
    """tidy가 최소화한 창을 되돌린다. 사용자가 그동안 직접 연 창은 그대로 둔다."""
    import win32con
    import win32gui
    while minimized:        # 뒤에 있던 창부터 되돌려 원래 순서를 지킨다.
        handle, process = minimized.pop()
        if win32gui.IsWindow(handle) and win32gui.IsIconic(handle) and explorer.process_of(handle) == process:
            ctypes.windll.user32.ShowWindowAsync(handle, win32con.SW_RESTORE)
