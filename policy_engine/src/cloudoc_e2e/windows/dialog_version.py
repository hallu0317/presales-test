"""반출 신청 창의 **버전 감지**(v1 구버전 / v2 신버전).

같은 '반출 신청' 계열인데 UI 가 두 버전이다(docs/dialog_versions.md):
- v1(구): Win32 다이얼로그(class `#32770`), 승인권자 **ComboBox** 로 선택. → ExportRequestDialog.
- v2(신): WPF 마법사, **파일 추가/다음** 버튼. → ExportRequestDialogV2(예정).

기능(외부DRM/등급변경 등)마다 다시 짜지 않고, **어느 버전 창이 떴는지 감지해서 흐름을 분기**한다.
감지 신호(가장 견고): '파일 추가'·'폴더 추가'·'다음' 버튼이 있으면 v2, 승인권자 ComboBox 가
있으면 v1. 추측 아니라 실측 신호(2026-09-17).
"""
from __future__ import annotations

from typing import Any
from ..core.logging_setup import get_logger

V1 = "v1"  # 구버전(#32770 + 승인권자 콤보)
V2 = "v2"  # 신버전(WPF 마법사 + 파일추가/다음)

#: 창 제목에 이게 있어야 반출 신청 창 후보로 본다(그 외 창은 빨리 걸러 성능 확보).
_TITLE_HINTS = ("반출", "DRM")
#: v2 마법사에만 있는 버튼(부분일치)
_V2_BUTTON_HINTS = ("파일 추가", "폴더 추가", "다음")


_log = get_logger("dialog_version")


def classify_window(win: Any) -> str | None:
    """열린 창 하나를 보고 v1/v2/None 판정. 안전(예외 시 None)."""
    # v2: 마법사 버튼이 있으면 v2 (가장 강한 신호)
    try:
        for b in win.descendants(control_type="Button"):
            name = b.window_text() or ""
            if any(h in name for h in _V2_BUTTON_HINTS):
                return V2
    except Exception as exc:
        _log.debug("창 버튼으로 버전 가르기 실패: %s", exc)
    # v1: #32770 다이얼로그 + 승인권자/콤보 존재
    try:
        cls = win.element_info.class_name or ""
    except Exception:
        cls = ""
    try:
        combos = win.descendants(control_type="ComboBox")
    except Exception:
        combos = []
    if cls == "#32770" and combos:
        return V1
    # 폴백: 승인권자 텍스트 콤보가 있으면 v1
    for c in combos:
        try:
            if "승인권자" in (c.window_text() or ""):
                return V1
        except Exception:
            continue
    return None


def detect_open_dialog(desktop: Any = None, *, title_hints=_TITLE_HINTS) -> tuple[str | None, Any]:
    """데스크톱 최상위에서 반출 신청 창을 찾아 (버전, 창) 을 반환. 없으면 (None, None).

    제목에 반출/DRM 이 든 창(또는 #32770)만 검사한다. 구버전 제목도 '반출 신청' 이라 잡힌다.
    """
    if desktop is None:
        from pywinauto import Desktop

        desktop = Desktop(backend="uia")
    for win in desktop.windows():
        try:
            title = win.window_text() or ""
            cls = win.element_info.class_name or ""
        except Exception:
            continue
        if not (any(h in title for h in title_hints) or cls == "#32770"):
            continue
        from .uia_driver import BROWSER_CLASSES
        if cls in BROWSER_CLASSES:   # 11/03 — 실행 화면 탭 제목에 테스트 이름('… 반출 …')이 들어간다. 브라우저는 반출 창이 아니다
            continue
        ver = classify_window(win)
        if ver:
            return ver, win
    return None, None
