"""문서 **보안등급 변경 신청 / 보존 기한 변경 신청** 창(WPF 마법사) 페이지 오브젝트.

실측(2026-10-06, 200.7 Win11 VM, scripts/probe_file_mgmt_dialogs.py):
  - 진입: 파일 우클릭 → '파일 관리(I)' 서브메뉴 → '문서 보안등급 변경 신청(S)...' / '문서 보존 기한 변경 신청(R)...'.
    ★ Win11 은 서브메뉴가 최상위가 아니라 **탐색기 창 밑 Menu** 로 붙는다. 키보드 ↓ 이동은 타이밍에 따라
      엉뚱한 항목('대용량 서버 작업')을 펼쳐서, **이름으로 찾은 요소를 UIA expand/invoke** 한다.
  - 창: '#32770' 이 아닌 WPF 창(class 'Window'). 외부DRM v2 마법사와 같은 부품(npUIExtLib) →
    ExportRequestDialogV2 의 승인권자·사유·결재방법 조작을 그대로 쓴다.
  - 1단계: 파일 목록(FileFolderListView) 행 = [파일명, 현재 보안등급, 변경 후 보안등급, 현재 보존 만료일,
    변경 후 보존 만료일]. 변경값 콤보(보안등급=aid 없음, 보존 기한=RetentionPeriodCombo)는
    **행 체크 + 행 선택**을 해야 켜진다(체크만으로는 켜지기도/안 켜지기도 함, 실측).
    행 선택 없이 [다음] → "선택한 파일은 요청할 권한이 없습니다" 안내가 떴다(1회 관측 — 그래서 항상 선택).
  - 2단계: 승인권자 ApproverIDCb · 결재방법 선결재/후결재 · 사유 ReasonForRequestTb · **신청 ApplyBtn**.
  - 신청 후: 창이 닫힌다(완료 팝업 없음, 실측 2회).

안전: apply() 만 되돌릴 수 없다 — allow_submit=True 일 때만 누른다.
"""
from __future__ import annotations

import time
from typing import Any

from ...core.logging_setup import get_logger
from ...person import same_person, split_person
from ..settle import expanded_items, ui_signature, wait_page_changed, wait_selected, wait_window_gone, window_gone
from .export_request_dialog_v2 import ExportRequestDialogV2
from ..ui_ids import ui_id

log = get_logger("page.change_request")

PARENT_MENU = "파일 관리"

#: 종류별 메뉴 항목(앞부분 일치, 공백 무시)·창 제목·변경값 콤보 aid('' = aid 없는 콤보)
KINDS: dict[str, dict[str, str]] = {
    "grade": {"leaf": "문서 보안등급 변경 신청", "menu_name": "문서 보안등급 변경 신청(S)...",
              "combo": "", "label": "보안등급"},
    "retention": {"leaf": "문서 보존 기한 변경 신청", "menu_name": "문서 보존 기한 변경 신청(R)...",
                  "combo": ui_id("change_dialog_ids.retention_period_combo"), "label": "보존 기한"},
}

#: 파일 목록 행의 셀 순서(실측). 빈 셀도 Text('') 로 자리를 지킨다.
ROW_FIELDS = ("name", "current_grade", "new_grade", "current_expiry", "new_expiry")


def _norm(text: str) -> str:
    return (text or "").replace(" ", "")


def _describe_popup(w: Any) -> dict:
    """못 닫은 안내 팝업이 무엇이었나 — 제목·클래스·프로그램(pid)·문구·버튼(이름·눌림 가능). 읽다 실패한 칸은 이유 글자(12/02)."""
    out: dict = {}

    def grab(key, fn):
        try:
            out[key] = fn()
        except Exception as exc:
            out[key] = f"읽기 실패 {type(exc).__name__}"

    grab("title", lambda: w.window_text())
    grab("class", lambda: w.element_info.class_name)
    grab("pid", lambda: w.element_info.process_id)
    grab("texts", lambda: [t for t in ((x.window_text() or "").strip() for x in w.descendants(control_type="Text")) if t][:8])
    grab("buttons", lambda: [((b.window_text() or "").strip(), bool(b.is_enabled()))
                             for b in w.descendants(control_type="Button")][:8])
    return out


