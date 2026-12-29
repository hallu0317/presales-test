"""부서 폴더 우클릭 '폴더 관리(F)' › '폴더관리자 신청(F)...' 창 (10/22). 칸 ID 는 YAML folder_manager_request.

실측(scripts/probe_folder_manager_request.py --request, 10/22 200.7): 창 '폴더관리자 신청' — 폴더 경로(읽기, '품질보증팀\\<폴더>') ·
  폴더관리자(본인) '김지원 (jiwon01)' · 신청 사유 · [신청(R)]·[취소(C)]. [신청] → 안내 없이 창이 닫힘 → 관리자 웹 li_00315 '폴더 권한 관리 › 신청 처리'에 줄.
  신청한 뒤 다시 열면 UI 가 바뀐다고 TC 에 있다([신청] → [신청 취소], 사유 표시) — 그 모양은 테스트가 처음 잰다.
"""
from __future__ import annotations

from typing import Any

from ...core.errors import TimeoutExpiredError
from ...core.waits import wait_until
from ..settle import wait_window_gone

TITLE = "폴더관리자 신청"


def _aid(loc, key: str) -> str:
    return str(loc.get(f"folder_manager_request.{key}").candidates[0].automation_id or "")


class FolderManagerRequest:
    def __init__(self, win: Any, loc):
        self.win, self._loc = win, loc

    def _by(self, key: str, ctype: str) -> Any:
        aid = _aid(self._loc, key)
        for e in self.win.descendants(control_type=ctype):
            try:
                if str(e.element_info.automation_id or "") == aid:
                    return e
            except Exception:
                continue
        return None

    def value(self, key: str) -> str | None:
        e = self._by(key, "Edit")
        if e is None:
            return None
        try:
            return (e.get_value() or "").strip()
        except Exception:
            return (e.window_text() or "").strip()

    def buttons(self) -> list[str]:
        out = []
        for b in self.win.descendants(control_type="Button"):
            try:
                out.append((b.window_text() or "").strip() + ("" if b.is_enabled() else "(꺼짐)"))
            except Exception:
                continue
        return out

    def texts(self) -> list[str]:
        try:
            return [t for t in ((x.window_text() or "").strip() for x in self.win.descendants(control_type="Text")) if t]
        except Exception:
            return []

    def pending(self) -> bool:
        """이미 신청 중인가 — [신청 취소] 단추가 켜져 있다(신청 전엔 없거나 꺼짐)."""
        return any(b.startswith("신청 취소") and not b.endswith("(꺼짐)") for b in self.buttons())

    def _press(self, prefix: str) -> bool:
        b = next((x for x in self.win.descendants(control_type="Button") if (x.window_text() or "").strip().startswith(prefix)), None)
        if b is None:
            return False
        b.invoke()
        return True

    def submit(self, reason: str, *, timeout: float = 10.0) -> dict:
        """사유 넣고 [신청] — **실제 신청**. 뜬 안내([예]/[확인])와 창이 닫혔는지."""
        from .file_chooser import confirm_popups, handles
        e = self._by("reason", "Edit")
        if e is not None:
            # ★ 11/10 104527: 부서 폴더 신청 창에서 사유 칸 SetValue 가 COMError(InvalidOperation) — 칸이 값을 안 받는 상태(이미 신청 중이면
            #   사유가 읽기 전용, [신청 취소]가 보임)로 보인다. 터지지 말고 그 상태를 돌려준다(부르는 쪽이 이어서 처리).
            try:
                read_only = bool(e.iface_value.CurrentIsReadOnly)
            except Exception:
                read_only = False
            if read_only or self.pending():
                return {"pending": True, "reason_read_only": read_only, "buttons": self.buttons(), "texts": self.texts()[:8]}
            try:
                e.set_edit_text(reason)
            except Exception as exc:
                return {"error": f"사유 칸에 못 넣음 {type(exc).__name__}: {exc}"[:160], "buttons": self.buttons(),
                        "texts": self.texts()[:8], "pending": self.pending()}
        h0 = handles(self.win)
        btn = self._by("submit", "Button")
        if btn is None:
            return {"error": "[신청](1) 없음", "buttons": self.buttons()}
        btn.invoke()
        msgs = confirm_popups(self.win, h0, timeout=4.0, quiet=1.0, title_hint="")
        return {"popups": msgs, "closed": wait_window_gone(self.win, timeout, description="폴더관리자 신청 창 닫힘")}

    def cancel_request(self, *, timeout: float = 10.0) -> dict:
        """[신청 취소] — **실제 신청이 취소된다**. 뜬 안내([예]/[확인]) 문구와 창이 닫혔는지."""
        from .file_chooser import confirm_popups, handles
        h0 = handles(self.win)
        if not self._press("신청 취소"):
            return {"error": "[신청 취소] 없음", "buttons": self.buttons()}
        msgs = confirm_popups(self.win, h0, timeout=5.0, quiet=1.0, title_hint="")
        return {"popups": msgs, "closed": wait_window_gone(self.win, timeout, description="창 닫힘")}

    def close(self) -> bool:
        """[취소(C)]/[닫기] — 신청 안 함. ★ '신청 취소'는 안 누른다."""
        b = next((x for x in self.win.descendants(control_type="Button")
                  if (x.window_text() or "").strip().startswith(("취소", "닫기"))), None)
        try:
            b.invoke() if b is not None else self.win.iface_window.Close()
        except Exception:
            pass
        return wait_window_gone(self.win, 5.0, description="폴더관리자 신청 창 닫힘")


