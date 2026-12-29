"""VM 화면이 잠겼는지(또는 원격 연결이 끊겨 입력 화면이 없는지) — 잠긴 뒤의 UI 테스트는 결과가 아니다(11/19).

★ 11/18 181508 VM 실행: 18:20 에 화면이 잠겼다(실패 사진이 잠금 화면). 그 뒤 디스크락 콘솔·폴더 상태 창·에이전트 설정 8개가
  '포커스가 입력 칸이 아님'·SetCursorPos 오류·트레이 아이콘 못 읽음으로 **자동화 오류 실패**로 쌓였고, 18:33 탐색기 목록에
  포커스를 주는 UIA SetFocus 가 돌아오지 않아 30분 뒤 멈춤 감시가 pytest 를 끝냈다(run.json 없음).

판정: 입력 데스크톱을 열어 SwitchDesktop 이 되는지 본다. 잠금·사용자 전환·원격 연결 끊김이면 입력 데스크톱이 Winlogon 쪽이라
열기 또는 전환이 실패한다. 덤으로 앞 창이 잠금 화면(LockApp.exe)인지도 본다. 모르면 None(판정에 쓰지 않음).
"""
from __future__ import annotations

import ctypes
import sys
from ctypes import wintypes

from ..core.errors import PreconditionNotMet

DESKTOP_SWITCHDESKTOP = 0x0100
UOI_NAME = 2


def _desktop_name(h) -> str:
    buf = ctypes.create_unicode_buffer(256)
    need = wintypes.DWORD()
    if ctypes.windll.user32.GetUserObjectInformationW(h, UOI_NAME, buf, ctypes.sizeof(buf), ctypes.byref(need)):
        return buf.value
    return ""


def _foreground_exe() -> str:
    """맨 앞 창의 실행 파일 이름(win32 — psutil 은 전용 환경에 없을 수 있어 안 씀, 11/19)."""
    try:
        from .agent_popups import _exe
        hwnd = ctypes.windll.user32.GetForegroundWindow()
        return _exe(hwnd) if hwnd else ""
    except Exception:   # noqa: BLE001 - 덤 확인
        return ""


def lock_state() -> dict:
    """{'locked': True/False/None, 'why': 글} — None 은 못 읽음(윈도가 아님 등)."""
    if sys.platform != "win32":
        return {"locked": None, "why": "윈도가 아님"}
    u = ctypes.windll.user32
    try:
        h = u.OpenInputDesktop(0, False, DESKTOP_SWITCHDESKTOP)
        if not h:
            return {"locked": True, "why": f"입력 데스크톱을 못 엶(오류 {ctypes.GetLastError()}) — 화면 잠김·원격 연결 끊김"}
        try:
            name = _desktop_name(h)
            if name and name.lower() != "default":
                return {"locked": True, "why": f"입력 데스크톱이 '{name}' — 화면 잠김"}
            if not u.SwitchDesktop(h):
                return {"locked": True, "why": "입력 데스크톱으로 전환 안 됨 — 화면 잠김"}
        finally:
            u.CloseDesktop(h)
    except Exception as exc:   # noqa: BLE001
        return {"locked": None, "why": f"못 읽음: {type(exc).__name__}: {exc}"[:150]}
    exe = _foreground_exe()
    if exe.lower() == "lockapp.exe":
        return {"locked": True, "why": "앞 창이 잠금 화면(LockApp.exe)"}
    return {"locked": False, "why": ""}


def is_locked() -> bool:
    return lock_state()["locked"] is True


class ScreenLocked(PreconditionNotMet):
    """화면이 잠겨 UI 조작을 할 수 없음 — 환경 문제(skip = N/T). 제품 결함이 아니다."""


def ensure_unlocked(what: str = "") -> None:
    """잠겼으면 ScreenLocked. 못 읽으면(None) 그냥 지나간다 — 판정에 쓰지 않음."""
    st = lock_state()
    if st["locked"] is True:
        raise ScreenLocked(f"VM 화면이 잠겨 {what or 'UI 조작'}을 못 함({st['why']}) — 잠금·화면 끄기를 '안 함'으로 두고, "
                           "원격 데스크톱 창은 닫거나 최소화하지 말고 다시 실행")


_GUARDED = False


def install_focus_guard() -> bool:
    """pywinauto 의 set_focus(UIA·win32 둘 다) 앞에 잠김 확인을 끼운다 — 실행 시작 때 한 번(conftest).
    ★ 11/19: 직접 부르는 set_focus 가 페이지·테스트 40곳 넘게 흩어져 있어 한 곳씩 막지 않고 여기서 한 번에.
    잠긴 화면에서 SetFocus 는 돌아오지 않으므로(11/18 181508) 부르기 전에 ScreenLocked 로 끝낸다."""
    global _GUARDED
    if _GUARDED or sys.platform != "win32":
        return _GUARDED
    try:
        from pywinauto.controls.hwndwrapper import HwndWrapper
        from pywinauto.controls.uiawrapper import UIAWrapper
    except Exception:   # noqa: BLE001 - pywinauto 없는 환경(골격 검사)
        return False
    for cls in (UIAWrapper, HwndWrapper):
        orig = cls.set_focus
        if getattr(orig, "_lock_guard", False):
            continue

        def guarded(self, *a, _orig=orig, **kw):
            ensure_unlocked("포커스 주기")
            return _orig(self, *a, **kw)

        guarded._lock_guard = True   # type: ignore[attr-defined]
        guarded.__doc__ = orig.__doc__
        cls.set_focus = guarded
    _GUARDED = True
    return True
