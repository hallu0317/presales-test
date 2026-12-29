"""고정 sleep 대신 쓰는 화면 상태 대기(10/14).

전엔 '눌렀으면 1초 쉬기' 식 고정 대기가 페이지 곳곳에 있었다 — 느린 날엔 모자라 다음 단계가 덜 그려진 화면을
읽고, 빠른 날엔 시간만 버린다. 여기 함수들은 **눌러서 생기는 변화**(창이 바뀜·목록이 펼쳐짐·창이 닫힘)를
직접 보고 기다린다. 시간이 넘으면 예외 대신 False/[] 를 돌려주고 경고를 남긴다 — 판정은 다음 단계가 한다.
"""
from __future__ import annotations

import time
from typing import Any, Callable

from ..core.logging_setup import get_logger
from ..core.waits import DEFAULT_POLL

log = get_logger("uia.settle")

_MISSING = object()


def wait_stable(read: Callable[[], Any], timeout: float, *, changed_from: Any = _MISSING,
                poll: float = DEFAULT_POLL, description: str = "화면") -> bool:
    """read() 값이 (changed_from 과 달라진 뒤) 두 번 연속 같으면 True — 바뀌고 다 그려질 때까지.
    시간이 넘으면 False(경고). read() 의 예외는 '아직' 으로 본다."""
    end = time.monotonic() + timeout
    last: Any = _MISSING
    while True:
        try:
            cur = read()
        except Exception as exc:   # 못 읽음은 '아직' — 멈춤으로 치지 않는다
            log.debug("%s 읽기 실패(다시): %s", description, exc)
            cur = _MISSING
        if cur is not _MISSING and cur == last and (changed_from is _MISSING or cur != changed_from):
            return True
        last = cur
        if time.monotonic() >= end:
            log.warning("%s 대기 시간 초과(%.1fs) — 바뀌지 않았거나 계속 바뀌는 중", description, timeout)
            return False
        time.sleep(poll)


def ui_signature(win: Any) -> tuple:
    """창 안 요소들의 (종류, AutomationId, 이름, 켜짐) — 단계가 넘어갔는지·다 그려졌는지 비교용."""
    out = []
    for e in win.descendants():
        info = e.element_info
        try:
            enabled = e.is_enabled()
        except Exception:
            enabled = None
        out.append((info.control_type, info.automation_id or "", (info.name or "")[:40], enabled))
    return tuple(out)


def wait_page_changed(win: Any, before: tuple, timeout: float = 10.0, description: str = "다음 단계") -> bool:
    """[다음]·[이전] 뒤 — 창 내용이 before 와 달라지고 멈출 때까지(창이 닫혀도 '바뀜')."""
    return wait_stable(lambda: ("<닫힘>",) if window_gone(win) else ui_signature(win), timeout,
                       changed_from=before, description=description)


def expanded_items(combo: Any, timeout: float = 3.0) -> list[Any]:
    """콤보를 펼친 뒤 항목(ListItem)이 나타나 개수가 멈출 때까지. 끝내 없으면 [](경고)."""
    end = time.monotonic() + timeout
    last = -1
    while True:
        try:
            items = list(combo.descendants(control_type="ListItem"))
        except Exception:
            items = []
        if items and len(items) == last:
            return items
        last = len(items) if items else -1
        if time.monotonic() >= end:
            log.warning("콤보 항목 대기 시간 초과(%.1fs) — %d개", timeout, len(items))
            return items
        time.sleep(DEFAULT_POLL / 2)


def wait_selected(item: Any, timeout: float = 2.0) -> bool | None:
    """항목을 고른 뒤 그 항목이 '선택됨' 이 될 때까지. 선택 상태를 못 읽는 컨트롤이면 None(기다리지 않음)."""
    end = time.monotonic() + timeout
    while True:
        try:
            if item.is_selected():
                return True
        except Exception as exc:
            log.debug("선택 상태 못 읽음(대기 안 함): %s", exc)
            return None
        if time.monotonic() >= end:
            log.warning("항목 선택 확인 시간 초과(%.1fs)", timeout)
            return False
        time.sleep(DEFAULT_POLL / 3)


