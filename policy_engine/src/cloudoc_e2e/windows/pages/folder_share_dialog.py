"""폴더 공유 — 폴더 우클릭 '공유(S)' › '공유 설정(H)...' 창 · [추가] '부서(그룹) 및 사용자 선택' 창 · '공유 폴더 목록(L)...' 창.

실측(2026-10-21, scripts/probe_folder_share.py --picker): 칸 ID 는 로케이터 YAML(folder_share)에만.
  ★ 부서문서함 폴더(폴더관리자 아님)엔 '공유(S)'가 없다 — 개인문서함 폴더엔 있다.
  공유 설정 창 = '<폴더> 속성'(탭 '공유'), 맨 위 '이 폴더를 다른 사람과 공유'를 켜야 아래 칸이 켜진다.
  [확인]은 저장(공유가 걸림) — 이 페이지의 창 테스트는 [취소]로만 닫는다(누르는 쪽이 따로 판단).
하위 메뉴는 Win11 에서 탐색기 밑에 붙어 이름으로 찾은 항목을 UIA expand/invoke 한다(ChangeRequestDialog 메뉴 찾기 재사용).
"""
from __future__ import annotations

from typing import Any

from ...core.errors import TimeoutExpiredError
from ...core.logging_setup import get_logger
from ...core.waits import wait_until
from ..settle import toggle_to, wait_window_gone

log = get_logger("page.folder_share")

PARENT = "공유(S)"
LEAF_SETTINGS = "공유 설정"
LEAF_LIST = "공유 폴더 목록"


def _norm(s: str | None) -> str:
    return (s or "").replace(" ", "").strip()


def _aid(locators, key: str) -> str:
    return str(locators.get(f"folder_share.{key}").candidates[0].automation_id or "")


def _by_aid(win: Any, aid: str, ctype: str | None = None) -> Any:
    try:
        for e in (win.descendants(control_type=ctype) if ctype else win.descendants()):
            if str(e.element_info.automation_id or "") == aid:
                return e
    except Exception:
        pass
    return None


def _rows(lst: Any) -> list[list[str]]:
    if lst is None:
        return []
    out = []
    try:
        for it in lst.children():
            if it.element_info.control_type in ("ListItem", "DataItem"):
                out.append([(c.window_text() or "").strip() for c in it.children()] or [(it.window_text() or "").strip()])
    except Exception:
        pass
    return out


def open_share_menu(cloudoc, folder_name: str, leaf: str, *, timeout: float = 15.0,
                    want_aid: str | None = None) -> tuple[Any, list[str]]:
    """폴더 선택 → 우클릭 → '공유(S)' 펼침 → leaf 로 시작하는 항목 실행 → 새 창. (창 또는 None, 하위 메뉴 이름).
    want_aid = 그 창에 있어야 할 요소 AutomationId — 있으면 그 요소가 있는 창만 고른다."""
    from pywinauto import Desktop

    from .change_request_dialog import ChangeRequestDialog

    desk = Desktop(backend="uia")
    explorer = cloudoc.window.raw
    before = ChangeRequestDialog._window_handles(desk, explorer)
    cloudoc.explorer.select_file(folder_name)
    ChangeRequestDialog._park_cursor()
    menu = cloudoc.explorer.open_context_menu()
    top = [(e.window_text() or "").strip() for e in menu.root.raw.descendants(control_type="MenuItem")]
    parent = next((e for e in menu.root.raw.descendants(control_type="MenuItem") if _norm(e.window_text()) == _norm(PARENT)), None)
    if parent is None:
        log.warning("우클릭 메뉴에 '%s' 없음(부서문서함은 폴더관리자만): %s", PARENT, top)
        menu.root.send_keys("{ESC}{ESC}", focus=False)
        return None, []
    parent.expand()

    def subs():
        names = []
        for m in ChangeRequestDialog._menus(desk, explorer):
            try:
                names += [i for i in m.descendants(control_type="MenuItem") if (i.window_text() or "").strip() not in top]
            except Exception:
                continue
        return names or None

    try:
        items = wait_until(subs, timeout=5.0, poll=0.2, description="공유 하위 메뉴")
    except TimeoutExpiredError:
        menu.root.send_keys("{ESC}{ESC}", focus=False)
        return None, []
    names = [(i.window_text() or "").strip() for i in items]
    hit = next((i for i in items if _norm(i.window_text()).startswith(_norm(leaf))), None)
    if hit is None:
        menu.root.send_keys("{ESC}{ESC}{ESC}", focus=False)
        return None, names
    hit.invoke()

    def new_window():
        # ★ 10/22: 메뉴를 누른 직후 잠깐 생겼다 사라지는 창을 잡아 wrapper_object 에서 COMError(-2147220991)로 멈췄다 →
        #   새 핸들 중 **실제로 읽히고 보이는** 창만 고른다(못 읽는 건 다음 확인 때 다시 본다)
        for h in ChangeRequestDialog._window_handles(desk, explorer) - before:
            try:
                w = desk.window(handle=h).wrapper_object()
                # ★ 10/22 부서 폴더: 공유 설정 창('<폴더> 속성')과 함께 제목 'NETIDQA'(#32770) 새 창도 생겨 그쪽을 잡았다
                #   (창은 떠 있었는데 [확인]을 못 찾음 — 사용자 화면) → 있어야 할 요소가 있는 창만
                if w.is_visible() and (want_aid is None or _by_aid(w, want_aid) is not None):
                    return w
            except Exception:
                continue
        return None
    try:
        w = wait_until(new_window, timeout=timeout, poll=0.2, description=f"'{leaf}' 창")
    except TimeoutExpiredError:
        return None, names
    return w, names


