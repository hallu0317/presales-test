"""신청 창의 [파일 추가]·[폴더 추가]가 여는 **Windows 파일 고르기 창** 조작(10/21).

변경 신청 창(FileAddBtn)·외부DRM 마법사(AddFileBtn/AddFolderBtn)가 같은 쪽을 쓴다고 보고 한 곳에 둔다.
★ 이 창의 모양은 아직 **실측 전**이다. 표준 '열기' 창(#32770 — 파일 이름 칸 aid 1148, [열기] aid 1, [취소] aid 2)을
  가정하되, 그 칸이 없으면 **아무것도 넣지 않고** 창 모양(제목·클래스·버튼·칸)을 남기고 [취소]로 닫는다.
  측정 → 확인 → 수정(CLAUDE.md): 모양이 다르면 그 기록을 보고 고친다.

마우스 금지 — 칸은 set_edit_text, 버튼은 invoke.
"""
from __future__ import annotations

import time
from typing import Any

from ...core.errors import TimeoutExpiredError
from ...core.logging_setup import get_logger
from ...core.waits import wait_until
from ..settle import wait_window_gone
from ..ui_ids import ui_id

log = get_logger("page.file_chooser")

#: 표준 '열기' 창 요소(Win32 공용 대화상자 — 윈도우 버전 공통 번호)
NAME_EDIT_AID = "1148"
OPEN_AID = "1"
CANCEL_AID = "2"


def _top_and_owned(owner: Any) -> list[Any]:
    """창이 붙을 수 있는 곳 — 최상위 + 신청 창 밑(링크 창·UNC 안내처럼 밑에 붙는 경우가 있었다)."""
    from pywinauto import Desktop

    out: list[Any] = []
    try:
        out += list(Desktop(backend="uia").windows())
    except Exception:
        pass
    try:
        out += list(owner.descendants(control_type="Window"))
    except Exception:
        pass
    return out


def handles(owner: Any) -> set[int]:
    """지금 **보이는** 창 핸들. 숨은 창은 넣지 않는다 — 미리 만들어 숨겨 둔 안내 창이 '전부터 있던 창'으로 빠지지 않게."""
    out = set()
    for w in _top_and_owned(owner):
        try:
            if not w.is_visible():
                continue
            out.add(int(w.handle))
        except Exception:
            continue
    return out


def wait_new_window(owner: Any, before: set[int], timeout: float = 8.0) -> Any:
    """누르기 전에 없던 창(보이는 것). 기한 안에 없으면 None."""
    def new_one():
        for w in _top_and_owned(owner):
            try:
                h = int(w.handle)
                if h and h not in before and w.is_visible():
                    return w
            except Exception:
                continue
        return None

    try:   # 창이 뜨는 순간 돌려준다
        return wait_until(new_one, timeout=timeout, description="새 창")
    except TimeoutExpiredError:
        return None


def describe(win: Any) -> dict:
    """창 모양 기록 — 제목·클래스·버튼·입력칸(aid 포함). 모양이 가정과 다를 때 고칠 근거."""
    info: dict[str, Any] = {}
    try:
        info["title"] = win.window_text() or ""
        info["class"] = win.element_info.class_name or ""
    except Exception as exc:
        info["error"] = f"{type(exc).__name__}"
    for kind in ("Button", "Edit", "ComboBox", "Tree", "List", "Text"):
        try:
            info[kind] = [f"{(d.window_text() or '').strip()[:30]}#{d.element_info.automation_id or ''}"
                          for d in win.descendants(control_type=kind)][:25]
        except Exception:
            info[kind] = []
    return info


def texts(win: Any) -> str:
    try:
        return " ".join(t for t in ((x.window_text() or "").strip() for x in win.descendants(control_type="Text")) if t)
    except Exception:
        return ""


def _by_aid(win: Any, aid: str, control_type: str) -> Any:
    try:
        for d in win.descendants(control_type=control_type):
            if (d.element_info.automation_id or "") == aid and d.is_visible():
                return d
    except Exception:
        pass
    return None


def is_open_dialog(win: Any) -> bool:
    """표준 '열기' 창인가 — 파일 이름 칸(1148)과 [취소](2)가 있다."""
    return _by_aid(win, NAME_EDIT_AID, "Edit") is not None or _by_aid(win, NAME_EDIT_AID, "ComboBox") is not None


