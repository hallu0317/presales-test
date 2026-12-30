"""ClouDoc 에이전트의 트레이 메뉴와 '정책 보기' 창.

백그라운드 방식은 트레이 아이콘에 우클릭 메시지를 보내고 메뉴 항목을 UI Automation으로 실행한다. 마우스와 키보드를 쓰지 않는다.
사용자가 여는 것과 같은 창을 열어 읽고 닫을 뿐이며, 에이전트의 설정이나 저장된 값은 건드리지 않는다.
창 클래스와 컨트롤 번호는 VM(Windows 10)의 기능 모니터링 기록(2026-12-30 10:46)과 실제 창에서 확인했다.
"""
import config
from automation import uia
from automation.ui_inspect import MENU_CLASS, visible_windows
from automation.window_control import find_control, find_dialogs, is_open, list_rows, wait_until
from tests.base import StepFailed

AGENT_WINDOW = "PlusDriveSystemTrayClass"       # 에이전트의 숨은 창. 제목이 트레이 아이콘의 이름과 같다.
TRAY_WINDOWS = ("Shell_TrayWnd", "NotifyIconOverflowWindow", "TopLevelWindowForOverflowXamlIsland")
OVERFLOW_BUTTONS = ("알림 펼침", "숨겨진 아이콘 표시")      # 숨겨진 아이콘을 펼치는 버튼 (Windows 10, 11)
POLICY_MENU, POLICY_TITLE = "정책 보기", "정책 보기"
LOGIN_MENU = "서버 접속"        # 로그인하지 않았을 때만 있는 메뉴
ID_POLICY_LIST, ID_CLOSE = 7001, 7004
WM_MOUSEMOVE, WM_RBUTTONDOWN, WM_RBUTTONUP = 0x0200, 0x0204, 0x0205
WM_KEYDOWN, WM_KEYUP, VK_ESCAPE, BM_CLICK = 0x0100, 0x0101, 0x1B, 0x00F5
FAST = 0.05     # 메뉴와 창이 뜨는지 확인하는 간격(초)


def icon_name() -> str:
    import win32gui
    handle = win32gui.FindWindow(AGENT_WINDOW, None)
    name = win32gui.GetWindowText(handle).strip() if handle else ""
    if not name:
        raise StepFailed("에이전트 없음", "실행 중인 ClouDoc 에이전트를 찾지 못함. ClouDoc 실행과 로그인 상태를 확인하세요")
    return name


def from_agent(window: dict) -> bool:
    return window["exe"].lower().endswith("\\" + config.CLOUDOC_PROCESS.lower())


# --- 트레이 메뉴 ---
def close_menus() -> None:
    """열려 있는 메뉴를 닫는다. 메뉴 창에만 메시지를 보내므로 다른 프로그램에 키가 입력되지 않는다."""
    import win32gui
    for window in visible_windows():
        if window["class"] == MENU_CLASS:
            win32gui.PostMessage(window["handle"], WM_KEYDOWN, VK_ESCAPE, 0)
            win32gui.PostMessage(window["handle"], WM_KEYUP, VK_ESCAPE, 0)


def wait_agent_menu(timeout: float, stop_event) -> int | None:
    """ClouDoc의 메뉴가 뜨면 창 번호를 돌려준다. 이름이 같은 백업 프로그램 등의 메뉴이면 닫고 None."""
    menu = wait_until(lambda: next((w for w in visible_windows() if w["class"] == MENU_CLASS), None), timeout, stop_event, FAST)
    if menu and from_agent(menu):
        return menu["handle"]
    if menu:
        close_menus()
        wait_until(lambda: not any(w["class"] == MENU_CLASS for w in visible_windows()), 2, stop_event, FAST)
    return None