def _close_cancel(win: Any, locators) -> bool:
    btn = _by_aid(win, _aid(locators, "cancel"), "Button")
    try:
        btn.invoke() if btn is not None else win.iface_window.Close()
    except Exception as exc:
        log.warning("창 [취소] 실패: %s — 제목줄로 닫습니다.", exc)
        try:
            win.iface_window.Close()
        except Exception:
            pass
    return wait_window_gone(win, 5.0, description="창 닫힘")


class SharePicker:
    """'부서(그룹) 및 사용자 선택' 창."""

    def __init__(self, win: Any, locators):
        self.win, self._loc = win, locators

    def _el(self, key: str, ctype: str) -> Any:
        return _by_aid(self.win, _aid(self._loc, key), ctype)

    def selected(self) -> list[list[str]]:
        return _rows(self._el("pick_list", "List"))

    def find_node(self, path: list[str], *, contains_last: bool = False, timeout: float = 8.0) -> Any:
        """트리를 맨 위부터 path 이름대로 펼쳐 내려간다(마지막은 contains_last 면 '포함'). 못 찾으면 None."""
        tree = self._el("pick_tree", "Tree")
        if tree is None:
            return None
        node: Any = None
        level = [c for c in tree.children() if c.element_info.control_type == "TreeItem"]
        for i, name in enumerate(path):
            last = i == len(path) - 1

            def match(items, name=name, last=last):
                for c in items:
                    t = (c.window_text() or "").strip()
                    if (contains_last and last and name in t) or t == name:
                        return c
                return None

            node = match(level)
            if node is None:
                return None
            if not last:
                try:
                    node.expand()
                except Exception:
                    pass
                try:   # 펼친 뒤 아이가 생길 때까지(서버에서 받아 오는 조직도)
                    level = wait_until(lambda n=node: [c for c in n.children() if c.element_info.control_type == "TreeItem"] or None,
                                       timeout=timeout, poll=0.2, description=f"'{name}' 아래 목록")
                except TimeoutExpiredError:
                    return None
        return node

    def add_node(self, node: Any) -> bool:
        before = len(self.selected())
        try:
            node.select()
        except Exception as exc:
            log.warning("트리 항목 고르기 실패: %s", exc)
            return False
        btn = self._el("pick_add", "Button")
        if btn is None:
            return False
        btn.invoke()
        try:
            wait_until(lambda: len(self.selected()) > before, timeout=5.0, poll=0.2, description="선택된 목록에 추가됨")
            return True
        except TimeoutExpiredError:
            return False

    def open_search(self) -> Any:
        """[검색(S)...] → 새 창(아직 측정 전 — 호출자가 모양을 기록). 못 열면 None."""
        from .file_chooser import handles, wait_new_window
        btn = self._el("pick_search", "Button")
        if btn is None:
            return None
        before = handles(self.win)
        btn.invoke()
        return wait_new_window(self.win, before, timeout=8.0)

    def search_add(self, text: str, match: str = "") -> dict:
        """[검색(S)...] → '검색할 이름' 칸에 text(**이름** — 10/21 1회째 아이디로는 0건) → [검색(F)] →
        결과에서 match(기본 text, 예 아이디)가 든 줄 고름 → [추가(I)] → [닫기(C)].
        결과 {opened, results, picked, added, texts(결과가 없을 때 창 글자)}. added = 고른 목록이 하나 늘었나."""
        match = match or text
        out: dict = {"opened": False, "results": [], "picked": None, "added": False}
        sw = self.open_search()
        if sw is None:
            return out
        out["opened"], out["title"] = True, sw.window_text()
        before = len(self.selected())
        try:
            box = _by_aid(sw, _aid(self._loc, "find_text"), "Edit")
            box.set_edit_text(text)
            _by_aid(sw, _aid(self._loc, "find_go"), "Button").invoke()
            lst = _by_aid(sw, _aid(self._loc, "find_list"), "List")
            try:   # 결과 줄이 생길 때까지
                wait_until(lambda: _rows(lst) or None, timeout=8.0, poll=0.2, description="검색 결과")
            except TimeoutExpiredError:
                pass
            out["results"] = _rows(lst)[:10]
            if not out["results"]:
                try:
                    out["texts"] = [(t.window_text() or "").strip() for t in sw.descendants(control_type="Text")][:10]
                    out["box_now"] = box.get_value()
                except Exception:
                    pass
            item = next((i for i in lst.children() if i.element_info.control_type in ("ListItem", "DataItem")
                         and any(match in (c.window_text() or "") for c in i.children())), None)
            if item is not None:
                item.select()
                out["picked"] = [(c.window_text() or "").strip() for c in item.children()]
                _by_aid(sw, _aid(self._loc, "find_add"), "Button").invoke()
                try:
                    wait_until(lambda: len(self.selected()) > before, timeout=5.0, poll=0.2, description="검색으로 추가됨")
                    out["added"] = True
                except TimeoutExpiredError:
                    pass
        finally:
            try:
                if sw.is_visible():
                    close = _by_aid(sw, _aid(self._loc, "find_close"), "Button")
                    close.invoke() if close is not None else sw.iface_window.Close()
                    wait_window_gone(sw, 5.0, description="검색 창 닫힘")
            except Exception:
                pass
        return out

    def ok(self) -> bool:
        btn = _by_aid(self.win, _aid(self._loc, "ok"), "Button")
        if btn is None:
            return False
        btn.invoke()
        return wait_window_gone(self.win, 5.0, description="사용자 선택 창 닫힘")

    def cancel(self) -> bool:
        return _close_cancel(self.win, self._loc)