def choose(win: Any, path: str, timeout: float = 5.0) -> dict:
    """열기 창 파일 이름 칸에 전체 경로를 넣고 [열기]. 반환 {ok, closed, note}.

    칸을 못 찾으면 넣지 않는다(모양 기록 + 취소는 호출자가)."""
    edit = _by_aid(win, NAME_EDIT_AID, "Edit")
    if edit is None:
        combo = _by_aid(win, NAME_EDIT_AID, "ComboBox")
        try:
            edit = combo.descendants(control_type="Edit")[0] if combo is not None else None
        except Exception:
            edit = None
    if edit is None:
        return {"ok": False, "closed": False, "note": "파일 이름 칸(1148)이 없음 — 표준 열기 창이 아님"}
    try:
        edit.set_edit_text(path)
    except Exception as exc:
        return {"ok": False, "closed": False, "note": f"경로 넣기 실패 {type(exc).__name__}"}
    btn = _by_aid(win, OPEN_AID, "Button")
    if btn is None:
        return {"ok": False, "closed": False, "note": "[열기](1) 버튼이 없음"}
    try:
        btn.invoke()
    except Exception as exc:
        return {"ok": False, "closed": False, "note": f"[열기] 실패 {type(exc).__name__}"}
    closed = wait_window_gone(win, timeout, description="파일 고르기 창 닫힘")
    return {"ok": closed, "closed": closed, "note": "" if closed else "[열기] 뒤에도 창이 남음(오류 안내?)"}


def choose_by_keys(win: Any, path: str, timeout: float = 8.0) -> dict:
    """사람처럼 **키보드로**: 파일 이름 칸에 전체 경로 → 칸에 포커스 → Enter. 반환 {ok, closed, note, steps, how}.
    ★ 11/12: [열기]를 UIA invoke 로 누르면 큰 파일이 LOADING 에서 안 끝났다(사람이 경로를 쳐서 Enter 하면 안내가 바로 뜸)."""
    from pywinauto.keyboard import send_keys

    t0 = time.monotonic()
    steps: list[str] = []

    def step(msg: str) -> None:
        line = f"{time.monotonic() - t0:5.1f}초 {msg}"
        steps.append(line)
        log.info("[파일 고르기] %s", line)

    edit = _by_aid(win, NAME_EDIT_AID, "Edit")
    if edit is None:
        combo = _by_aid(win, NAME_EDIT_AID, "ComboBox")
        try:
            edit = combo.descendants(control_type="Edit")[0] if combo is not None else None
        except Exception:
            edit = None
    if edit is None:
        step("끝 — 파일 이름 칸(1148)이 없음")
        return {"ok": False, "closed": False, "note": "파일 이름 칸(1148)이 없음 — 표준 열기 창이 아님", "steps": steps, "how": "키보드"}
    try:
        edit.set_edit_text(path)
        step(f"이름 칸에 '{path}'")
        edit.set_focus()
        send_keys("{ENTER}")
        step("Enter 보냄 — 창 닫힘 기다림")
    except Exception as exc:
        step(f"끝 — 키 보내기 실패 {type(exc).__name__}")
        return {"ok": False, "closed": False, "note": f"키 보내기 실패 {type(exc).__name__}", "steps": steps, "how": "키보드"}
    closed = wait_window_gone(win, timeout, description="파일 고르기 창 닫힘")
    step("끝 — 닫힘" if closed else "끝 — Enter 뒤에도 창이 남음")
    return {"ok": closed, "closed": closed, "note": "" if closed else "Enter 뒤에도 창이 남음(오류 안내?)", "steps": steps,
            "how": "키보드"}


def _find_virtual_item(win: Any, names: tuple[str, ...]) -> Any:
    """열기 창 목록(List)들의 ItemContainer 로 이름이 names 중 하나인 줄을 찾아 Realize → 감싼 요소. 없으면 None."""
    try:
        from pywinauto.controls.uiawrapper import UIAWrapper
        from pywinauto.uia_defines import IUIA, get_elem_interface
        from pywinauto.uia_element_info import UIAElementInfo
    except Exception:
        return None
    name_prop = IUIA().UIA_dll.UIA_NamePropertyId
    try:
        lists = list(win.descendants(control_type="List"))
    except Exception:
        return None
    for lst in lists:
        try:
            ic = get_elem_interface(lst.element_info.element, "ItemContainer")
        except Exception:
            continue
        for nm in names:
            try:
                el = ic.FindItemByProperty(None, name_prop, nm)
                if not el:
                    continue
                try:
                    get_elem_interface(el, "VirtualizedItem").Realize()
                except Exception:
                    pass   # 이미 보이는 줄이면 Realize 가 없다
                return UIAWrapper(UIAElementInfo(el))
            except Exception:
                continue
    return None