def open_request_window(app, desk, folder_name: str, loc, invoke_sub, *, timeout: float = 15.0) -> tuple[FolderManagerRequest | None, dict]:
    """folder_name 우클릭 → '폴더 관리' › '폴더관리자 신청' → 그 창. invoke_sub = tests.e2e.test_agent_folder_status_pages._invoke_sub."""
    from .change_request_dialog import ChangeRequestDialog
    explorer = app.window.raw
    before = ChangeRequestDialog._window_handles(desk, explorer)
    sub = invoke_sub(app, desk, folder_name, "폴더관리자 신청")
    if not sub.get("ok"):
        return None, sub

    def new_win():
        for h in ChangeRequestDialog._window_handles(desk, explorer) - before:
            try:
                w = desk.window(handle=h).wrapper_object()
                if w.is_visible() and (w.window_text() or "").startswith(TITLE):
                    return w
            except Exception:
                continue
        return None
    try:
        w = wait_until(new_win, timeout=timeout, poll=0.3, description="폴더관리자 신청 창")
    except TimeoutExpiredError:
        return None, {**sub, "error": f"{timeout:.0f}초 안에 '{TITLE}' 창이 안 뜸"}
    return FolderManagerRequest(w, loc), sub


SETTING_TITLE = "폴더관리자 지정 및 해제"


