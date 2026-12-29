"""UIA 요소 래퍼.

pywinauto 의 `UIAWrapper` 를 감싸서 Page Object 가 pywinauto API 에 직접
의존하지 않게 한다. 여기서 제공하는 동작은 전부 UI Automation 패턴 기반이며,
좌표 클릭이나 화면 이미지 비교는 제공하지 않는다.
"""

from __future__ import annotations

from typing import Any, Iterable

from ..core.errors import ActionFailedError, ElementStateError
from ..core.logging_setup import get_logger
from .screen_lock import ScreenLocked

log = get_logger("uia.element")

#: WM_CONTEXTMENU. lParam=-1 이면 "키보드 호출 = 현재 선택 항목 대상".
WM_CONTEXTMENU = 0x007B


class UiaElement:
    """단일 UIA 요소."""

    def __init__(self, wrapper: Any, description: str = ""):
        self._w = wrapper
        self.description = description or self._auto_description()

    # --- 식별 정보 ---------------------------------------------------------
    @property
    def raw(self) -> Any:
        """pywinauto 원본 래퍼. 예외적인 경우에만 사용한다."""
        return self._w

    @property
    def element_info(self) -> Any:
        return self._w.element_info

    @property
    def name(self) -> str:
        try:
            return self._w.window_text() or ""
        except Exception:
            return ""

    @property
    def automation_id(self) -> str:
        return str(getattr(self.element_info, "automation_id", "") or "")

    @property
    def control_type(self) -> str:
        return str(getattr(self.element_info, "control_type", "") or "")

    @property
    def class_name(self) -> str:
        try:
            return self._w.class_name() or ""
        except Exception:
            return ""

    @property
    def runtime_id(self) -> str:
        return str(getattr(self.element_info, "runtime_id", "") or "")

    def identity(self) -> dict[str, str]:
        """리포트에 남길 요소 식별 정보."""
        return {
            "name": self.name,
            "automation_id": self.automation_id,
            "control_type": self.control_type,
            "class_name": self.class_name,
        }

    # --- 상태 --------------------------------------------------------------
    def is_enabled(self) -> bool:
        try:
            return bool(self._w.is_enabled())
        except Exception:
            return False

    def is_visible(self) -> bool:
        try:
            return bool(self._w.is_visible())
        except Exception:
            return False

    def exists(self) -> bool:
        """요소가 아직 살아 있는가.

        파괴된 UIA 요소가 캐시된 Name 을 그대로 돌려주는 경우가 있어
        창 핸들이 있으면 그것으로 먼저 판정한다.
        """
        try:
            handle = getattr(self.element_info, "handle", None)
        except Exception:
            return False
        if handle:
            try:
                import win32gui

                return bool(win32gui.IsWindow(handle))
            except Exception as exc:
                log.debug("창 핸들 확인 실패: %s", exc)
        try:
            self._w.element_info.name  # noqa: B018 - COM 접근으로 생존 여부 확인
            return True
        except Exception:
            return False

    def is_selected(self) -> bool:
        try:
            return bool(self._w.is_selected())
        except Exception:
            return False

    def value(self) -> str:
        """ValuePattern 값(없으면 Name)."""
        try:
            return str(self._w.iface_value.CurrentValue or "")
        except Exception:
            return self.name

    def toggle_state(self) -> int | None:
        try:
            return int(self._w.get_toggle_state())
        except Exception:
            return None

    # --- 동작(모두 UIA 패턴) ------------------------------------------------
    def _set_focus(self) -> None:
        """★ 11/19: 화면이 잠긴 채로 UIA SetFocus 를 부르면 **돌아오지 않는다**(11/18 181508 — 탐색기 목록 포커스에서 30분 멈춰
        멈춤 감시가 pytest 를 끝냄). 부르기 전에 잠김을 보고, 잠겼으면 ScreenLocked(= skip)로 그 테스트를 끝낸다."""
        from .screen_lock import ensure_unlocked
        ensure_unlocked(f"포커스 주기({self.description})")
        self._w.set_focus()

    def focus(self) -> "UiaElement":
        from .screen_lock import ensure_unlocked
        ensure_unlocked(f"포커스 주기({self.description})")
        try:
            self._w.set_focus()
        except Exception as exc:
            log.debug("set_focus 실패(%s): %s", self.description, exc)
        return self

    def post_context_menu(self) -> bool:
        """WM_CONTEXTMENU 를 보내 컨텍스트 메뉴를 요청한다.

        `lParam = -1` 은 "키보드로 호출됨" 을 뜻하며, 좌표가 아니라
        **현재 선택 항목**을 대상으로 메뉴를 열게 한다. Shift+F10 이
        내부적으로 하는 일과 같다.

        `{VK_APPS}` 키 전송과 달리 **전면 창이 아니어도 동작한다.**
        키 입력은 활성 창으로만 들어가기 때문에 창이 뒤에 있으면
        키 방식은 조용히 실패한다(실측: 간헐적 테스트 실패의 원인).

        좌표도 이미지도 쓰지 않는다.

        Returns:
            메시지를 보냈는지 여부. 메뉴가 실제로 열렸는지는 호출자가 확인한다.
        """
        handle = getattr(self.element_info, "handle", None)
        if not handle:
            return False
        try:
            import win32gui

            win32gui.PostMessage(handle, WM_CONTEXTMENU, handle, -1)
            return True
        except Exception as exc:
            log.debug("WM_CONTEXTMENU 전송 실패(%s): %s", self.description, exc)
            return False

    def activate(self) -> bool:
        """창을 실제로 **전면(foreground)** 으로 올린다.

        키 입력은 활성 창에만 들어간다. 그런데 UIA 의 SetFocus 는 포커스만 주고
        창을 앞으로 끌어오지는 못한다(실측: 다른 창이 닫힌 뒤 탐색기가 활성화되지
        않아 `{VK_APPS}` 가 다른 창으로 샜다).

        Windows 는 포그라운드 전환을 제한하므로 AttachThreadInput 으로
        입력 큐를 잠시 붙여서 전환한다. 좌표는 쓰지 않는다.

        Returns:
            전면 전환에 성공했는지 여부.
        """
        handle = getattr(self.element_info, "handle", None)
        if not handle:
            self.focus()
            return False
        try:
            import ctypes

            import win32con
            import win32gui
            import win32process

            if win32gui.IsIconic(handle):
                win32gui.ShowWindow(handle, win32con.SW_RESTORE)
            if win32gui.GetForegroundWindow() == handle:
                return True

            user32 = ctypes.windll.user32
            this_thread = ctypes.windll.kernel32.GetCurrentThreadId()
            foreground = win32gui.GetForegroundWindow()
            threads = set()
            if foreground:
                threads.add(win32process.GetWindowThreadProcessId(foreground)[0])
            threads.add(win32process.GetWindowThreadProcessId(handle)[0])
            threads.discard(this_thread)
            threads.discard(0)

            attached = [t for t in threads if user32.AttachThreadInput(this_thread, t, True)]
            try:
                win32gui.BringWindowToTop(handle)
                win32gui.SetForegroundWindow(handle)
            finally:
                for thread in attached:
                    user32.AttachThreadInput(this_thread, thread, False)
            return win32gui.GetForegroundWindow() == handle
        except Exception as exc:
            log.debug("전면 전환 실패(%s): %s", self.description, exc)
            self.focus()
            return False

    def invoke(self) -> str:
        """InvokePattern → SelectionItem → LegacyIAccessible → 키보드 순으로 실행.

        반환값은 실제로 성공한 방식의 이름이며 리포트에 남긴다.
        """
        if not self.is_enabled():
            raise ElementStateError(f"비활성 상태라 실행할 수 없습니다: {self.description}")
        return self._try_actions(
            [
                ("invoke_pattern", lambda: self._w.invoke()),
                ("selection_item_pattern", lambda: self._w.select()),
                ("legacy_default_action", lambda: self._w.iface_legacy_iaccessible.DoDefaultAction()),
                ("keyboard_enter", lambda: (self._set_focus(), self._send("{ENTER}"))),
            ]
        )

    def select(self) -> str:
        """SelectionItemPattern 으로 선택. 실패 시 Invoke/키보드로 폴백."""
        return self._try_actions(
            [
                ("selection_item_pattern", lambda: (self._set_focus(), self._w.select())),
                ("invoke_pattern", lambda: self._w.invoke()),
                ("legacy_select", lambda: self._w.iface_legacy_iaccessible.Select(3)),
                ("keyboard_space", lambda: (self._set_focus(), self._send("{SPACE}"))),
            ]
        )

    def expand(self) -> str:
        return self._try_actions(
            [
                ("expand_collapse_pattern", lambda: self._w.expand()),
                ("keyboard_alt_down", lambda: (self._set_focus(), self._send("%{DOWN}"))),
            ]
        )

    def set_text(self, text: str) -> str:
        method = self._try_actions(
            [
                ("value_pattern", lambda: self._w.iface_value.SetValue(text)),
                ("set_edit_text", lambda: self._w.set_edit_text(text)),
                ("keyboard_type", lambda: (self._set_focus(), self._send("^a{BACKSPACE}"), self._send_text(text))),
            ]
        )
        return method

    def send_keys(self, keys: str, *, focus: bool = True) -> None:
        """키 시퀀스 전송. 컨텍스트 메뉴 호출(`{VK_APPS}`) 등에 사용."""
        if focus:
            self.focus()
        self._send(keys)

    def scroll_into_view(self) -> bool:
        try:
            self._w.iface_scroll_item.ScrollIntoView()
            return True
        except Exception:
            return False

    def children(self) -> list["UiaElement"]:
        try:
            return [UiaElement(child) for child in self._w.children()]
        except Exception:
            return []

    def capture(self, path: str) -> str | None:
        """증적용 창 캡처. Pillow 가 없으면 건너뛴다(이미지 인식 용도 아님)."""
        try:
            image = self._w.capture_as_image()
            if image is None:
                return None
            image.save(path)
            return path
        except Exception as exc:
            log.debug("캡처 실패(%s): %s", self.description, exc)
            return None

    # --- 내부 --------------------------------------------------------------
    def _send(self, keys: str) -> None:
        from pywinauto.keyboard import send_keys

        send_keys(keys, pause=0.02)

    def _send_text(self, text: str) -> None:
        from pywinauto.keyboard import send_keys

        send_keys(text, with_spaces=True, with_tabs=False, with_newlines=False, pause=0.01)

    def _try_actions(self, actions: Iterable[tuple[str, Any]]) -> str:
        failures: list[str] = []
        for method_name, action in actions:
            try:
                action()
                log.debug("%s: %s 성공", self.description, method_name)
                return method_name
            except ScreenLocked:
                raise   # 잠긴 화면에서는 다음 방법도 다 같은 꼴 — 바로 끝낸다
            except Exception as exc:
                failures.append(f"{method_name}: {type(exc).__name__}: {exc}")
        raise ActionFailedError(
            f"지원되는 UIA 패턴으로 동작을 수행하지 못했습니다: {self.description}\n    "
            + "\n    ".join(failures)
        )

    def _auto_description(self) -> str:
        try:
            return f"{self.control_type}('{self.name}', auto_id='{self.automation_id}')"
        except Exception:
            return "<unknown element>"

    def __repr__(self) -> str:  # pragma: no cover
        return f"<UiaElement {self.description}>"