def choose_in_list(win: Any, path: str, timeout: float = 10.0) -> dict:
    r"""사람처럼 고른다(11/12 — 경로를 통째로 넣으면 큰 파일이 LOADING 에서 안 끝나고, 손으로 고르면 안내가 바로 떴다):
    ① 파일 이름 칸에 **폴더**만 넣고 [열기] → 창이 그 폴더로 이동 ② 목록에서 그 파일 줄을 select ③ 이름 칸이 그 파일로
    바뀌었나 ④ [열기] → 창 닫힘. 단계마다 걸린 초를 steps 에 남기고 로그로도 쓴다. 반환 {ok, closed, note, steps}."""
    folder, _, name = path.rstrip("\\").rpartition("\\")
    stem = name.rsplit(".", 1)[0]
    t0 = time.monotonic()
    steps: list[str] = []

    def step(msg: str) -> None:
        line = f"{time.monotonic() - t0:5.1f}초 {msg}"
        steps.append(line)
        log.info("[파일 고르기] %s", line)

    def out(ok: bool, closed: bool, note: str) -> dict:
        step(f"끝 — {note or '닫힘'}")
        return {"ok": ok, "closed": closed, "note": note, "steps": steps, "how": "목록에서 고름"}

    edit = _by_aid(win, NAME_EDIT_AID, "Edit")
    if edit is None:
        combo = _by_aid(win, NAME_EDIT_AID, "ComboBox")
        try:
            edit = combo.descendants(control_type="Edit")[0] if combo is not None else None
        except Exception:
            edit = None
    btn = _by_aid(win, OPEN_AID, "Button")
    if edit is None or btn is None:
        return out(False, False, "파일 이름 칸(1148)·[열기](1)가 없음 — 표준 열기 창이 아님")
    step(f"열기 창 확인 — 폴더 '{folder}' 로 이동")
    try:
        edit.set_edit_text(folder)
        btn.invoke()
    except Exception as exc:
        return out(False, False, f"폴더 이동 실패 {type(exc).__name__}")

    def item():
        try:
            for it in win.descendants(control_type="ListItem"):
                n = (it.window_text() or "").strip()
                if n.lower() in (name.lower(), stem.lower()):
                    return it
        except Exception:
            pass
        # ★ 11/12 145723: 폴더(38개)에서 10초 동안 못 찾음 — 목록은 **화면에 보이는 줄만** 트리에 있다(가상화).
        #   목록의 ItemContainer 로 이름을 찾아 Realize(보이게) 한다 — 스크롤·마우스 없이
        return _find_virtual_item(win, (name, stem))
    try:
        it = wait_until(item, timeout=timeout, poll=0.5, description=f"열기 창 목록에 '{name}'")
    except TimeoutExpiredError:
        seen: list[str] = []
        try:
            seen = [(x.window_text() or "")[:30] for x in win.descendants(control_type="ListItem")][:15]
        except Exception:
            pass
        try:
            title = win.window_text() or ""
        except Exception:
            title = "?"
        step(f"못 찾음 — 창 제목 {title!r} · 이름 칸 {(edit.window_text() or '')[:40]!r} · 보인 줄 {len(seen)}개 {seen}")
        return out(False, False, f"폴더로 옮긴 뒤 목록에 '{name}' 이 안 보임")
    step(f"목록에서 '{it.window_text()}' 찾음 — 고름")
    try:
        it.select()
    except Exception as exc:
        return out(False, False, f"줄 고르기 실패 {type(exc).__name__}")

    def name_filled():
        try:
            v = (edit.window_text() or edit.get_value() or "").strip().strip('"')
        except Exception:
            v = ""
        return v if v.lower() in (name.lower(), stem.lower()) else None
    try:
        got = wait_until(name_filled, timeout=5.0, poll=0.2, description="파일 이름 칸이 고른 파일로")
        step(f"이름 칸 '{got}'")
    except TimeoutExpiredError:
        step("이름 칸이 고른 파일로 안 바뀜 — 그래도 [열기]")
    try:
        btn.invoke()
    except Exception as exc:
        return out(False, False, f"[열기] 실패 {type(exc).__name__}")
    step("[열기] 누름 — 창 닫힘 기다림")
    closed = wait_window_gone(win, timeout, description="파일 고르기 창 닫힘")
    return out(closed, closed, "" if closed else "[열기] 뒤에도 창이 남음(오류 안내?)")


