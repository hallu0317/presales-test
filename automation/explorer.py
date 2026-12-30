"""Windows 탐색기 제어: 파일 선택과 우클릭 메뉴."""
import os
import subprocess
import sys
import time
from pathlib import Path

from automation import uia
from automation.ui_inspect import MENU_CLASS, visible_windows
from automation.window_control import DIALOG_CLASS, wait_until

# 탐색기 선택 옵션: 선택(1) + 다른 선택 해제(4) + 화면에 보이게(8) + 포커스(16)
SELECT_ONLY = 1 | 4 | 8 | 16

# 공유 표시를 맡는 ClouDoc 아이콘 처리기(02npSharedIconOverlay)의 등록 번호
SHARED_ICON = "{154ED1EF-0063-46C3-91EE-5C722F084030}"

# 이 프로그램이 연 탐색기 창: 창 번호 → (프로세스 번호, 연 폴더). 사용자가 직접 연 창은 여기에 넣지 않는다.
opened: dict[int, tuple[int, Path]] = {}
# 열었지만 아직 화면에서 찾지 못한 창: (열기 전에 있던 창 번호들, 폴더). 창이 늦게 뜨거나 그 사이에 중단해도 나중에 찾아 닫는다.
pending: tuple[set, Path] | None = None
CLOSE_WAIT = 3          # 테스트가 끝났을 때 늦게 뜨는 창과 닫히는 중인 대화상자를 기다리는 최대 시간(초)


def same_path(a, b) -> bool:
    return os.path.normcase(os.path.normpath(str(a))) == os.path.normcase(os.path.normpath(str(b)))


def select_file(path: Path, timeout: float, stop_event, window_handle: int | None = None) -> int | None:
    """탐색기로 폴더를 열어 파일 하나만 선택하고 창 번호를 돌려준다.

    window_handle: 이미 그 폴더를 열어 둔 탐색기 창. 있으면 새 창을 열지 않고 그 창에서 선택한다.
    정하지 않아도 이 프로그램이 그 폴더를 열어 둔 창이 있으면 다시 쓴다.
    """
    global pending

    def folder_windows() -> dict:
        return {handle: window for handle, folder, window in shell_windows() if folder and same_path(folder, path.parent)}

    windows = shell_windows()
    adopt_pending(windows)
    before = {handle for handle, _, _ in windows}
    already_open = set(folder_windows())
    started = time.monotonic()
    if window_handle not in already_open:
        window_handle = next((h for h in already_open if h in opened and not has_dialog(opened[h][0])), None)
    new_window = refreshed = False
    if not window_handle:
        pending = before, path.parent
        subprocess.Popen(f'explorer.exe "{path.parent}"')

    def selected_window():
        global pending
        nonlocal new_window, refreshed
        windows = folder_windows()
        if not window_handle and not new_window:    # 방금 연 창을 기억해 두었다가 테스트가 끝나면 닫는다.
            for handle in windows.keys() - before:
                opened[handle] = process_of(handle), path.parent
                new_window, pending = True, None
                break
        if window_handle in windows and not refreshed and time.monotonic() - started > 5:
            refreshed = True        # 다시 쓰는 창의 목록에 새 파일이 아직 없으면 한 번 새로 고친다.
            windows[window_handle].Refresh()
        for handle, window in windows.items():
            if window_handle and handle != window_handle:
                continue
            # 새 창을 우선 사용한다. 3초가 지나도 없으면 원래 열려 있던 창을 쓴다.
            if not window_handle and handle in already_open and time.monotonic() - started < 3:
                continue
            try:
                selected = [item.Path for item in window.Document.SelectedItems()]
                if len(selected) == 1 and same_path(selected[0], path):
                    return handle
                window.Document.SelectItem(window.Document.Folder.ParseName(path.name), SELECT_ONLY)
            except Exception:  # 목록을 불러오는 중이면 다음 차례에 다시 시도한다.
                continue
        return None

    return wait_until(selected_window, timeout, stop_event)


def open_folder(path: Path, timeout: float, stop_event) -> int | None:
    """폴더를 새 탐색기 창으로 열고 창 번호를 돌려준다. 사용자가 열어 둔 창은 쓰지 않는다."""
    global pending
    windows = shell_windows()
    adopt_pending(windows)
    before = {handle for handle, _, _ in windows}
    pending = before, path
    subprocess.Popen(f'explorer.exe "{path}"')

    def new_window():
        global pending
        for handle, folder, _ in shell_windows():
            if handle not in before and folder and same_path(folder, path):
                opened[handle], pending = (process_of(handle), path), None
                return handle
        return None

    return wait_until(new_window, timeout, stop_event)


def select_items(handle: int, names: list[str]) -> bool:
    """열어 둔 탐색기 창에서 names만 모두 고른다. 목록을 불러오는 중이면 False."""
    for number, _, window in shell_windows():
        if number == handle:
            try:
                document = window.Document
                for n, name in enumerate(names):        # 첫 항목에서만 이전 선택을 해제한다.
                    document.SelectItem(document.Folder.ParseName(name), SELECT_ONLY if n == 0 else 1)
                return sorted(Path(item.Path).name for item in document.SelectedItems()) == sorted(names)
            except Exception:
                return False
    return False


