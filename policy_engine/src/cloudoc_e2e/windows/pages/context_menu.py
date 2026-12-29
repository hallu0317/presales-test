"""컨텍스트 메뉴(우클릭 메뉴) Page Object.

Cloudoc 탐색기의 우클릭 메뉴는 UIA 에서 ControlType.MenuItem 으로 Name/AutomationId 와
함께 노출된다. 따라서 메뉴 항목은 전부 요소 단위로 다루고, 좌표나 항목 순서에 의존하지 않는다.
실제 Name/AutomationId 값은 config/locators/cloudoc_windows.yaml 에만 둔다.

메뉴 항목을 지정하는 방법은 두 가지다.

    menu.click_action("export_request")   # 권장. 식별 정보는 전부 YAML 에 있다.
    menu.click_menu("반출 신청")           # 표시 이름. 니모닉/말줄임은 엔진이 흡수한다.

AutomationId 는 어느 쪽에도 코드로 등장하지 않는다.

컨텍스트 메뉴는 앱 창 안이 아니라 데스크톱 최상위 팝업으로 뜨는 경우가 많아
로케이터에 scope: desktop 후보를 함께 둔다.
"""

from __future__ import annotations

from dataclasses import dataclass

from ...config import Settings
from ...core.errors import ElementNotFoundError, ElementStateError
from ...core.logging_setup import get_logger
from ...core.text import normalize_ui_text
from ..uia_driver import UiaDriver
from .base import UiaPage

#: 논리 액션 키의 로케이터 접두사
ACTIONS_PREFIX = "context_menu.actions"

log = get_logger("ContextMenu")


@dataclass(frozen=True)
class MenuItemInfo:
    """리포트에 남기는 메뉴 항목 정보."""

    name: str
    automation_id: str
    enabled: bool

    def to_dict(self) -> dict[str, object]:
        return {"name": self.name, "automation_id": self.automation_id, "enabled": self.enabled}