def cancel(win: Any) -> bool:
    """[취소](aid 2 또는 이름 '취소') → 제목줄 닫기. 닫혔는지로 판정."""
    btn = _by_aid(win, CANCEL_AID, "Button")
    if btn is None:
        try:
            btn = next(b for b in win.descendants(control_type="Button")
                       if (b.window_text() or "").strip().startswith(("취소", "Cancel")))
        except Exception:
            btn = None
    # ★ 11/09 130407: '폴더 찾아보기' [취소] invoke 가 안 먹어 창이 남았고, 그 뒤 신청 창도 못 닫혔다 — [확인]처럼 BM_CLICK 으로도,
    #   그래도 남으면 제목줄 닫기
    if btn is not None and _press(btn) and wait_window_gone(win, 3.0, description="파일 고르기 창 닫힘"):
        return True
    try:
        win.iface_window.Close()
    except Exception as exc:
        log.warning("파일 고르기 창 취소 실패: %s", exc)
    return wait_window_gone(win, 3.0, description="파일 고르기 창 닫힘(제목줄)")


#: 마지막 confirm_popups 에서 닫은 안내 창 핸들(순서대로) — 같은 핸들이 두 번이면 '같은 창을 다시 띄움'
LAST_POPUP_HANDLES: list[int] = []
#: 같은 순서로, 부른 때부터 몇 초 뒤에 그 안내를 봤는지
LAST_POPUP_TIMES: list[float] = []
#: 같은 순서로, 닫을 때 쓴 방법(invoke / 제목줄 닫기 / ESC)
LAST_POPUP_METHODS: list[str] = []


def _close_popup(w: Any, ok: Any, tries: int) -> str:
    """같은 창을 몇 번째 닫는지(tries)에 따라 방법을 바꾼다. 쓴 방법 이름."""
    if tries == 0:
        try:
            ok.invoke()
            return "invoke"
        except Exception:
            pass
    if tries <= 1:
        try:
            w.iface_window.Close()
            return "제목줄 닫기"
        except Exception:
            pass
    try:
        log.warning("안내 창이 버튼·제목줄로 안 닫혀 ESC 로 닫습니다(마지막 수단).")
        w.set_focus()
        w.type_keys("{ESC}", set_foreground=False)
        return "ESC"
    except Exception:
        return "실패"


