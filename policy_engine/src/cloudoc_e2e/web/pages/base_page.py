"""Playwright Page Object 베이스 (2차 범위)."""

from __future__ import annotations

from typing import Any

from ...config import Settings
from ...core.logging_setup import get_logger


class WebPage:
    """Windows 쪽 UiaPage 와 같은 역할. 테스트에 로케이터를 노출하지 않는다."""

    path: str = "/"

    def __init__(self, page: Any, settings: Settings):
        self.page = page
        self.settings = settings
        self.log = get_logger(type(self).__name__)

    def open(self) -> "WebPage":
        self.page.goto(self.path)
        self.wait_loaded()
        return self

    def wait_loaded(self) -> None:
        self.page.wait_for_load_state("networkidle")


def dom_click(locator: Any, *, timeout: float = 8000) -> None:
    """요소의 DOM click() 을 직접 부른다 — **마우스·좌표 없이**(CLAUDE.md 마우스 입력 금지, 웹 포함 10/8).

    Playwright 의 locator.click() 은 요소 위치(좌표)를 계산해 가상 마우스로 누른다(스크롤·가림 판정 포함).
    규칙은 '요소로 찾고 요소의 동작으로 누른다' — 버튼은 id/onclick 속성 등 **선택자로 찾고** 여기로 누른다.
    HTMLElement.click() 은 링크 이동·체크박스 토글·폼 제출 같은 기본 동작을 그대로 한다.
    tests/test_no_mouse_input.py 가 웹 코드의 .click()/.hover()/mouse 사용을 막는다.
    """
    target = locator.first if hasattr(locator, "first") else locator
    target.wait_for(state="attached", timeout=timeout)
    target.evaluate("e => e.click()")