class FolderManagerSetting:
    """'폴더 관리' › '폴더관리자 설정(A)...' → '폴더관리자 지정 및 해제' 창 (10/23 실측, YAML folder_manager_setting).
    테스트 준비가 지정한 본인 줄을 빼서 **원복**하는 데 쓴다. ★ [전체 삭제]는 누르지 않는다(상속·다른 사람 줄까지 지움)."""

    def __init__(self, win: Any, loc):
        self.win, self._loc = win, loc

    def _aid(self, key: str) -> str:
        return str(self._loc.get(f"folder_manager_setting.{key}").candidates[0].automation_id or "")

    def _by(self, key: str, ctype: str) -> Any:
        aid = self._aid(key)
        for e in self.win.descendants(control_type=ctype):
            try:
                if str(e.element_info.automation_id or "") == aid:
                    return e
            except Exception:
                continue
        return None

    def _items(self) -> list[Any]:
        lst = self._by("current", "List")
        try:
            return [] if lst is None else [c for c in lst.children() if c.element_info.control_type in ("ListItem", "DataItem")]
        except Exception:
            return []

    @staticmethod
    def _texts(item: Any) -> list[str]:
        try:
            return [(t.window_text() or "").strip() for t in item.children()] or [(item.window_text() or "").strip()]
        except Exception:
            return []

    def rows(self) -> list[list[str]]:
        """[이름 (아이디), 종류, 다음 폴더에서 상속됨]. 상속 칸 '/' = 위에서 물려받음, '/<부서>/<폴더>' = 그 폴더에 지정."""
        return [self._texts(i) for i in self._items()]

    def _direct_row(self, me: str, folder_name: str) -> Any:
        for i in self._items():
            t = self._texts(i)
            if t and t[0] == me and len(t) >= 3 and t[2].rstrip("/").endswith("/" + folder_name):
                return i
        return None

    def remove_direct(self, me: str, folder_name: str, *, timeout: float = 10.0) -> dict:
        """그 폴더에 **직접** 지정된 me 줄만 골라 [<< 삭제] → [확인]. 상속된 줄은 안 건드린다. {before, removed, after, popups, closed}."""
        from .file_chooser import confirm_popups, handles
        out: dict = {"before": self.rows()}
        row = self._direct_row(me, folder_name)
        if row is None:
            out["error"] = f"'{me}' 의 이 폴더 지정 줄이 없음"
            return out
        try:
            row.select()
        except Exception as exc:
            out["error"] = f"줄 고르기 실패 {type(exc).__name__}"
            return out
        rm = self._by("remove", "Button")
        if rm is None or not rm.is_enabled():
            out["error"] = "[<< 삭제] 없음/꺼짐"
            return out
        rm.invoke()
        try:
            wait_until(lambda: self._direct_row(me, folder_name) is None or None, timeout=5.0, poll=0.2, description="목록에서 빠짐")
            out["removed"] = True
        except TimeoutExpiredError:
            out["removed"] = False
        out["after"] = self.rows()
        if not out["removed"]:
            return out
        ok = self._by("ok", "Button")
        h0 = handles(self.win)
        ok.invoke()
        out["popups"] = confirm_popups(self.win, h0, timeout=5.0, quiet=1.0, title_hint="")
        out["closed"] = wait_window_gone(self.win, timeout, description="폴더관리자 지정 창 닫힘")
        return out

    def close(self) -> bool:
        b = self._by("cancel", "Button")
        try:
            b.invoke() if b is not None else self.win.iface_window.Close()
        except Exception:
            pass
        return wait_window_gone(self.win, 5.0, description="폴더관리자 지정 창 닫힘")


def open_setting_window(app, desk, folder_name: str, loc, invoke_sub, *, timeout: float = 30.0) -> tuple[FolderManagerSetting | None, dict]:
    """folder_name 우클릭 → '폴더 관리' › '폴더관리자 설정' → '폴더관리자 지정 및 해제' 창."""
    from .change_request_dialog import ChangeRequestDialog
    explorer = app.window.raw
    before = ChangeRequestDialog._window_handles(desk, explorer)
    sub = invoke_sub(app, desk, folder_name, "폴더관리자 설정")
    if not sub.get("ok"):
        return None, sub

    def new_win():
        for h in ChangeRequestDialog._window_handles(desk, explorer) - before:
            try:
                w = desk.window(handle=h).wrapper_object()
                if w.is_visible() and (w.window_text() or "").startswith(SETTING_TITLE):
                    return w
            except Exception:
                continue
        return None
    try:
        w = wait_until(new_win, timeout=timeout, poll=0.3, description=f"'{SETTING_TITLE}' 창")
    except TimeoutExpiredError:
        # ★ 11/18: 11/17 165222 원복에서 이 창이 30초 안에 안 떠 부서 폴더관리자가 남았는데 왜인지 기록이 없었다 → 그 순간 보이는 창 목록을
        #   남긴다(제목·종류·실행 파일 — 다른 제목으로 떴는지, 안내 창에 막혔는지, 아예 안 떴는지 가르려고)
        return None, {**sub, "error": f"{timeout:.0f}초 안에 '{SETTING_TITLE}' 창이 안 뜸", "windows_now": _visible_windows()}
    return FolderManagerSetting(w, loc), sub


def _visible_windows(limit: int = 25) -> list[str]:
    """보이는 최상위 창 '제목 | 종류 | 실행 파일'(win32 — UIA 가 묶여도 읽힌다). 진단용."""
    try:
        import win32gui

        from ..agent_popups import _exe
    except Exception:
        return []
    out: list[str] = []

    def each(h, _):
        try:
            if win32gui.IsWindowVisible(h) and win32gui.GetWindowText(h):
                out.append(f"{win32gui.GetWindowText(h)[:60]} | {win32gui.GetClassName(h)} | {_exe(h)}")
        except Exception:
            pass
        return True
    try:
        win32gui.EnumWindows(each, None)
    except Exception:
        pass
    return out[:limit]