class ContextMenu(UiaPage):
    locator_prefix = "context_menu"

    # --- 생성 --------------------------------------------------------------
    @classmethod
    def wait_open(cls, driver: UiaDriver, settings: Settings, timeout: float | None = None) -> "ContextMenu":
        """메뉴가 열릴 때까지 기다린다. 항목이 1개 이상 보일 때를 '열림'으로 본다."""
        timeout = driver.timeouts.menu if timeout is None else timeout
        try:
            return driver.wait_for(
                lambda: cls.find_open(driver, settings),
                timeout=timeout,
                description="컨텍스트 메뉴",
            )
        except Exception:
            # "메뉴가 안 떴다" 와 "떴는데 못 찾았다" 는 완전히 다른 문제다.
            # 실패 순간의 화면을 남겨 두 가지를 구분할 수 있게 한다.
            report = cls._diagnose_not_open(driver)
            log.error("컨텍스트 메뉴를 찾지 못했습니다.\n%s", report)
            if driver.diagnostics_sink is not None:
                try:
                    driver.diagnostics_sink("context_menu_not_found.txt", report)
                except Exception as exc:
                    log.debug("메뉴 진단 저장 실패: %s", exc)
            raise

    @staticmethod
    def _diagnose_not_open(driver: UiaDriver) -> str:
        """탐지 실패 시점의 화면 상태."""
        lines = [
            "=" * 72,
            "[컨텍스트 메뉴 탐지 실패]",
            "",
            "-- 현재 최상위 창 --",
            driver.dump_desktop_windows(),
            "",
            "-- 로케이터 후보별 매칭 수 --",
        ]
        for key in ("context_menu.menu", "context_menu.item_any"):
            try:
                locator_set = driver.locators.get(key)
            except Exception as exc:
                lines.append(f"  {key}: 로케이터 오류 {exc}")
                continue
            for step in locator_set.steps():
                found = driver._search_step(step, root=None, visible_only=True)
                lines.append(f"  {step.describe()} -> {len(found)}개")
                for element in found[:5]:
                    lines.append(
                        f"      {element.control_type} name={element.name!r} "
                        f"class_name={element.class_name!r}"
                    )
        lines.append("=" * 72)
        return "\n".join(lines)

    @classmethod
    def find_open(cls, driver: UiaDriver, settings: Settings) -> "ContextMenu | None":
        """지금 열려 있는 컨텍스트 메뉴를 찾는다. 없으면 None."""
        for root in driver.find_all("context_menu.menu", timeout=0.0):
            items = driver.find_all("context_menu.item_any", root=root, visible_only=False)
            if items:
                return cls(driver, settings, root)
        return None

    # --- 조회 --------------------------------------------------------------
    def items(self) -> list[MenuItemInfo]:
        elements = self.find_all("item_any", visible_only=False)
        return [
            MenuItemInfo(name=e.name, automation_id=e.automation_id, enabled=e.is_enabled())
            for e in elements
        ]

    def item_names(self) -> list[str]:
        """실제 Name 그대로. 예: ['열기(O)', '반출 신청(X)...']"""
        return [item.name for item in self.items() if item.name]

    def has_item(self, name: str) -> bool:
        """표시 이름으로 존재 확인. 니모닉/말줄임 차이는 무시한다."""
        wanted = normalize_ui_text(name)
        return any(normalize_ui_text(item.name) == wanted for item in self.items())

    def has_action(self, action: str) -> bool:
        """논리 액션 키로 존재 확인."""
        return self.driver.find_optional(f"{ACTIONS_PREFIX}.{action}", root=self.root) is not None

    # --- 동작 --------------------------------------------------------------
    def click_action(self, action: str, *, wait_closed: bool = True) -> MenuItemInfo:
        """논리 액션 키로 메뉴 항목을 실행한다(권장).

        식별 정보(AutomationId/Name)는 `context_menu.actions.<action>` 에만 있다.

        Args:
            action: 로케이터 YAML 의 액션 키. 예) "export_request"
        """
        key = f"{ACTIONS_PREFIX}.{action}"
        element = self.driver.find_optional(key, root=self.root, timeout=self.driver.timeouts.menu)
        if element is None:
            # 진단 리포트를 남기며 실패시킨다(시도한 단계 + 실제 메뉴 항목 목록 포함).
            self.driver.find(key, root=self.root, timeout=self.driver.timeouts.menu)
        return self._invoke(element, label=action, wait_closed=wait_closed)

    def click_menu(self, name: str, *, wait_closed: bool = True) -> MenuItemInfo:
        """표시 이름으로 메뉴 항목을 실행한다.

        "반출 신청" 으로 실제 Name "반출 신청(X)..." 를 찾는다.
        """
        element = self.find_optional("item", name=name, timeout=self.driver.timeouts.menu)
        if element is None:
            raise ElementNotFoundError(
                f"컨텍스트 메뉴에 '{name}' 항목이 없습니다. 현재 항목: {self.item_names()}",
                timeout=self.driver.timeouts.menu,
            )
        return self._invoke(element, label=name, wait_closed=wait_closed)

    def _invoke(self, element, label: str, wait_closed: bool) -> MenuItemInfo:
        if not element.is_enabled():
            raise ElementStateError(f"메뉴 항목 '{label}' 이(가) 비활성 상태입니다.")
        info = MenuItemInfo(name=element.name, automation_id=element.automation_id, enabled=True)
        method = element.invoke()
        self.log.info(
            "메뉴 실행: %s -> name=%r automation_id=%r (%s)",
            label,
            info.name,
            info.automation_id,
            method,
        )
        if wait_closed and not self._wait_closed():
            # '메뉴가 닫혔는가' 는 검증 대상이 아니다. 검증은 다음 단계
            # (반출 신청 창이 떴는가)가 한다. 부수적 확인이 테스트를
            # 깨뜨리면 실패 원인을 오해하게 된다.
            self.log.warning(
                "메뉴 실행 후 메뉴가 닫힌 것을 확인하지 못했습니다(%s). 다음 단계로 진행합니다.",
                label,
            )
        return info

    def close(self) -> None:
        """ESC 로 메뉴를 닫는다."""
        if not self.is_open():
            return
        self.root.send_keys("{ESC}", focus=False)
        if not self._wait_closed():
            self.log.warning("컨텍스트 메뉴가 닫히지 않았습니다.")

    def _wait_closed(self) -> bool:
        """메뉴가 닫혔는지 확인한다.

        `self.root`(팝업 창) 상태로 판정하면 안 된다. `#32768` 팝업은 닫혀도
        파괴되지 않고 숨겨질 뿐이라 핸들이 계속 살아 있다(실측: 느린 순간에
        5초를 넘겨 테스트가 실패했다). 다이얼로그와 같은 방식으로,
        **다시 찾아서 없으면 닫힌 것**으로 본다.

        Returns:
            닫혔는지 여부. 못 닫혔어도 예외를 던지지 않는다.
        """
        try:
            self.driver.wait_for(
                lambda: ContextMenu.find_open(self.driver, self.settings) is None,
                timeout=self.driver.timeouts.action,
                description="컨텍스트 메뉴 닫힘",
            )
            return True
        except Exception:
            return False