def toggle_to(box: Any, on: bool, timeout: float = 2.0, state: Callable[[Any], Any] | None = None) -> bool:
    """체크 칸을 on 으로 — 다르면 toggle 하고 **상태가 실제로 바뀔 때까지**(최대 timeout) 본다. 맞으면 True.
    ★ 11/04 101817: toggle 바로 뒤에 읽어 '계승 끔 False' 로 남았는데 다음 읽기는 꺼져 있었다(상태가 조금 늦게 바뀜) —
      그동안의 'False' 는 잘못 읽은 것. state = 상태 읽기(기본 get_toggle_state)."""
    from ..core.errors import TimeoutExpiredError
    from ..core.waits import wait_until
    read = state or (lambda b: b.get_toggle_state())
    if bool(read(box)) != on:
        box.toggle()
    try:
        wait_until(lambda: bool(read(box)) == on or None, timeout=timeout, poll=0.1, description="체크 칸 상태 바뀜")
        return True
    except TimeoutExpiredError:
        log.warning("체크 칸이 %s 으로 안 바뀜(%.1fs)", "켜짐" if on else "꺼짐", timeout)
        return False


def _hwnd(win: Any) -> int:
    try:
        return int(getattr(win, "handle", 0) or 0)
    except Exception:
        return 0


def window_gone(win: Any) -> bool:
    import ctypes

    h = _hwnd(win)
    return not (h and ctypes.windll.user32.IsWindow(h) and ctypes.windll.user32.IsWindowVisible(h))


def wait_window_gone(win: Any, timeout: float = 5.0, description: str = "창 닫힘") -> bool:
    end = time.monotonic() + timeout
    while not window_gone(win):
        if time.monotonic() >= end:
            log.warning("%s 확인 시간 초과(%.1fs)", description, timeout)
            return False
        time.sleep(DEFAULT_POLL / 3)
    return True


def wait_foreground(win: Any, timeout: float = 2.0) -> bool:
    """창이 맨 앞(키 입력을 받는 창)이 될 때까지 — 키보드로 메뉴를 열기 전에."""
    import ctypes

    h = _hwnd(win)
    end = time.monotonic() + timeout
    while True:
        fg = ctypes.windll.user32.GetForegroundWindow()
        if h and (fg == h or ctypes.windll.user32.GetAncestor(fg, 3) == h):   # 3 = GA_ROOTOWNER
            return True
        if time.monotonic() >= end:
            log.warning("창이 맨 앞으로 안 옴(%.1fs) — 키 입력이 다른 창으로 갈 수 있음", timeout)
            return False
        time.sleep(DEFAULT_POLL / 3)


def popup_menus(desk: Any) -> list[Any]:
    """보이는 Win32 팝업 메뉴(#32768). 닫힌 메뉴는 숨겨질 뿐이라 '보이는 것' 만 센다."""
    try:
        return list(desk.windows(class_name="#32768", visible_only=True))
    except Exception:
        return []


def wait_menu_open(desk: Any, timeout: float = 3.0) -> bool:
    end = time.monotonic() + timeout
    while not popup_menus(desk):
        if time.monotonic() >= end:
            log.warning("팝업 메뉴가 안 뜸(%.1fs)", timeout)
            return False
        time.sleep(DEFAULT_POLL / 3)
    return True


def wait_menus_closed(desk: Any, timeout: float = 3.0) -> bool:
    end = time.monotonic() + timeout
    while popup_menus(desk):
        if time.monotonic() >= end:
            log.warning("팝업 메뉴가 안 닫힘(%.1fs)", timeout)
            return False
        time.sleep(DEFAULT_POLL / 3)
    return True


# ※ '서브메뉴가 펼쳐졌나' 를 **팝업 창 수로 세지 않는다**(10/19 실측). Win11 은 같은 #32768 안에서
#   펼치거나 탐색기 창 밑에 붙여서, 눈에 펼쳐졌는데도 수가 안 늘어난다 → 찾는 **항목 이름이 보이나**로 본다
#   (link_share_dialog._wait_submenu_leaves · revoke_request_dialog._wait_leaf).
