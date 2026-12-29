"""탐색기의 '현재 이 폴더에 액세스할 수 있는 권한이 없습니다 — [계속]/[취소]' 창(11/03 사용자 캡처).

들어갈 권한이 없는 폴더를 탐색기가 열려고 하면 Windows(explorer.exe)가 이 창을 띄운다. 떠 있으면 탐색기 목록이 비어 보여,
테스트가 '항목 못 찾음'만 10초씩 되풀이했다(11/03 120931 — 12:42~13:02, 그사이 권한 칸 12개를 Fail 로 셈).
  · 찾기: 보이는 최상위 #32770 창 중 **explorer.exe** 것만 → 그 창 글자에 문구가 있나(UIA). ClouDoc 대화상자(#32770)는 안 읽는다.
  · 닫기: **[취소]**(invoke) — [계속]은 Windows 가 그 폴더 권한을 '영구적으로' 바꾸려는 것이라 절대 누르지 않는다.
    안 닫히면 제목줄 닫기(WM_CLOSE). 닫혔는지 확인한다.
  · check(): 떠 있으면 닫고 FolderAccessDenied(= PreconditionNotMet → 그 테스트 skip, 뒤 칸은 N/T)를 던진다.
"""
from __future__ import annotations

import ctypes
import os
from ctypes import wintypes

from ..core.errors import PreconditionNotMet
from ..core.logging_setup import get_logger

log = get_logger("access_denied")

#: 창 글자(한글·영문 Windows)
PHRASES = ("액세스할 수 있는 권한이 없습니다", "permission to access this folder")
CANCEL = ("취소", "Cancel")


class FolderAccessDenied(PreconditionNotMet):
    """탐색기가 그 폴더에 들어갈 권한이 없다고 함 — 환경(누가 권한을 바꿨나) 문제라 skip."""


def _exe_of(hwnd: int) -> str:
    u32, k32 = ctypes.windll.user32, ctypes.windll.kernel32
    pid = wintypes.DWORD()
    u32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    h = k32.OpenProcess(0x1000, False, pid.value)   # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(512)
        size = wintypes.DWORD(512)
        if k32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
            return os.path.basename(buf.value).lower()
        return ""
    finally:
        k32.CloseHandle(h)


def _explorer_dialogs() -> list[int]:
    u32 = ctypes.windll.user32
    found: list[int] = []
    proto = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def cb(h, _l):
        if u32.IsWindowVisible(h):
            c = ctypes.create_unicode_buffer(64)
            u32.GetClassNameW(h, c, 64)
            if c.value == "#32770" and _exe_of(h) == "explorer.exe":
                found.append(int(h))
        return True
    u32.EnumWindows(proto(cb), 0)
    return found


def find() -> dict | None:
    """떠 있으면 {hwnd, title, texts}, 없으면 None."""
    hwnds = _explorer_dialogs()
    if not hwnds:
        return None
    from pywinauto import Desktop
    desk = Desktop(backend="uia")
    for h in hwnds:
        try:
            w = desk.window(handle=h)
            texts = [(t.window_text() or "").strip() for t in w.descendants(control_type="Text")]
            texts = [t for t in texts if t]
            if any(p in " ".join(texts) for p in PHRASES):
                return {"hwnd": h, "title": w.window_text(), "texts": texts[:6]}
        except Exception:
            continue
    return None


def dismiss(info: dict) -> bool:
    """[취소] → (안 닫히면) 제목줄 닫기. 닫혔으면 True. [계속]은 누르지 않는다."""
    from pywinauto import Desktop
    h = info["hwnd"]
    u32 = ctypes.windll.user32
    try:
        w = Desktop(backend="uia").window(handle=h)
        btn = next((b for b in w.descendants(control_type="Button")
                    if (b.window_text() or "").strip().startswith(CANCEL)), None)
        if btn is not None:
            btn.invoke()
    except Exception as exc:
        log.warning("권한 없음 창 [취소] 실패: %s", exc)
    from ..core.errors import TimeoutExpiredError
    from ..core.waits import wait_until
    gone = lambda: not u32.IsWindow(h) or not u32.IsWindowVisible(h)   # noqa: E731
    try:
        wait_until(lambda: gone() or None, timeout=3.0, poll=0.2, description="권한 없음 창 닫힘")
        return True
    except TimeoutExpiredError:
        u32.PostMessageW(h, 0x0010, 0, 0)   # WM_CLOSE(제목줄 닫기)
        try:
            wait_until(lambda: gone() or None, timeout=3.0, poll=0.2, description="권한 없음 창 닫힘(제목줄)")
            return True
        except TimeoutExpiredError:
            return False


def check(where: str = "") -> None:
    """그 창이 떠 있으면 [취소]로 닫고 FolderAccessDenied. 없으면 아무것도 안 한다(빠름 — explorer.exe #32770 만 본다)."""
    info = find()
    if info is None:
        return
    closed = dismiss(info)
    msg = (f"탐색기가 '{info.get('title')}' 폴더에 들어갈 권한이 없다고 함({' / '.join(info.get('texts') or [])[:120]})"
           f" — [취소]로 닫음 {closed}. 누가 그 폴더 권한을 바꿨는지 확인(환경){f' · {where}' if where else ''}")
    log.warning(msg)
    raise FolderAccessDenied(msg)