class FolderShareDialog:
    """'<폴더> 속성'(탭 '공유') 창."""

    def __init__(self, win: Any, locators):
        self.win, self._loc = win, locators

    @classmethod
    def open(cls, cloudoc, folder_name: str) -> "tuple[FolderShareDialog | None, list[str]]":
        win, names = open_share_menu(cloudoc, folder_name, LEAF_SETTINGS, want_aid=_aid(cloudoc.driver.locators, "ok"))
        if win is not None and _by_aid(win, _aid(cloudoc.driver.locators, "ok"), "Button") is None:
            # 10/22 부서 폴더 3번째 경우: 공유 설정 대신 제목 'NETIDQA'(#32770) 창이 잡혀 [확인]을 못 찾았다 — 그 창이 무엇인지 남긴다(진단)
            try:
                texts = [(t.window_text() or "").strip() for t in win.descendants(control_type="Text")]
                btns = [(b.window_text() or "").strip() for b in win.descendants(control_type="Button")]
                log.warning("공유 설정 창이 아닌 창이 떴습니다: 제목 %r · class %r · 글자 %s · 버튼 %s",
                            win.window_text(), win.element_info.class_name, [t for t in texts if t], btns)
            except Exception as exc:
                log.warning("공유 설정 창이 아닌 창이 떴습니다(읽기 실패 %s): 제목 %r", exc, win.window_text())
        return (cls(win, cloudoc.driver.locators) if win is not None else None), names

    def _el(self, key: str, ctype: str) -> Any:
        return _by_aid(self.win, _aid(self._loc, key), ctype)

    @property
    def title(self) -> str:
        return self.win.window_text() or ""

    def tabs(self) -> list[str]:
        try:
            return [(t.window_text() or "").strip() for t in self.win.descendants(control_type="TabItem")]
        except Exception:
            return []

    def enabled(self, key: str, ctype: str) -> bool | None:
        e = self._el(key, ctype)
        try:
            return None if e is None else bool(e.is_enabled())
        except Exception:
            return None

    def share_on(self, on: bool = True) -> bool:
        box = self._el("share_on", "CheckBox")
        if box is None:
            return False
        toggle_to(box, on)
        try:   # 켜면 아래 칸(공유 이름)이 켜질 때까지
            wait_until(lambda: self.enabled("share_name", "Edit") is on, timeout=5.0, poll=0.2, description="공유 칸 켜짐")
        except TimeoutExpiredError:
            pass
        return bool(box.get_toggle_state()) == on

    def share_name(self) -> str:
        e = self._el("share_name", "Edit")
        try:
            return str(e.get_value()) if e is not None else ""
        except Exception:
            return (e.window_text() or "") if e is not None else ""

    def set_share_name(self, text: str) -> bool:
        e = self._el("share_name", "Edit")
        if e is None:
            return False
        e.set_edit_text(text)
        return self.share_name() == text

    def targets(self) -> list[list[str]]:
        return _rows(self._el("targets", "List"))

    def snapshot(self) -> dict:
        """공유 창 상태 — 공유 체크·칸이 켜졌나·대상 줄·'만료된 권한 재설정' 켜짐(10/28, 152행)."""
        box = self._el("share_on", "CheckBox")
        try:
            on = bool(box.get_toggle_state()) if box is not None else None
        except Exception:
            on = None
        return {"share_on": on, "share_name_enabled": self.enabled("share_name", "Edit"), "add_enabled": self.enabled("add", "Button"),
                "targets": self.targets(), "reset_expired_enabled": self.enabled("reset_expired", "Button")}

    def reset_expired(self, *, timeout: float = 5.0) -> dict:
        """[만료된 권한 재설정] — 누르고 창 상태가 바뀔 때까지(최대 timeout). 저장은 안 한다(호출자가 취소/확인).
        ★ 처음 누르는 단추라 모달 안내가 뜰 수 있다 — invoke 가 모달에 막히지 않게 win32 BM_CLICK(PostMessage, 마우스 아님)으로 누르고,
          새 안내 창은 글자를 남기고 [확인]."""
        import win32con
        import win32gui
        from .file_chooser import confirm_popups, handles
        btn = self._el("reset_expired", "Button")
        before = self.snapshot()
        if btn is None:
            return {"error": "[만료된 권한 재설정] 없음", "before": before}
        if not btn.is_enabled():
            return {"error": "[만료된 권한 재설정] 꺼짐", "before": before}
        hs = handles(self.win)
        win32gui.PostMessage(int(btn.handle), win32con.BM_CLICK, 0, 0)
        popups = confirm_popups(self.win, hs, timeout=timeout, quiet=1.0)
        try:
            wait_until(lambda: (self.snapshot() != before) or None, timeout=timeout, poll=0.2, description="재설정 뒤 창 바뀜")
        except TimeoutExpiredError:
            pass
        return {"before": before, "after": self.snapshot(), "popups": popups}

    def open_picker(self) -> SharePicker | None:
        from .file_chooser import handles, wait_new_window
        btn = self._el("add", "Button")
        if btn is None:
            return None
        before = handles(self.win)
        btn.invoke()
        w = wait_new_window(self.win, before, timeout=10.0)
        return SharePicker(w, self._loc) if w is not None else None

    def remove_first_target(self) -> bool:
        lst = self._el("targets", "List")
        before = len(self.targets())
        if lst is None or not before:
            return False
        first = next(i for i in lst.children() if i.element_info.control_type in ("ListItem", "DataItem"))
        first.select()
        btn = self._el("remove", "Button")
        if btn is None:
            return False
        btn.invoke()
        try:
            wait_until(lambda: len(self.targets()) < before, timeout=5.0, poll=0.2, description="공유 대상 줄어듦")
            return True
        except TimeoutExpiredError:
            return False

    #: 권한 칸 — (이름, 허용 aid, 거부 aid). 10/21 측정(거부 칸은 UIA 이름이 비어 있다)
    PERMS = (("모든 권한", "9165", "9166"), ("읽기", "9008", "9119"), ("쓰기", "9009", "9120"),
             ("목록 보기", "9011", "9122"), ("사용자 정의", "9167", "9168"))

    def select_target(self, text: str) -> bool:
        """공유 대상 목록에서 text 가 든 줄을 고른다(권한 칸은 고른 대상의 값을 보여 준다)."""
        lst = self._el("targets", "List")
        if lst is None:
            return False
        for it in lst.children():
            try:
                if it.element_info.control_type in ("ListItem", "DataItem") and text in (it.window_text() or ""):
                    it.select()
                    return True
            except Exception:
                continue
        return False

    def permissions(self) -> dict[str, dict]:
        """{권한 이름: {allow, deny, allow_on, deny_on}} — 체크 상태와 켜짐(바꿀 수 있나)."""
        out = {}
        for name, a, d in self.PERMS:
            ea, ed = _by_aid(self.win, a, "CheckBox"), _by_aid(self.win, d, "CheckBox")

            def st(e):
                try:
                    return None if e is None else bool(e.get_toggle_state())
                except Exception:
                    return None
            out[name] = {"allow": st(ea), "deny": st(ed),
                         "allow_on": ea.is_enabled() if ea is not None else None, "deny_on": ed.is_enabled() if ed is not None else None}
        return out

    def set_permission(self, name: str, *, allow: bool | None = None, deny: bool | None = None) -> dict:
        """권한 칸 하나를 맞춘다(바뀐 뒤 상태를 돌려준다 — 제품이 다른 칸을 같이 바꿀 수 있다)."""
        row = next((r for r in self.PERMS if r[0] == name), None)
        if row is None:
            raise ValueError(name)
        for want, aid in ((allow, row[1]), (deny, row[2])):
            if want is None:
                continue
            e = _by_aid(self.win, aid, "CheckBox")
            if e is not None:
                toggle_to(e, want)
        return self.permissions()

    def open_advanced(self, *, timeout: float = 10.0) -> "AdvancedPermWindow | None":
        """[고급 설정] → 고급 설정 창. 대상을 먼저 골라야 켜진다(select_target). 못 열면 None."""
        from .file_chooser import handles, wait_new_window
        btn = self._el("advanced", "Button")
        try:
            wait_until(lambda: btn is not None and btn.is_enabled() or None, timeout=5.0, poll=0.2, description="[고급 설정] 켜짐")
        except TimeoutExpiredError:
            return None
        before = handles(self.win)
        btn.invoke()
        w = wait_new_window(self.win, before, timeout=timeout)
        return AdvancedPermWindow(w, self._loc) if w is not None else None

    def set_auto_release(self, when) -> dict:
        """'다음 일시에 자동 해제' 고르고 날짜·시각 칸에 when(datetime)을 넣는다 — 날짜 칸은 Win32 DateTimePicker 라
        DTM_SETSYSTEMTIME(pywinauto win32 래퍼)로 넣는다(키보드·마우스 아님). 넣은 뒤 다시 읽은 값."""
        from pywinauto.controls.common_controls import DateTimePickerWrapper
        radio = self._el("release_auto", "RadioButton")
        if radio is None:
            return {"error": "자동 해제 라디오 없음"}
        try:
            radio.select()
        except Exception:
            radio.invoke()
        out = {"radio": bool(radio.is_selected())}
        for key in ("release_date", "release_time"):
            pane = self._el(key, "Pane")
            if pane is None:
                out[key] = "칸 없음"
                continue
            try:
                dtp = DateTimePickerWrapper(pane.handle)
                dtp.set_time(year=when.year, month=when.month, day=when.day, hour=when.hour, minute=when.minute, second=0)
                t = dtp.get_time()
                out[key] = f"{t.wYear:04d}-{t.wMonth:02d}-{t.wDay:02d} {t.wHour:02d}:{t.wMinute:02d}"
            except Exception as exc:
                out[key] = f"넣기 실패 {type(exc).__name__}: {exc}"[:160]
                # 10/22 실측: 날짜 칸이 과거 날짜를 안 받았다(DTM_SETSYSTEMTIME 실패 — 칸의 최소 날짜) → 지금 칸 값을 같이 남긴다
                try:
                    t = DateTimePickerWrapper(pane.handle).get_time()
                    out[f"{key}_now"] = f"{t.wYear:04d}-{t.wMonth:02d}-{t.wDay:02d} {t.wHour:02d}:{t.wMinute:02d}"
                except Exception as exc2:
                    out[f"{key}_now"] = f"읽기 실패 {type(exc2).__name__}"
        return out

    def save_expect_block(self) -> dict:
        """[확인] — 잘못된 값일 때만. 안내를 모아 닫고 창이 **남아 있는지**(alive=False 면 저장된 것)."""
        from .file_chooser import confirm_popups, handles
        btn = self._el("ok", "Button")
        before = handles(self.win)
        btn.invoke()
        msgs = confirm_popups(self.win, before, timeout=5.0, quiet=1.0)
        try:
            alive = bool(self.win.is_visible())
        except Exception:
            alive = False
        return {"popups": msgs, "alive": alive}

    def save(self) -> dict:
        """[확인] — **공유가 걸린다**. 뜬 안내를 모아 닫고 창이 닫혔는지. 결과 {popups, closed}."""
        from .file_chooser import confirm_popups, handles
        btn = self._el("ok", "Button")
        before = handles(self.win)
        btn.invoke()
        msgs = confirm_popups(self.win, before, timeout=5.0, quiet=1.0)
        return {"popups": msgs, "closed": wait_window_gone(self.win, 8.0, description="공유 설정 창 닫힘")}

    def cancel(self) -> bool:
        return _close_cancel(self.win, self._loc)


