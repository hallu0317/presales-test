"""'파일 속성' 창 — 파일 우클릭 → '파일 관리(I)' → '파일 속성(P)...'. 읽고 [취소]로만 닫는다.

실측(2026-10-14, results/file_props_dialog.txt): #32770 '파일 속성'. 칸 ID 는 로케이터 YAML(file_properties)에만 둔다.
  파일명 · 파일 위치 · 파일 크기('14.0KB (14,371 bytes)') · 수정자('이름(아이디)') · 마지막 수정 날짜
  ('2025년 12월 16일 화요일, 오후 3:58:46') · 생성자 · 권한 체크박스 4개(읽기·쓰기·삭제·덮어쓰기, 전부 비활성) ·
  보안등급('7등급') · 문서 보존 기한('2026년 6월 22일 월요일') · 파일 사용 상태(사용자·IP).
진입은 변경 신청 창과 같은 서브메뉴 — Win11 은 서브메뉴가 탐색기 밑에 붙어서 이름으로 찾은 항목을 UIA expand/invoke 한다
(ChangeRequestDialog 의 메뉴 찾기를 그대로 쓴다). 기다림은 전부 '나타나는 순간까지'.
"""
from __future__ import annotations

import re
from datetime import datetime
from typing import Any

from ...core.errors import TimeoutExpiredError
from ...core.logging_setup import get_logger
from ...core.waits import wait_until
from ..settle import wait_window_gone
from .change_request_dialog import ChangeRequestDialog

log = get_logger("page.file_properties")

PARENT_MENU = "파일 관리"
LEAF = "파일 속성"
LEAF_MENU_NAME = "파일 속성(P)..."
TITLE = "파일 속성"

#: 읽는 칸(로케이터 키 끝 이름)
TEXT_FIELDS = ("file_name", "location", "size", "modifier", "modified", "creator", "grade", "expiry",
               "in_use_user", "in_use_ip")
PERMS = ("read", "write", "delete", "overwrite")


def _norm(s: str | None) -> str:
    return (s or "").replace(" ", "").strip()


def parse_korean_datetime(text: str) -> datetime | None:
    """'2025년 12월 16일 화요일, 오후 3:58:46' → datetime. 시간이 없으면 날짜만('2026년 6월 22일 월요일')."""
    s = (text or "").replace("‎", "").replace("‏", "")
    m = re.search(r"(\d{4})년\s*(\d{1,2})월\s*(\d{1,2})일", s)
    if not m:
        return None
    y, mo, d = map(int, m.groups())
    t = re.search(r"(오전|오후)\s*(\d{1,2}):(\d{2})(?::(\d{2}))?", s)
    hh = mm = ss = 0
    if t:
        hh, mm, ss = int(t.group(2)), int(t.group(3)), int(t.group(4) or 0)
        if t.group(1) == "오후" and hh < 12:
            hh += 12
        if t.group(1) == "오전" and hh == 12:
            hh = 0
    try:
        return datetime(y, mo, d, hh, mm, ss)
    except ValueError:
        return None


