"""Page Object 공통 베이스.

Page Object 는 "이 화면에서 무엇을 할 수 있는가" 만 노출한다.
로케이터 문자열과 대기 시간은 여기(와 YAML) 안에 가둬 두고, 테스트에는
select_file / click_menu / get_approvers 같은 업무 언어만 보이게 한다.
"""

from __future__ import annotations

from typing import Any

from ...config import Settings
from ...core.logging_setup import get_logger
from ..element import UiaElement
from ..uia_driver import UiaDriver


class UiaPage:
    """UIA 루트 요소 하나를 기준으로 동작하는 화면 조각."""

    #: 로케이터 키 접두사. 하위 클래스에서 지정한다. 예: "export_dialog"
    locator_prefix: str = ""

    def __init__(self, driver: UiaDriver, settings: Settings, root: UiaElement):
        self.driver = driver
        self.settings = settings
        self.root = root
        self.log = get_logger(type(self).__name__)

    # --- 로케이터 헬퍼 ------------------------------------------------------
    def _key(self, key: str) -> str:
        return f"{self.locator_prefix}.{key}" if self.locator_prefix else key

    # 첫 인자는 위치 전용(/)이다. 로케이터 파라미터로 name= 을 넘겨도 충돌하지 않는다.
    #   self.find("file_item", name="보고서.docx")
    def find(self, key: str, /, *, timeout: float | None = None, root: UiaElement | None = None, **params: Any) -> UiaElement:
        return self.driver.find(self._key(key), root=root or self.root, timeout=timeout, **params)

    def find_optional(self, key: str, /, *, timeout: float = 0.0, root: UiaElement | None = None, **params: Any) -> UiaElement | None:
        return self.driver.find_optional(self._key(key), root=root or self.root, timeout=timeout, **params)

    def find_all(
        self,
        key: str,
        /,
        *,
        timeout: float | None = None,
        minimum: int = 0,
        visible_only: bool = True,
        root: UiaElement | None = None,
        **params: Any,
    ) -> list[UiaElement]:
        return self.driver.find_all(
            self._key(key),
            root=root or self.root,
            timeout=timeout,
            minimum=minimum,
            visible_only=visible_only,
            **params,
        )

    def exists(self, key: str, /, *, timeout: float = 0.0, **params: Any) -> bool:
        return self.driver.exists(self._key(key), root=self.root, timeout=timeout, **params)

    # --- 상태 --------------------------------------------------------------
    @property
    def title(self) -> str:
        return self.root.name

    def is_open(self) -> bool:
        return self.root.exists() and self.root.is_visible()

    def dump_tree(self, depth: int | None = None) -> str:
        return self.driver.dump_tree(self.root, depth=depth)