class AdvancedPermWindow:
    """공유 창 [고급 설정] 창 — 7가지 권한 줄마다 허용·거부(10/22 실측). 칸 ID 는 YAML folder_share.adv_*(_aid 가 folder_share. 를 붙인다)."""

    #: (이름, YAML 키 줄기)
    ROWS = (("모든 권한", "all"), ("읽기", "read"), ("쓰기", "write"), ("편집", "edit"), ("삭제", "delete"),
            ("하위 삭제", "subdelete"), ("목록 보기", "list"), ("폴더 생성", "mkdir"))

    def __init__(self, win: Any, locators):
        self.win, self._loc = win, locators

    def _box(self, stem: str, side: str) -> Any:
        return _by_aid(self.win, _aid(self._loc, f"adv_{stem}_{side}"), "CheckBox")

    def state(self) -> dict[str, dict]:
        out = {}
        for name, stem in self.ROWS:
            row = {}
            for side in ("allow", "deny"):
                e = self._box(stem, side)
                try:
                    row[side] = None if e is None else bool(e.get_toggle_state())
                except Exception:
                    row[side] = None
            out[name] = row
        return out

    def set(self, name: str, *, allow: bool | None = None, deny: bool | None = None) -> dict:
        stem = next(s for n, s in self.ROWS if n == name)
        for want, side in ((allow, "allow"), (deny, "deny")):
            if want is None:
                continue
            e = self._box(stem, side)
            if e is not None:
                toggle_to(e, want)
        return self.state()

    def ok(self) -> bool:
        """[확인] — 공유 창으로 돌아간다(공유 창 [확인]을 눌러야 저장)."""
        btn = _by_aid(self.win, _aid(self._loc, "adv_ok"), "Button")
        if btn is None:
            return False
        btn.invoke()
        return wait_window_gone(self.win, 5.0, description="고급 설정 창 닫힘")

    def cancel(self) -> bool:
        btn = _by_aid(self.win, _aid(self._loc, "adv_cancel"), "Button")
        try:
            btn.invoke() if btn is not None else self.win.iface_window.Close()
        except Exception:
            pass
        return wait_window_gone(self.win, 5.0, description="고급 설정 창 닫힘")