def confirm_popups(owner: Any, before: set[int], timeout: float = 2.0, quiet: float = 1.2,
                   title_hint: str = "") -> list[str]:
    """누른 뒤 뜬 안내([확인] 버튼이 있는 새 창)를 읽고 [확인]으로 닫는다. 문구 목록([] 없음).

    ★ 10/21 실측: 다른 드라이브 파일을 넣으면 '동일한 드라이브' 안내가 **한 번 더(늦게)** 떴다 — 하나 닫고 바로
      멈췄더니 둘째가 3단계까지 남았다(사용자 목격). 그래서 마지막 안내를 닫은 뒤에도 quiet 초 동안 새 안내가
      없을 때까지 본다(전체 기한 timeout + quiet).
    신청 창 자신(NextBtn·CancelBtn 이 있는 창)은 건드리지 않는다."""
    msgs: list[str] = []
    start = time.monotonic()
    LAST_POPUP_HANDLES.clear()
    LAST_POPUP_TIMES.clear()
    LAST_POPUP_METHODS.clear()

    def close_one():
        """보이는 안내 하나를 찾아 닫으면 True. 없으면 False(아직)."""
        for w in _top_and_owned(owner):
            try:
                h = int(w.handle)
                # ★ '이미 닫은 핸들'로 거르지 않는다 — 같은 창을 숨겼다 다시 띄우는 안내가 있다(10/21: 같은 핸들로 9번).
                if h in before or not w.is_visible():
                    continue
                if title_hint and title_hint not in (w.window_text() or ""):
                    continue   # 끝정리처럼 넓게 훑을 땐 그 제품 창 제목만(다른 프로그램 창의 [확인]은 안 누름)
                buttons = list(w.descendants(control_type="Button"))
                ids = {str(b.element_info.automation_id or "") for b in buttons}
                if ui_id("change_dialog_ids.next_btn") in ids or ui_id("change_dialog_ids.cancel_btn") in ids or ui_id("folder_policy_window_ids.file_add_btn") in ids:
                    continue
                ok = next((b for b in buttons if (b.window_text() or "").strip().startswith(("확인", "OK", "예"))), None)
                if ok is None:
                    continue
                tries = LAST_POPUP_HANDLES.count(h)
                LAST_POPUP_HANDLES.append(h)
                LAST_POPUP_TIMES.append(round(time.monotonic() - start, 1))
                msgs.append(texts(w) or (w.window_text() or ""))
                LAST_POPUP_METHODS.append(_close_popup(w, ok, tries))
                if not wait_window_gone(w, 3.0, description="안내 창 닫힘"):
                    msgs[-1] += " (안 닫힘)"   # 남은 안내가 다음 동작을 막는다 — 기록에 드러나게
                return True
            except Exception:
                continue
        return False

    # 첫 안내 — 뜨는 순간 닫는다(timeout 안에 안 뜨면 없음). 그 뒤엔 quiet 초 동안 **또 뜨는지** 본다
    # (10/21: '동일한 드라이브' 안내가 늦게 다시 떴다). 새로 뜨면 그 순간 닫고 다시 quiet 를 센다.
    wait = timeout
    for _ in range(12):   # 안내가 끝없이 다시 뜨면 멈춘다
        try:
            wait_until(close_one, timeout=wait, poll=0.15, description="안내 창")
        except TimeoutExpiredError:
            break
        wait = quiet
    return msgs


# --- 폴더 찾아보기(트리) -------------------------------------------------------------
#: 10/21 실측(외부DRM [폴더 추가]): 제목 '폴더 찾아보기' #32770, 트리 aid 100('반출할 폴더를 지정하기 바랍니다.'),
#: [확인] aid 1 · [취소] aid 2 · [새 폴더 만들기] 14150. 파일 이름 칸이 없다 → 트리를 펼쳐 고른다(expand·select, 마우스 아님).
TREE_AID = "100"


def is_folder_browser(win: Any) -> bool:
    """'폴더 찾아보기' — 트리(100)가 있고 **파일 이름 칸(1148)이 없다**(열기 창도 왼쪽에 탐색 트리가 있다)."""
    return _by_aid(win, TREE_AID, "Tree") is not None and not is_open_dialog(win)


def _press(btn: Any) -> str:
    """Win32 버튼 누르기 — UIA invoke, 안 되면 BM_CLICK 메시지(커서 안 움직임). 쓴 방법('' 실패).

    10/21: '폴더 찾아보기' [확인] invoke 가 COMError 를 냈다(창은 그대로)."""
    try:
        btn.invoke()
        return "invoke"
    except Exception as exc:
        log.info("[확인] invoke 실패(%s) — BM_CLICK 으로", type(exc).__name__)
    try:
        import ctypes

        h = int(btn.handle or 0)
        if h:
            ctypes.windll.user32.PostMessageW(h, 0x00F5, 0, 0)   # BM_CLICK
            return "BM_CLICK"
    except Exception:
        pass
    return ""


def _children(item: Any, timeout: float = 3.0) -> list[Any]:
    """트리 항목을 펼치고 자식이 붙을 때까지 본다(늦게 채워진다)."""
    try:
        item.expand()
    except Exception:
        pass
    def kids():
        return [c for c in item.children() if c.element_info.control_type == "TreeItem"]

    try:   # 자식이 붙는 순간 돌려준다
        return wait_until(kids, timeout=timeout, description="트리 항목 펼침")
    except TimeoutExpiredError:
        return []