def open_menu_by_message(name: str, stop_event) -> int | None:
    """마우스를 움직이지 않고 메뉴를 연다. 아이콘이 숨김 영역에 있어도 된다. (Windows 10의 작업 표시줄에서만 된다)"""
    import win32gui
    from pywinauto.uia_element_info import UIAElementInfo
    bars = []

    def collect(handle, _):
        if win32gui.GetClassName(handle) == "ToolbarWindow32":
            bars.append(handle)
        return True

    for window in filter(None, (win32gui.FindWindow(c, None) for c in TRAY_WINDOWS)):
        win32gui.EnumChildWindows(window, collect, None)
    for bar in bars:
        for icon in UIAElementInfo(bar).children(control_type="Button"):
            area = icon.rectangle
            if not icon.name.startswith(name) or area.width() <= 0:
                continue
            x, y = win32gui.ScreenToClient(bar, ((area.left + area.right) // 2, (area.top + area.bottom) // 2))
            for message, keys in ((WM_MOUSEMOVE, 0), (WM_RBUTTONDOWN, 2), (WM_RBUTTONUP, 0)):
                win32gui.PostMessage(bar, message, keys, y << 16 | x)
            menu = wait_agent_menu(2, stop_event)
            if menu:
                return menu
    return None


def open_menu_by_mouse(name: str, stop_event) -> int | None:
    """숨겨진 아이콘을 펼치고 마우스로 우클릭한다."""
    import win32gui

    def buttons(match):
        windows = filter(None, (win32gui.FindWindow(c, None) for c in TRAY_WINDOWS))
        return [b for w in windows if win32gui.IsWindowVisible(w) for b in uia.elements(w, "Button") if match(uia.name_of(b))]

    def icons():
        return buttons(lambda text: text.startswith(name))

    if not icons():
        for button in buttons(lambda text: text.startswith(OVERFLOW_BUTTONS))[:1]:
            uia.press(button)
        wait_until(icons, 5, stop_event)
    for index in range(len(icons())):
        found = icons()         # 다른 프로그램의 메뉴를 닫으면 숨김 영역도 닫힐 수 있어 다시 찾는다.
        if index < len(found):
            found[index].right_click_input()
            menu = wait_agent_menu(3, stop_event)
            if menu:
                return menu
    return None


# --- 정책 보기 ---
def policy_windows() -> list[int]:
    return find_dialogs(POLICY_TITLE, config.CLOUDOC_PROCESS)


def close_policy(stop_event) -> bool:
    """[닫기]를 눌러 정책 보기 창을 닫는다."""
    import win32gui
    for handle in policy_windows():
        button = find_control(handle, ID_CLOSE)
        if button:
            win32gui.PostMessage(button, BM_CLICK, 0, 0)
    return bool(wait_until(lambda: not policy_windows(), 5, stop_event, FAST))


def open_policy(stop_event) -> tuple[int, bool]:
    """정책 보기 창을 새로 연다. (창 번호, 백그라운드로 열었는지)를 돌려준다."""
    name = icon_name()
    if not close_policy(stop_event):    # 전에 연 창에는 이전 정책이 남아 있을 수 있다.
        raise StepFailed("정책 보기 실패", "이미 열려 있는 정책 보기 창이 닫히지 않음. 직접 닫고 다시 실행하세요")
    close_menus()
    # 에이전트가 바쁘면 첫 번째 메시지에 메뉴가 뜨지 않을 수 있어 한 번 더 해 본 뒤 마우스를 쓴다.
    for background, open_menu in ((True, open_menu_by_message), (True, open_menu_by_message), (False, open_menu_by_mouse)):
        menu = open_menu(name, stop_event)
        if not menu:
            continue
        items = uia.elements(menu, "MenuItem")
        names = [uia.name_of(i) for i in items]
        if any(n.startswith(LOGIN_MENU) for n in names):
            close_menus()
            raise StepFailed("로그인 안 됨", "ClouDoc에 로그인되어 있지 않아 정책을 확인할 수 없음. 로그인한 뒤 다시 실행하세요")
        item = uia.button(menu, POLICY_MENU, "MenuItem")
        if not item:
            close_menus()
            raise StepFailed("정책 보기 실패", f"에이전트 메뉴에 '{POLICY_MENU}'가 없음. 표시된 메뉴: {', '.join(filter(None, names))}")
        uia.press(item)
        opened = wait_until(policy_windows, 10, stop_event, FAST)
        if not opened:
            raise StepFailed("정책 보기 실패", f"'{POLICY_MENU}'를 눌렀지만 창이 열리지 않음")
        return opened[0], background
    raise StepFailed("정책 보기 실패", f"에이전트 아이콘 '{name}'의 메뉴를 열지 못함. 작업 표시줄의 알림 영역에 아이콘이 있는지 확인하세요")


def read_policies(handle: int, stop_event) -> dict[str, tuple[str, str]]:
    """정책 타입 → (적용된 정책, 정책 수정시간). 목록이 다 채워질 때까지 기다린다. 읽지 못하면 빈 목록."""
    last = []

    def filled():
        nonlocal last
        control = find_control(handle, ID_POLICY_LIST) if is_open(handle) else None
        rows = [row for row in list_rows(control) if len(row) >= 3] if control else []
        done, last = bool(rows) and rows == last, rows
        return done

    if not wait_until(filled, 10, stop_event, 0.2):
        return {}
    return {row[0].strip(): (row[1].strip(), row[2].strip()) for row in last}