class FilePropertiesDialog:
    def __init__(self, win: Any, locators):
        self.win = win
        self._loc = locators

    @classmethod
    def open(cls, cloudoc, target_file: str, *, timeout: float = 10.0) -> "FilePropertiesDialog | None":
        """파일 선택 → 우클릭 → '파일 관리' 펼침(UIA expand) → '파일 속성' invoke → 창이 뜨는 순간까지. 못 열면 None."""
        from pywinauto import Desktop

        desk = Desktop(backend="uia")
        explorer = cloudoc.window.raw
        before = ChangeRequestDialog._window_handles(desk, explorer)
        cloudoc.explorer.select_file(target_file)
        ChangeRequestDialog._park_cursor()
        menu = cloudoc.explorer.open_context_menu()
        parent = next((e for e in menu.root.raw.descendants(control_type="MenuItem")
                       if _norm(e.window_text()).startswith(_norm(PARENT_MENU))), None)
        if parent is None:
            log.warning("우클릭 메뉴에 '%s' 없음: %s", PARENT_MENU, menu.item_names())
            menu.close()
            return None
        leaf = None
        for how in ("expand", "invoke"):   # expand 가 예외 없이 끝나면 invoke 는 안 한다(펼친 메뉴를 다시 접음)
            try:
                getattr(parent, how)()
            except Exception as exc:
                log.info("'%s' %s 실패: %s", PARENT_MENU, how, exc)
                continue
            try:
                leaf = wait_until(lambda: (ChangeRequestDialog._find_leaf(desk, explorer, LEAF)
                                           or ChangeRequestDialog._find_leaf_anywhere(LEAF_MENU_NAME)),
                                  timeout=5.0, poll=0.2, description=f"'{LEAF}' 메뉴 항목")
            except TimeoutExpiredError:
                leaf = None
            break
        if leaf is None:
            log.warning("'%s' 서브메뉴에서 '%s' 를 못 찾음. 보이는 메뉴: %s", PARENT_MENU, LEAF,
                        ChangeRequestDialog._menu_report(desk, explorer))
            try:
                menu.root.send_keys("{ESC}{ESC}", focus=False)
            except Exception as exc:
                log.warning("메뉴 닫기(ESC) 실패(메뉴가 남을 수 있음): %s", exc)
            return None
        leaf.invoke()

        def new_window():
            for h, w in ChangeRequestDialog._windows(desk, explorer).items():
                if h in before:
                    continue
                try:
                    if _norm(w.window_text()) == _norm(TITLE):
                        return w
                except Exception:
                    continue
            return None

        try:
            win = wait_until(new_window, timeout=timeout, poll=0.2, description="파일 속성 창")
        except TimeoutExpiredError:
            log.warning("'%s' 창이 %.0f초 안에 안 뜸.", TITLE, timeout)
            return None
        log.info("파일 속성 창 열림")
        return cls(win, cloudoc.driver.locators)

    def _aid(self, key: str) -> str:
        return str(self._loc.get(f"file_properties.{key}").candidates[0].automation_id or "")

    def _by_aid(self, key: str, control_type: str) -> Any:
        aid = self._aid(key)
        for e in self.win.descendants(control_type=control_type):
            try:
                if str(e.element_info.automation_id or "") == aid:
                    return e
            except Exception:
                continue
        return None

    def _edit_value(self, key: str) -> str | None:
        e = self._by_aid(key, "Edit")
        if e is None:
            return None
        for read in (lambda: e.get_value(), lambda: e.legacy_properties().get("Value"), lambda: e.window_text()):
            try:
                v = read()
                if v is not None:
                    return str(v)
            except Exception:
                continue
        return ""

    def values(self) -> dict[str, str | None]:
        """글자 칸 전부 {키: 값}(칸이 없으면 None)."""
        return {k: self._edit_value(k) for k in TEXT_FIELDS}

    def permissions(self) -> dict[str, bool | None]:
        """권한 체크박스 {read/write/delete/overwrite: 체크됨}(못 읽으면 None)."""
        out: dict[str, bool | None] = {}
        for p in PERMS:
            e = self._by_aid(f"perm_{p}", "CheckBox")
            try:
                out[p] = None if e is None else bool(e.get_toggle_state())
            except Exception:
                out[p] = None
        return out

    def close(self) -> bool:
        """[취소] invoke → 제목줄 닫기. 닫혔는지 확인."""
        btn = self._by_aid("cancel", "Button")
        try:
            if btn is not None:
                btn.invoke()
            else:
                self.win.iface_window.Close()
        except Exception as exc:
            log.warning("파일 속성 [취소] 실패: %s — 제목줄로 닫습니다.", exc)
            try:
                self.win.iface_window.Close()
            except Exception:
                pass
        closed = wait_window_gone(self.win, 3.0, description="파일 속성 창 닫힘")
        if not closed:
            log.warning("파일 속성 창이 안 닫힘 — 다음 동작을 막을 수 있습니다.")
        return closed