def choose_folder(win: Any, path: str, timeout: float = 5.0, *, child_timeout: float = 3.0, child_wait: float = 15.0) -> dict:
    r"""'폴더 찾아보기' 트리에서 path(예 W:\품질보증팀\폴더)를 찾아 고르고 [확인]. 반환 {ok, closed, note, walked}.

    드라이브는 '(W:)' 가 이름에 든 항목 — 맨 위 항목들 → 그 밑 'PC'·'컴퓨터' 항목까지만 펼쳐 찾는다
    (네트워크·라이브러리까지 펼치면 오래 걸린다)."""
    tree = _by_aid(win, TREE_AID, "Tree")
    if tree is None:
        return {"ok": False, "closed": False, "note": "트리(100)가 없음"}
    drive, _, rest = path.partition(":")
    tag = f"({drive.upper()}:)"
    walked: list[str] = []
    seen: list[list[str]] = []   # 단계마다 보인 항목 이름(못 찾았을 때 무엇이 있었나 — 10/22 업로드 '내 PC' 아래 C: 못 찾음)
    try:
        level = [c for c in tree.children() if c.element_info.control_type == "TreeItem"]
    except Exception:
        level = []
    node = None
    for depth in range(3):
        seen.append([(n.window_text() or "")[:30] for n in level][:20])
        node = next((n for n in level if tag in (n.window_text() or "")), None)
        if node is not None:
            break
        nxt: list[Any] = []
        for n in level:
            name = n.window_text() or ""
            if depth == 0 or "PC" in name or "컴퓨터" in name:
                walked.append(name[:20])
                nxt += _children(n, timeout=child_timeout)
        level = nxt
    if node is None:
        return {"ok": False, "closed": False, "note": f"드라이브 {tag} 를 트리에서 못 찾음", "walked": walked, "seen": seen}
    for part in [p for p in rest.strip("\\").split("\\") if p]:
        # ★ 11/09 130407: 테스트가 방금 만든 폴더 아래를 펼치니 자식이 [] 였다(트리가 늦게 채움) — 3초 안에 '아무 자식'이 아니라
        #   **그 이름**이 나올 때까지, 안 나오면 그 항목을 골라(고르면 다시 읽는다) 접었다 펼쳐 본다(최대 child_wait 초)
        tries: list[list[str]] = []

        def found(node=node, part=part):
            kids = _children(node, timeout=1.0)
            tries.append([(k.window_text() or "")[:30] for k in kids][:10])
            hit_ = next((k for k in kids if (k.window_text() or "").strip().lower() == part.lower()), None)
            if hit_ is None:
                for act in ("select", "collapse"):
                    try:
                        getattr(node, act)()
                    except Exception:
                        pass
            return hit_
        try:
            hit = wait_until(found, timeout=child_wait, poll=0.5, description=f"폴더 찾아보기 트리에 '{part}'")
        except TimeoutExpiredError:
            hit = None
        if hit is None:
            # ★ 11/09 164815: 다시 연 창에서도 방금 만든 폴더 아래가 [] — 트리를 펼쳐 찾지 말고 이 창(SHBrowseForFolder)의
            #   'BFFM_SETSELECTION'(경로로 고르기 메시지)으로 고른 뒤, 고른 줄 이름이 맞는지 확인해 [확인]
            note = f"'{part}' 없음 — 자식 {tries[-1] if tries else []}({len(tries)}번 봄)"
            by_path = select_by_path(win, path)
            if not by_path.get("ok"):
                return {"ok": False, "closed": False, "note": note, "walked": walked, "by_path": by_path}
            return _press_ok(win, walked, timeout, picked=True, extra={"tree_note": note, "by_path": by_path})
        node = hit
    try:
        node.select()
    except Exception as exc:
        return {"ok": False, "closed": False, "note": f"고르기 실패 {type(exc).__name__}", "walked": walked}
    try:
        picked = bool(node.is_selected())
    except Exception:
        picked = None
    return _press_ok(win, walked, timeout, picked=picked)


BFFM_SETSELECTIONW = 0x0400 + 103   # WM_USER + 103 — shlobj.h