def shell_windows() -> list[tuple]:
    """열려 있는 탐색기 창들: (창 번호, 폴더 경로, 창). 경로를 읽을 수 없으면 빈 글자."""
    import win32com.client
    found = []
    for window in win32com.client.Dispatch("Shell.Application").Windows():
        try:
            handle = int(window.HWND)
        except Exception:       # 읽는 사이에 닫힌 창
            continue
        try:
            folder = window.Document.Folder.Self.Path
        except Exception:       # 아직 열리는 중이거나 일반 폴더가 아닌 창
            folder = ""
        found.append((handle, folder, window))
    return found


def process_of(handle: int) -> int:
    import win32process
    return win32process.GetWindowThreadProcessId(handle)[1]


def has_dialog(process: int) -> bool:
    """이 탐색기가 띄운 대화상자(공유 설정, 버전 관리 등)가 열려 있는지 확인한다."""
    return any(w["pid"] == process and w["class"] == DIALOG_CLASS for w in visible_windows())


def adopt_pending(windows: list[tuple]) -> None:
    """늦게 뜬 창을 이 프로그램이 연 창으로 기억한다. 후보가 둘 이상이면 사용자가 연 창일 수 있어 기억하지 않는다."""
    global pending
    if pending is None:
        return
    before, folder = pending
    late = {handle for handle, path, _ in windows if handle not in before and handle not in opened and path and same_path(path, folder)}
    if len(late) == 1:
        opened.update({handle: (process_of(handle), folder) for handle in late})
    if late:
        pending = None


def close_opened(keep=()) -> int:
    """이 프로그램이 연 탐색기 창을 닫고, 닫은 개수를 돌려준다. keep: 남겨 둘 창 번호.

    사용자가 다른 폴더로 옮겼거나 탭을 추가한 창은 사용자가 쓰는 것으로 보고 닫지 않는다.
    대화상자가 열려 있는 창은 다음 정리 때 다시 확인한다.
    """
    import win32con
    import win32gui
    closed = 0
    windows = shell_windows() if pending or set(opened) - set(keep) else []
    adopt_pending(windows)
    for handle, (process, folder) in list(opened.items()):
        if handle in keep:
            continue
        folders = [path for number, path, _ in windows if number == handle]     # 탭이 여러 개면 여러 줄이 나온다.
        if len(folders) != 1 or process_of(handle) != process or (folders[0] and not same_path(folders[0], folder)):
            del opened[handle]
        elif folders[0] and not has_dialog(process):
            win32gui.PostMessage(handle, win32con.WM_CLOSE, 0, 0)
            del opened[handle]
            closed += 1
    return closed


def close_all(timeout: float = CLOSE_WAIT) -> tuple[int, int]:
    """이 프로그램이 연 탐색기 창을 모두 닫고 (닫은 개수, 대화상자가 열려 있어 닫지 못한 개수)를 돌려준다."""
    global pending
    deadline = time.monotonic() + timeout
    closed = close_opened()
    while (opened or pending) and time.monotonic() < deadline:
        time.sleep(0.3)
        closed += close_opened()
    pending = None
    return closed, len(opened)


def bring_to_front(window_handle: int) -> None:
    from pywinauto import Desktop
    Desktop(backend="uia").window(handle=window_handle).wrapper_object().set_focus()


def refresh(window_handle: int) -> bool:
    """탐색기 창에서 F5(새로 고침)를 누른다. 창이 맨 앞에 없으면 누르지 않고 False."""
    import win32gui
    from pywinauto.keyboard import send_keys
    if win32gui.GetForegroundWindow() != window_handle:
        return False
    send_keys("{F5}")
    return True


def marked_as_shared(path: Path) -> bool | None:
    """ClouDoc 클라이언트가 이 폴더에 공유 표시를 붙이라고 답하는지 확인한다. 물어볼 수 없으면 None.

    탐색기도 같은 프로그램(npIcon.dll)에 물어 아이콘을 그린다. 여기서 False이면 새로 고침해도 아이콘이 바뀌지 않는다.
    """
    import ctypes
    from ctypes import wintypes
    import comtypes

    class IconOverlay(comtypes.IUnknown):     # Windows의 IShellIconOverlayIdentifier
        _iid_ = comtypes.GUID("{0C6C4200-C589-11D0-999A-00C04FD655E1}")
        _methods_ = [comtypes.COMMETHOD([], ctypes.c_long, "IsMemberOf",
                                        (["in"], wintypes.LPCWSTR, "path"), (["in"], wintypes.DWORD, "attributes"))]

    try:
        overlay = comtypes.CoCreateInstance(comtypes.GUID(SHARED_ICON), IconOverlay, comtypes.CLSCTX_INPROC_SERVER)
        return {0: True, 1: False}.get(overlay.IsMemberOf(str(path), 0x10))     # 0x10 = 폴더
    except Exception:       # ClouDoc의 버전이 달라 등록 번호가 바뀐 경우 등
        return None