class ChangeRequestDialog(ExportRequestDialogV2):
    """변경 신청 창 하나. kind = 'grade' | 'retention'."""

    def __init__(self, win: Any, kind: str):
        super().__init__(win)
        self.kind = kind
        #: 못 닫은 안내 팝업 기록(_close_value_popup) — 테스트가 막힘 기록에 붙인다(12/02)
        self.popup_failures: list[dict] = []

    # --- 진입 --------------------------------------------------------------
    @classmethod
    def open(cls, cloudoc, target_file: str, kind: str, *, timeout: float | None = None) -> "ChangeRequestDialog | None":
        """파일 선택 → 우클릭(WM_CONTEXTMENU) → '파일 관리' 펼침(UIA) → 종류 항목 실행 → 창 대기.
        ★ 11/30 Win10·200.5: 창이 12초 넘게 걸려(LOADING 화면) 테스트가 포기하고 파일을 지운 뒤 창이 늦게 떠
          "'…' 파일을 찾을 수 없습니다" 안내가 남았다 → 기다림을 windows.timeouts.change_dialog(기본 40초)로, 그래도 안 뜨면
          조금 더 지켜보다 늦게 뜬 창은 바로 닫는다(남은 창이 다음 테스트를 막지 않게)."""
        from pywinauto import Desktop
        if timeout is None:
            s = getattr(cloudoc, "settings", None)
            timeout = float((s.get("windows.timeouts.change_dialog", 40) if s is not None else 40) or 40)

        leaf_name = KINDS[kind]["leaf"]
        desk = Desktop(backend="uia")
        explorer = cloudoc.window.raw
        before = cls._window_handles(desk, explorer)

        cloudoc.explorer.select_file(target_file)
        cls._park_cursor()
        menu = cloudoc.explorer.open_context_menu()
        parent = next((e for e in menu.root.raw.descendants(control_type="MenuItem")
                       if _norm(e.window_text()).startswith(_norm(PARENT_MENU))), None)
        if parent is None:
            log.warning("우클릭 메뉴에 '%s' 없음: %s", PARENT_MENU, menu.item_names())
            menu.close()
            return None
        leaf = None
        # ★ expand 가 예외 없이 끝났으면 invoke 를 또 하지 않는다 — 펼친 메뉴를 다시 접는다
        #   (사용자 목격 2026-10-06: '파일 관리'가 열렸다 닫혔다 함).
        for how in ("expand", "invoke"):
            try:
                getattr(parent, how)()
                log.info("'%s' 펼침 시도: %s", PARENT_MENU, how)
            except Exception as exc:
                log.info("'%s' %s 실패: %s", PARENT_MENU, how, exc)
                continue
            end = time.monotonic() + 5
            while time.monotonic() < end and leaf is None:
                time.sleep(0.3)
                leaf = (cls._find_leaf(desk, explorer, leaf_name)
                        or cls._find_leaf_anywhere(KINDS[kind]["menu_name"]))
            break
        if leaf is None:
            log.warning("'%s' 서브메뉴에서 '%s' 를 못 찾음. 보이는 메뉴: %s",
                        PARENT_MENU, leaf_name, cls._menu_report(desk, explorer))
            # 진단(3회째도 전체 검색에서 0건): 펼친 항목 자체의 상태·자식, 최상위 창 목록을 남긴다.
            try:
                state = parent.get_expand_state()
            except Exception as exc:
                state = f"<읽기 실패 {exc}>"
            try:
                kids = [(c.element_info.control_type, (c.window_text() or "")[:30])
                        for c in parent.children()][:10]
            except Exception as exc:
                kids = [f"<읽기 실패 {exc}>"]
            try:
                tops = [(w.element_info.class_name, (w.window_text() or "")[:30]) for w in desk.windows()]
            except Exception as exc:
                tops = [f"<읽기 실패 {exc}>"]
            log.warning("[진단] '%s' 펼침상태=%s 자식=%s 최상위창=%s", PARENT_MENU, state, kids, tops)
            try:
                menu.root.send_keys("{ESC}{ESC}", focus=False)
            except Exception as exc:
                log.warning("메뉴 닫기(ESC) 실패(메뉴가 남을 수 있음): %s", exc)
            return None
        leaf.invoke()

        started = time.monotonic()
        end = started + timeout
        while time.monotonic() < end:
            time.sleep(0.5)
            found = cls._new_window(desk, explorer, before, leaf_name)
            if found is not None:
                log.info("변경 신청 창 열림(%.1f초): %r", time.monotonic() - started, found.window_text())
                return cls(found, kind)
        log.warning("'%s' 창이 %.0f초 안에 안 뜸 — 늦게 뜨면 닫으려고 15초 더 지켜봅니다.", leaf_name, timeout)
        from ...core.waits import wait_until
        try:
            late = wait_until(lambda: cls._new_window(desk, explorer, before, leaf_name), timeout=15.0, poll=0.5,
                              description=f"늦게 뜨는 '{leaf_name}' 창")
        except Exception:   # noqa: BLE001 - 끝내 안 뜸
            late = None
        if late is not None:
            closed = cls(late, kind).close()
            log.warning("'%s' 창이 %.0f초 뒤에 늦게 떠 바로 닫았습니다(닫힘 %s) — 이번엔 못 연 것으로 봅니다.",
                        leaf_name, time.monotonic() - started, closed)
        return None

    @classmethod
    def _new_window(cls, desk: Any, explorer: Any, before: Any, leaf_name: str) -> Any:
        """열기 전에 없던 창 중 제목이 그 변경 신청인 창(없으면 None)."""
        for h, w in cls._windows(desk, explorer).items():
            if h in before:
                continue
            try:
                if _norm(w.window_text()) == _norm(leaf_name):
                    return w
            except Exception:
                continue
        return None

    @classmethod
    def submenu_items(cls, cloudoc, target_file: str) -> list[str] | None:
        """(읽기 전용) 파일의 '파일 관리' 서브메뉴 항목 이름. 아무것도 실행하지 않고 메뉴를 닫는다.

        실측(2026-10-06): 1등급으로 승인된 직후 파일에서 변경 신청 두 항목이 사라졌다(4등급 기존 문서엔 있음,
        정책상 허용) → 언제 다시 나타나는지 시간대별로 재려고 쓴다. 못 열면 None."""
        from pywinauto import Desktop

        desk = Desktop(backend="uia")
        explorer = cloudoc.window.raw
        cloudoc.explorer.select_file(target_file)
        cls._park_cursor()
        menu = cloudoc.explorer.open_context_menu()
        names: list[str] | None = None
        try:
            parent = next((e for e in menu.root.raw.descendants(control_type="MenuItem")
                           if _norm(e.window_text()).startswith(_norm(PARENT_MENU))), None)
            if parent is None:
                return None
            parent.expand()
            end = time.monotonic() + 4
            while time.monotonic() < end and names is None:
                time.sleep(0.3)
                for m in cls._menus(desk, explorer):
                    try:
                        items = [(i.window_text() or "").strip() for i in m.descendants(control_type="MenuItem")]
                    except Exception:
                        continue
                    if any(_norm(n).startswith("버전관리") for n in items):
                        names = [n for n in items if n]
                        break
            return names
        finally:
            try:
                menu.root.send_keys("{ESC}{ESC}", focus=False)
            except Exception as exc:
                log.warning("파일 관리 메뉴 닫기(ESC) 실패: %s", exc)
            # 고정 0.4초 대신 — '버전 관리' 항목이 든 메뉴가 화면에서 사라질 때까지(10/14)
            end = time.monotonic() + 3.0
            while any(cls._has_item(m, "버전관리") for m in cls._menus(desk, explorer)):
                if time.monotonic() >= end:
                    log.warning("파일 관리 메뉴가 3초 안에 안 닫힘")
                    break
                time.sleep(0.1)

    @staticmethod
    def _has_item(menu: Any, prefix: str) -> bool:
        try:
            return any(_norm(i.window_text()).startswith(prefix) for i in menu.descendants(control_type="MenuItem"))
        except Exception:
            return False

    @staticmethod
    def _park_cursor() -> None:
        """마우스 커서를 화면 구석으로 치운다(요소 식별이 아니라 **간섭 제거**).

        Win32 메뉴는 커서 아래 항목을 따라 강조한다. 커서가 메뉴가 뜨는 자리에 있으면 펼친 '파일 관리'
        서브메뉴가 곧바로 닫힌다 — 사용자 목격(2026-10-06): 2·3번째 케이스에서 '열렸다 바로 닫힘'.
        직전 케이스의 click_input(실제 마우스 클릭)이 커서를 그 자리에 남긴 것으로 본다(가설)."""
        try:
            import ctypes
            ctypes.windll.user32.SetCursorPos(0, 0)
        except Exception as exc:
            log.warning("커서 치우기 실패(메뉴가 커서에 닫힐 수 있음): %s", exc)

    # 부모(ExportRequestDialogV2)는 click_input(실제 마우스)을 쓴다 → 커서가 움직여 다음 메뉴를 방해한다.
    # 이 창에서는 UIA 패턴(invoke/select)으로 누른다(마우스 안 씀).
    def next(self) -> bool:
        el = self._by_id(ui_id("change_dialog_ids.next_btn"), "Button")
        if not (el and el.is_enabled()):
            log.warning("다음(NextBtn) 이 없거나 비활성.")
            return False
        before = ui_signature(self.win)
        el.invoke()
        wait_page_changed(self.win, before, description="변경 신청 [다음] 뒤 화면")   # 고정 1초 대신(10/14)
        # ★ 11/03: 값을 안 고르고 [다음] → '변경 후 …을 설정한 파일이 없습니다. …작업을 종료하시겠습니까?'(확인=종료 · 취소=계속).
        #   1쪽에 남아 있으면 그 창을 찾아 **[취소](계속)** 로 답하고 문구를 남긴다 — 안 그러면 다음 [확인]이 작업을 끝내 버렸다
        self.last_next_popup = self._close_value_popup(timeout=1.5) if self._value_combo() is not None else ""
        return True

    #: 마지막 next() 뒤 1쪽에 남았을 때 뜬 안내 문구('' = 없음)
    last_next_popup: str = ""

    def set_approve_method(self, method: str) -> bool:
        name = {"previous": "선결재", "after": "후결재"}.get(method)
        if not name:
            raise ValueError(f"모르는 결재방법: {method} (previous/after)")
        r = self._radio_by_name(name)
        if not r:
            return False
        try:
            r.select()
            return True
        except Exception as exc:
            log.warning("결재방법 '%s' 선택 실패: %s", name, exc)
            return False

    def select_approver(self, name: str | None = None) -> str | None:
        cb = self._by_id(ui_id("change_dialog_ids.approver_id_cb"), "ComboBox")
        if not cb:
            return None
        try:
            cb.expand()
            items = expanded_items(cb)   # 고정 0.4초 대신 항목이 뜰 때까지(10/14)
            # '이름(ID)' 나눠 맞추기 — 200.5 목록은 이름만(cloudoc_e2e.person, 10/13). 부분일치 금지
            pick = next((i for i in items if name and same_person(name, *split_person(self._item_label(i)), self._item_label(i))), None)
            if pick is None and not name and items:
                pick = items[0]
            if pick is None:
                cb.collapse()
                log.warning("승인권자 목록에 '%s' 없음: %s", name, [self._item_label(i) for i in items])
                return None
            pick.select()
            wait_selected(pick)
            try:
                cb.collapse()
            except Exception as exc:
                log.debug("승인권자 콤보 접기 실패(선택은 됨): %s", exc)
            label = self._item_label(pick)
            log.info("승인권자 선택: %r", label)
            return label
        except Exception as exc:
            log.warning("승인권자 선택 실패: %s", exc)
            return None

    @staticmethod
    def _windows(desk, explorer) -> dict[int, Any]:
        """최상위 창 + 탐색기 밑 소유 창(Win11 실측: 신청 창이 탐색기 밑에 붙기도 함)."""
        found: dict[int, Any] = {}
        try:
            for w in desk.windows():
                found[w.handle] = w
        except Exception as exc:
            log.debug("최상위 창 목록 읽기 실패: %s", exc)
        try:
            for w in explorer.descendants(control_type="Window"):
                found[w.handle] = w
        except Exception as exc:
            log.debug("탐색기 밑 창 목록 읽기 실패: %s", exc)
        return found

    @classmethod
    def _window_handles(cls, desk, explorer) -> set[int]:
        return set(cls._windows(desk, explorer))

    @staticmethod
    def _menus(desk, explorer) -> list[Any]:
        """서브메뉴가 붙을 수 있는 곳 전부: 이 탐색기 밑 · **다른 탐색기 창 밑** · 최상위 #32768.

        실측(2026-10-06 드라이런): 같은 실행에서 첫 케이스는 이 탐색기 밑에서 찾았는데 2번째부터 못 찾음
        → 붙는 위치가 바뀌는 것으로 보고 범위를 넓힌다(브라우저 창은 트리가 커서 제외)."""
        menus: list[Any] = []
        hosts = [explorer]
        try:
            for w in desk.windows():
                cls_name = w.element_info.class_name or ""
                if cls_name == "#32768":
                    menus.append(w)
                elif cls_name == "CabinetWClass" and w.handle != explorer.handle:
                    hosts.append(w)
        except Exception as exc:
            log.debug("메뉴 위치 찾기 실패: %s", exc)
        for h in hosts:
            try:
                menus += list(h.descendants(control_type="Menu"))
            except Exception:
                continue
        return menus

    @classmethod
    def _find_leaf(cls, desk, explorer, leaf_name: str) -> Any:
        for m in cls._menus(desk, explorer):
            try:
                for i in m.descendants(control_type="MenuItem"):
                    if _norm(i.window_text()).startswith(_norm(leaf_name)):
                        return i
            except Exception:
                continue
        return None

    @staticmethod
    def _find_leaf_anywhere(menu_name: str) -> Any:
        """데스크톱 트리 **전체**에서 정확한 이름의 MenuItem 을 UIA 로 찾는다(FindFirst, 조건은 UIA 쪽에서 평가).

        실측(2026-10-06 드라이런 2회째): 서브메뉴가 눈에는 펼쳐졌는데(사용자 목격) 탐색기 밑·최상위 #32768
        어디에도 없었다 → 붙는 곳을 모르니 전체에서 이름으로 찾고, 찾으면 어디 밑이었는지 로그로 남긴다."""
        try:
            from pywinauto.controls.uiawrapper import UIAWrapper
            from pywinauto.uia_defines import IUIA
            from pywinauto.uia_element_info import UIAElementInfo

            uia = IUIA()
            cond = uia.build_condition(control_type="MenuItem", title=menu_name)
            elem = uia.root.FindFirst(uia.tree_scope["descendants"], cond)
            if not elem:
                return None
            info = UIAElementInfo(elem)
            chain, p = [], info.parent
            while p is not None and len(chain) < 8:
                chain.append(f"{p.control_type}:{p.class_name}:{(p.name or '')[:20]}")
                p = p.parent
            log.info("서브메뉴 항목 위치(전체 검색): %s", " < ".join(chain))
            return UIAWrapper(info)
        except Exception as exc:
            log.info("전체 검색 실패: %s", exc)
            return None

    @classmethod
    def _menu_report(cls, desk, explorer) -> list[str]:
        """진단: 지금 보이는 메뉴들의 위치와 앞 항목들."""
        out = []
        for m in cls._menus(desk, explorer):
            try:
                names = [(i.window_text() or "").strip() for i in m.descendants(control_type="MenuItem")][:6]
                owner = m.element_info.class_name or ""
                out.append(f"{owner}:{names}")
            except Exception as exc:
                out.append(f"<읽기 실패 {exc}>")
        return out

    # --- 1단계: 파일 목록 --------------------------------------------------
    def _rows(self) -> list[Any]:
        lv = self._by_id(ui_id("change_dialog_ids.file_folder_list_view"))
        if lv is None:
            return []
        try:
            return list(lv.descendants(control_type="DataItem"))
        except Exception:
            return []

    def _row_for(self, target_file: str) -> Any:
        for r in self._rows():
            if target_file in self._row_texts(r):
                return r
        return None

    @staticmethod
    def _row_texts(row: Any) -> list[str]:
        try:
            return [(t.window_text() or "").strip() for t in row.descendants(control_type="Text")]
        except Exception:
            return []

    def row_cells(self, target_file: str) -> dict[str, str] | None:
        """파일 행의 셀 {name, current_grade, new_grade, current_expiry, new_expiry}. 없으면 None."""
        row = self._row_for(target_file)
        if row is None:
            return None
        texts = self._row_texts(row)
        return dict(zip(ROW_FIELDS, texts + [""] * (len(ROW_FIELDS) - len(texts))))

    def _value_combo(self) -> Any:
        want = KINDS[self.kind]["combo"]
        try:
            for c in self.win.descendants(control_type="ComboBox"):
                if (c.element_info.automation_id or "") == want:
                    return c
        except Exception as exc:
            log.debug("변경값 콤보 찾기 실패: %s", exc)
        return None

    def select_row(self, target_file: str, *, timeout: float = 3.0) -> str:
        """파일 행을 체크 + 선택하고 변경값 콤보가 켜질 때까지 기다린다. 반환: 켜진 경로(기록용) / '' 실패."""
        row = self._row_for(target_file)
        combo = self._value_combo()
        if row is None or combo is None:
            log.warning("행(%s) 또는 변경값 콤보를 못 찾음.", target_file)
            return ""
        try:
            cb = row.descendants(control_type="CheckBox")[0]
            if not cb.get_toggle_state():
                cb.toggle()
        except Exception as exc:
            log.info("행 체크 실패: %s", exc)
        try:
            row.select()
        except Exception as exc:
            log.info("행 선택 실패: %s", exc)
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if combo.is_enabled():
                return "체크+행 선택"
            time.sleep(0.2)
        return "체크+행 선택" if combo.is_enabled() else ""

    def value_options(self) -> list[str]:
        """변경값 콤보의 항목 표시 글자 전부(펼쳤다 접음). 콤보가 꺼져 있으면 []."""
        combo = self._value_combo()
        if combo is None or not combo.is_enabled():
            return []
        out: list[str] = []
        try:
            combo.expand()
            out = [self._item_label(it) for it in expanded_items(combo)]
        except Exception as exc:
            log.warning("변경값 목록 읽기 실패: %s", exc)
        finally:
            try:
                combo.collapse()
            except Exception as exc:
                log.debug("변경값 콤보 접기 실패: %s", exc)
        return out

    def choose_value(self, value: str) -> str | None:
        """변경값 콤보에서 value(표시 글자 일부, 예 '1등급' / '1년')가 든 항목을 고른다. 반환: 고른 표시 글자."""
        combo = self._value_combo()
        if combo is None or not combo.is_enabled():
            return None
        try:
            combo.expand()
            items = expanded_items(combo)
            # 정확히 같은 것 먼저 — '1등급' 이 '11등급' 에 들어 있어 포함 비교만 하면 엉뚱한 값을 고를 수 있다(10/12)
            exact = [it for it in items if value in (self._item_label(it).strip(), (it.window_text() or "").strip())]
            starts = [it for it in items if self._item_label(it).strip().startswith(value)]
            loose = [it for it in items if value in self._item_label(it) or value in (it.window_text() or "")]
            for it in (exact or starts or loose)[:1]:
                label = self._item_label(it)
                it.select()
                wait_selected(it)
                # ★ 고르자마자 안내 팝업이 뜰 수 있다(10/21 실측: 지금 등급과 **같은 등급**을 고르면
                #   '변경 후 … 문서 보안등급 …' 팝업) — 안 닫으면 콤보가 팝업 위에 열린 채 다음 값을 계속 골랐다.
                #   문구를 남기고 [확인]으로 닫는다(키 아님).
                self.last_value_popup = self._close_value_popup()
                try:
                    combo.collapse()
                except Exception as exc:
                    log.debug("변경값 콤보 접기 실패(선택은 됨): %s", exc)
                log.info("%s 변경값 선택: %r%s", KINDS[self.kind]["label"], label,
                         f" (안내 팝업: {self.last_value_popup})" if self.last_value_popup else "")
                return label
            combo.collapse()
        except Exception as exc:
            log.warning("변경값 선택 실패: %s", exc)
        return None

    #: 마지막 choose_value 에서 뜬 안내 팝업 문구('' = 없음)
    last_value_popup: str = ""

    #: choose_value_or_other 가 원하는 값이 없어 다른 값을 골랐을 때 메모('' = 원하는 값 그대로)
    value_note: str = ""

    #: 목록에서 '실제 값'이 아닌 항목(등급·기한을 비우거나 직접 넣는 것)
    _NOT_A_VALUE = ("없음", "직접 입력")

    def choose_value_or_other(self, preferred: str) -> str | None:
        """preferred(예 '1등급'·'1년')가 목록에 있으면 그것, 없으면 **목록의 첫 실제 값**(등급 없음·기한 없음·사용자 직접 입력 빼고).
        ★ 11/13 사용자: 서버마다 등급·기한 이름이 다르다 — 200.7 이름('1등급')을 글자로 고르면 다른 서버에선 '항목 없음'으로 멈췄다.
        다른 값을 골랐으면 value_note 에 남긴다(테스트가 기록에 붙임). 반환: 고른 표시 글자(없으면 None)."""
        self.value_note = ""
        got = self.choose_value(preferred) if preferred else None
        if got:
            return got
        opts = [o.strip() for o in self.value_options() if o.strip() and not any(k in o for k in self._NOT_A_VALUE)]
        if not opts:
            return None
        got = self.choose_value(opts[0].split(" (")[0].strip())
        if got:
            self.value_note = f"'{preferred}' 이(가) 이 서버 목록에 없어 '{got}' 를 고름 — 목록 {opts[:8]}"
            log.info("%s 변경값: %s", KINDS[self.kind]["label"], self.value_note)
        return got

    def _value_popups(self) -> list[Any]:
        """신청 창 위에 뜬 안내 팝업 — 신청 창 **밑의** 창이거나 같은 제목의 최상위 창 중, [확인] 버튼이 있고
        신청 창 자신(다음·취소 버튼)이 아닌 것."""
        from pywinauto import Desktop

        cands: list[Any] = []
        try:
            cands += list(self.win.descendants(control_type="Window"))
        except Exception:
            pass
        title = KINDS[self.kind]["label"]
        try:
            for w in Desktop(backend="uia").windows():
                try:
                    if title in (w.window_text() or "") and int(w.handle) != int(self.win.handle):
                        cands.append(w)
                except Exception:
                    continue
        except Exception:
            pass
        out = []
        for w in cands:
            try:
                ids = {str(b.element_info.automation_id or "") for b in w.descendants(control_type="Button")}
                names = [(b.window_text() or "").strip() for b in w.descendants(control_type="Button")]
                if ui_id("change_dialog_ids.next_btn") in ids or ui_id("change_dialog_ids.cancel_btn") in ids:
                    continue   # 신청 창 자신
                if any(n.startswith(("확인", "OK", "취소")) for n in names):
                    out.append(w)
            except Exception:
                continue
        return out

    def _close_value_popup(self, timeout: float = 1.5) -> str:
        """안내 팝업이 뜨면(최대 timeout 초 지켜봄) 문구를 읽고 닫는다 — 보통 [확인], **'종료하시겠습니까'(작업 끝내기를 묻는 창)면 [취소]**
        (11/03: [확인]을 눌러 신청 작업이 끝나 버려 뒤 칸이 전부 빈 값이었다). 문구('' = 안 뜸)."""
        end = time.monotonic() + timeout
        pops: list[Any] = []
        while time.monotonic() < end and not pops:
            pops = self._value_popups()
            if not pops:
                time.sleep(0.15)   # 뜰 수도 안 뜰 수도 있는 팝업 — 짧게 지켜본다(기한 있음)
        msgs = []
        for w in pops:
            try:
                texts = [(t.window_text() or "").strip() for t in w.descendants(control_type="Text")]
                msgs.append(" ".join(t for t in texts if t))
                want = ("취소",) if "종료하시겠습니까" in msgs[-1] else ("확인", "OK")
                btn = next(b for b in w.descendants(control_type="Button")
                           if (b.window_text() or "").strip().startswith(want))
                btn.invoke()
                if not wait_window_gone(w, 3.0, description="변경값 안내 팝업 닫힘"):
                    log.warning("변경값 안내 팝업이 안 닫혔습니다: %s", msgs[-1])
            except Exception as exc:
                # ★ 12/02 115707: 닫기 실패(-2147220992 = 요소 비활성) 뒤 [다음]이 '요청할 권한이 없습니다'로 막혔는데 팝업 문구가 없어
                #   원인을 못 가렸다 → 그 창이 무엇이었나(제목·클래스·프로그램·문구·버튼과 눌림 가능 여부)를 같이 남긴다(측정)
                seen = _describe_popup(w)
                self.popup_failures.append({"error": f"{exc}"[:160], **seen})
                log.warning("변경값 안내 팝업 닫기 실패: %s · 창 %s", exc, seen)
        return " / ".join(m for m in msgs if m)

    def blocked_message(self) -> str | None:
        """[다음] 뒤 '진행할 수 없습니다' 안내(권한 없음 등)가 떴으면 그 문구."""
        try:
            texts = [(t.window_text() or "").strip() for t in self.win.descendants(control_type="Text")]
        except Exception:
            return None
        if any("진행할 수 없습니다" in t for t in texts):
            return " / ".join(t for t in texts if t and ("없습니다" in t or "진행" in t))
        return None

    def row_names(self) -> list[str]:
        """창 파일 목록의 모든 파일명(진단용 — 이전 파일이 섞였는지)."""
        out = []
        for r in self._rows():
            texts = [t for t in self._row_texts(r) if t]
            if texts:
                out.append(texts[0])
        return out

    def blocked_files(self) -> list[str]:
        """'진행할 수 없습니다' 안내의 '결재 불가 파일' 목록(CntList)."""
        lst = self._by_id(ui_id("change_dialog_ids.cnt_list"))
        if lst is None:
            return []
        try:
            return [t for t in ((x.window_text() or "").strip() for x in lst.descendants(control_type="Text")) if t]
        except Exception:
            return []

    # --- 신청(옵트인) ------------------------------------------------------
    def apply(self, *, allow_submit: bool = False, timeout: float = 10.0) -> dict[str, Any]:
        """신청(ApplyBtn) — **되돌릴 수 없다.** 판정은 '창이 닫혔다'(완료 팝업 없음, 실측)."""
        el = self._by_id(ui_id("change_dialog_ids.apply_btn"), "Button")
        if el is None or not el.is_enabled():
            return {"status": "not_ready", "note": "신청(ApplyBtn) 없음/비활성"}
        if not allow_submit:
            log.warning("[드라이런] 신청 안 함(allow_submit=False).")
            return {"status": "dry_run"}
        el.invoke()
        log.info("%s 변경 신청(ApplyBtn) 실행.", KINDS[self.kind]["label"])
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if not self.is_alive():
                return {"status": "submitted", "closed": True}
            msg = self.blocked_message()
            if msg:
                return {"status": "blocked", "message": msg}
            time.sleep(0.4)
        return {"status": "no_confirm", "closed": False}

    #: 마지막 close()/after_close_keys() 에서 만난 확인 창 문구('…작업을 종료하시겠습니까?' 등) — 테스트가 결과에 남긴다
    last_close_popups: list[str] = []

    def confirm_close(self, before: set[int], timeout: float = 4.0) -> bool:
        """닫기를 누른 **뒤** — 확인 창('…변경 신청 작업을 종료하시겠습니까?')이 뜨면 문구를 남기고 [예]/[확인]으로 답한 뒤
        창이 닫혔는지 본다. ★ 11/03: 11/02~03 실행에서 [취소]·Alt+C 뒤 이 확인 창이 떴는데(칸 확인 테스트 기록) 닫기 코드가
        몰라 4초 기다리다 '안 닫힘'으로 실패했다. 신청은 안 한다(닫기를 확인하는 것뿐)."""
        from . import file_chooser
        if window_gone(self.win):
            self.last_close_popups = []
            return True
        self.last_close_popups = file_chooser.confirm_popups(self.win, before, timeout=2.0)
        if self.last_close_popups:
            log.info("변경 신청 창 닫기 확인 창: %s", self.last_close_popups)
        return wait_window_gone(self.win, timeout, description="변경 신청 창 닫힘")

    def close(self) -> bool:
        """취소(CancelBtn)로 닫는다(확인 창이 뜨면 [예]). 신청은 안 한다. 이미 닫혔으면 True."""
        from . import file_chooser
        if window_gone(self.win):
            return True
        el = self._by_id(ui_id("change_dialog_ids.cancel_btn"), "Button")
        if el is not None:
            before = file_chooser.handles(self.win)
            try:
                el.invoke()
                return self.confirm_close(before)
            except Exception as exc:
                log.warning("취소(CancelBtn) 실패 — 창 닫기로: %r", exc)
        try:
            before = file_chooser.handles(self.win)
            self.win.close()
            return self.confirm_close(before)
        except Exception as exc:
            log.warning("변경 신청 창 닫기 실패: %r", exc)   # repr — 11/03 기록에 빈 문구만 남았다
            return window_gone(self.win)