class ShareListWindow:
    """'공유 폴더 목록' 창(제목 'ClouDoc', 탭 '공유 폴더')."""

    def __init__(self, win: Any, locators):
        self.win, self._loc = win, locators

    @classmethod
    def open(cls, cloudoc, folder_name: str) -> "ShareListWindow | None":
        win, _ = open_share_menu(cloudoc, folder_name, LEAF_LIST, want_aid=_aid(cloudoc.driver.locators, "targets"))
        return cls(win, cloudoc.driver.locators) if win is not None else None

    def headers(self) -> list[str]:
        try:
            return [(h.window_text() or "").strip() for h in self.win.descendants(control_type="HeaderItem")]
        except Exception:
            return []

    def rows(self) -> list[list[str]]:
        return _rows(_by_aid(self.win, _aid(self._loc, "targets"), "List"))

    def buttons(self) -> dict[str, bool]:
        out = {}
        for key in ("list_unshare", "list_open", "list_props"):
            e = _by_aid(self.win, _aid(self._loc, key), "Button")
            out[key] = e is not None
        return out

    def _select_row(self, share_name: str) -> bool:
        lst = _by_aid(self.win, _aid(self._loc, "targets"), "List")
        item = next((i for i in (lst.children() if lst else []) if share_name in (i.window_text() or "")), None)
        if item is None:
            return False
        item.select()
        return True

    def open_properties(self, share_name: str) -> Any:
        """그 줄 고름 → [속성] → 새 창(공유 설정 '<폴더> 속성' 기대). 못 열면 None."""
        from .file_chooser import handles, wait_new_window
        if not self._select_row(share_name):
            return None
        before = handles(self.win)
        _by_aid(self.win, _aid(self._loc, "list_props"), "Button").invoke()
        return wait_new_window(self.win, before, timeout=10.0)

    def open_target(self, share_name: str, *, timeout: float = 15.0) -> Any:
        """그 줄 고름 → [대상 열기] → 새 탐색기 창(제목에 폴더 이름). 못 열면 None."""
        from pywinauto import Desktop
        desk = Desktop(backend="uia")
        if not self._select_row(share_name):
            return None
        before = {int(w.handle) for w in desk.windows(class_name="CabinetWClass")}
        _by_aid(self.win, _aid(self._loc, "list_open"), "Button").invoke()

        def new_explorer():
            for w in desk.windows(class_name="CabinetWClass"):
                try:
                    if int(w.handle) not in before and w.is_visible():
                        return w
                except Exception:
                    continue
            return None
        try:
            return wait_until(new_explorer, timeout=timeout, poll=0.3, description="대상 열기 탐색기 창")
        except TimeoutExpiredError:
            return None

    def unshare(self, share_name: str) -> dict:
        """목록에서 share_name 줄을 골라 [공유 해제] → 뜬 안내(확인·예)를 모아 닫고 → 그 줄이 사라질 때까지. {popups, gone}."""
        from .file_chooser import confirm_popups, handles
        lst = _by_aid(self.win, _aid(self._loc, "targets"), "List")
        item = next((i for i in (lst.children() if lst else []) if share_name in (i.window_text() or "")), None)
        if item is None:
            return {"popups": [], "gone": share_name not in str(self.rows()), "note": "줄 없음"}
        item.select()
        before = handles(self.win)
        _by_aid(self.win, _aid(self._loc, "list_unshare"), "Button").invoke()
        msgs = confirm_popups(self.win, before, timeout=5.0, quiet=1.0)
        try:
            wait_until(lambda: share_name not in str(self.rows()), timeout=8.0, poll=0.3, description="공유 해제 뒤 목록")
            gone = True
        except TimeoutExpiredError:
            gone = False
        return {"popups": msgs, "gone": gone}

    def cancel(self) -> bool:
        return _close_cancel(self.win, self._loc)