def right_click_selected(window_handle: int, path: Path, timeout: float, stop_event) -> bool:
    """선택된 파일의 우클릭 메뉴를 연다.

    파일 항목을 UI 요소로 찾으면 우클릭하고 True를 돌려준다.
    찾지 못하면 좌표를 추측하지 않고, 선택된 파일의 메뉴를 여는
    키보드 단축키(Shift+F10)를 사용하고 False를 돌려준다.
    """
    import win32gui
    from pywinauto import Desktop
    from pywinauto.keyboard import send_keys
    window = Desktop(backend="uia").window(handle=window_handle).wrapper_object()
    window.set_focus()
    names = {path.name, path.stem}  # 탐색기에서 확장자를 숨긴 경우도 허용

    def find_item():
        items = [item for item in window.descendants(control_type="ListItem")
                 if item.element_info.name.strip() in names and item.is_selected()]
        return items[0] if len(items) == 1 else None

    item = wait_until(find_item, timeout, stop_event)
    if item is None:
        if win32gui.GetForegroundWindow() != window_handle:
            raise RuntimeError("탐색기 창이 맨 앞에 있지 않아 메뉴를 열지 않음")
        send_keys("+{F10}")
        return False

    # Windows 11은 Shift를 함께 눌러야 ClouDoc 메뉴가 있는 기존 메뉴가 열린다.
    pressed = "shift" if sys.getwindowsversion().build >= 22000 else ""
    from automation import guide_shot       # guide_shot은 화면을 읽는 다른 모듈들을 함께 불러온다.
    x = guide_shot.menu_x_of(window_handle, item, path)
    if x is not None:       # 메뉴가 이름과 경로를 가리지 않게, 선택된 줄에서 그 오른쪽을 누른다.
        row = item.rectangle()
        item.click_input(button="right", coords=(x - row.left, (row.bottom - row.top) // 2), pressed=pressed)
        if item.is_selected():
            return True
        close_menu()        # 빈 곳을 누른 것으로 처리되면 폴더의 메뉴가 열린다. 다시 선택하고 이름을 누른다.
        uia.select(item)
    cells = [c for c in item.children()
             if c.element_info.automation_id == "System.ItemNameDisplay"]
    target = cells[0] if cells else item
    area = target.rectangle()
    # 요소 안쪽의 파일 이름 부분을 누른다.
    point = (min(15, area.width() // 2), area.height() // 2)
    target.click_input(button="right", coords=point, pressed=pressed)
    return True


def menu_items() -> list:
    """현재 열려 있는 우클릭 메뉴의 항목들."""
    from pywinauto import Desktop
    items = []
    for window in visible_windows():
        if window["class"] == MENU_CLASS:
            try:
                menu = Desktop(backend="uia").window(handle=window["handle"]).wrapper_object()
                items += menu.descendants(control_type="MenuItem")
            except Exception:  # 읽는 사이에 닫힌 메뉴는 건너뛰고, 호출한 쪽에서 다시 시도한다.
                continue
    return items


def menu_names() -> list[str]:
    return [name for name in map(uia.name_of, menu_items()) if name]


def named(items_or_names, label: str) -> list:
    """이름 전체가 label과 일치하는 메뉴 항목(또는 이름)들. 단축키 표시와 띄어쓰기 차이는 무시한다."""
    pattern = uia.label_pattern(label)
    return [i for i in items_or_names
            if pattern.fullmatch(uia.normalize(i if isinstance(i, str) else uia.name_of(i)))]


def find_menu_item(label: str):
    """이름 전체가 일치하는 메뉴 하나를 찾는다. 하나가 아니면 None.

    '반출 신청'은 '반출 신청(X)...'과 일치하지만 '외부DRM 반출 신청(D)...'과는 일치하지 않는다.
    '문서링크 복사'도 '보안 문서링크 복사(O)...'와 일치하지 않는다.
    """
    return uia.only([i for i in named(menu_items(), label) if i.is_enabled()])


def has_submenu(item) -> bool:
    """누르면 하위 메뉴가 펼쳐지는 항목인지 확인한다. 이름만 같은 다른 기능을 실행하지 않기 위해서다."""
    try:
        return item.iface_expand_collapse is not None
    except Exception:       # 하위 메뉴가 없는 항목은 펼치기 기능이 없다는 오류가 난다.
        return False


def close_menu() -> None:
    """열려 있는 우클릭 메뉴를 Esc로 닫는다. 하위 메뉴가 있으면 한 단계씩 닫힌다."""
    from pywinauto.keyboard import send_keys
    for _ in range(4):
        if not any(w["class"] == MENU_CLASS for w in visible_windows()):
            return
        send_keys("{ESC}")
        time.sleep(0.3)