def select_by_path(win: Any, path: str, timeout: float = 5.0) -> dict:
    """'폴더 찾아보기'(SHBrowseForFolder) 창에 BFFM_SETSELECTIONW(경로 글자)를 보내 그 폴더를 고른다 — 마우스·키 아님.
    경로 글자는 **그 창 프로세스 메모리**에 써서 넘긴다(다른 프로세스 창이라). 고른 뒤 트리에서 선택된 줄 이름 = 경로 끝 이름인지 확인.
    {ok, selected, error?}."""
    import ctypes
    from ctypes import wintypes

    leaf = path.rstrip("\\").split("\\")[-1]
    hwnd = int(getattr(win, "handle", 0) or 0)
    if not hwnd:
        return {"ok": False, "error": "창 핸들 없음"}
    k32, u32 = ctypes.windll.kernel32, ctypes.windll.user32
    k32.OpenProcess.restype = wintypes.HANDLE
    k32.VirtualAllocEx.restype = ctypes.c_void_p
    k32.VirtualAllocEx.argtypes = [wintypes.HANDLE, ctypes.c_void_p, ctypes.c_size_t, wintypes.DWORD, wintypes.DWORD]
    k32.WriteProcessMemory.argtypes = [wintypes.HANDLE, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t, ctypes.c_void_p]
    k32.VirtualFreeEx.argtypes = [wintypes.HANDLE, ctypes.c_void_p, ctypes.c_size_t, wintypes.DWORD]
    u32.SendMessageTimeoutW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, ctypes.c_void_p, wintypes.UINT,
                                        wintypes.UINT, ctypes.POINTER(ctypes.c_size_t)]
    pid = wintypes.DWORD()
    u32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    proc = k32.OpenProcess(0x0008 | 0x0010 | 0x0020, False, pid.value)   # VM_OPERATION | VM_READ | VM_WRITE
    if not proc:
        return {"ok": False, "error": f"프로세스 열기 실패(pid {pid.value}, 오류 {k32.GetLastError()})"}
    data = ctypes.create_unicode_buffer(path)
    size = ctypes.sizeof(data)
    addr = None
    try:
        addr = k32.VirtualAllocEx(proc, None, size, 0x3000, 0x04)   # MEM_COMMIT|MEM_RESERVE, PAGE_READWRITE
        if not addr:
            return {"ok": False, "error": f"메모리 할당 실패(오류 {k32.GetLastError()})"}
        if not k32.WriteProcessMemory(proc, addr, ctypes.addressof(data), size, None):
            return {"ok": False, "error": f"경로 쓰기 실패(오류 {k32.GetLastError()})"}
        res = ctypes.c_size_t()
        sent = u32.SendMessageTimeoutW(hwnd, BFFM_SETSELECTIONW, 1, addr, 0x0002, int(timeout * 1000), ctypes.byref(res))
        if not sent:
            return {"ok": False, "error": f"메시지 보내기 실패/시간 초과(오류 {k32.GetLastError()})"}
    finally:
        if addr:
            k32.VirtualFreeEx(proc, addr, 0, 0x8000)   # MEM_RELEASE
        k32.CloseHandle(proc)

    def selected() -> str | None:
        tree = _by_aid(win, TREE_AID, "Tree")
        if tree is None:
            return None
        for it in tree.descendants(control_type="TreeItem"):
            try:
                if it.is_selected():
                    name = (it.window_text() or "").strip()
                    return name if name.lower() == leaf.lower() else None
            except Exception:
                continue
        return None
    try:
        got = wait_until(selected, timeout=timeout, poll=0.3, description=f"폴더 찾아보기에서 '{leaf}' 골라짐")
    except TimeoutExpiredError:
        got = None
    return {"ok": bool(got), "selected": got or "", "leaf": leaf}


def _press_ok(win: Any, walked: list, timeout: float, *, picked: Any, extra: dict | None = None) -> dict:
    """폴더를 고른 뒤 [확인](1) — 켜지길 잠깐 기다렸다 누르고 창이 닫혔는지."""
    extra = extra or {}
    btn = _by_aid(win, OPEN_AID, "Button")
    if btn is None:
        return {"ok": False, "closed": False, "note": "[확인](1) 없음", "walked": walked, **extra}
    try:   # 고르면 [확인]이 켜질 수 있다 — 켜지는 순간 넘어간다
        wait_until(btn.is_enabled, timeout=2.0, description="[확인] 켜짐")
    except TimeoutExpiredError:
        pass
    state = {"picked": picked, "ok_enabled": bool(btn.is_enabled()), **extra}
    how = _press(btn)
    if not how:
        return {"ok": False, "closed": False, "note": "[확인]을 못 누름", "walked": walked, **state}
    closed = wait_window_gone(win, timeout, description="폴더 찾아보기 창 닫힘")
    return {"ok": closed, "closed": closed, "note": "" if closed else "[확인] 뒤에도 창이 남음", "walked": walked,
            "pressed": how, **state}
