"""화면 열기(page.goto) 한 번 더 — 느린 서버(200.5)에서 15초 안에 안 열려 테스트가 준비 단계에서 끊기는 것을 줄인다(12/16).

12/16 200.5: 관리자 화면(total_policy_apply·change_doc_retention_period_policy_apply)이 15초(Page.goto) 안에 안 열려 같은 날 두 번
준비 단계에서 끊겼다(known_issues '200.5 서버가 느림'). 시간 초과일 때만 **한 번** 더, 더 길게 기다린다(반복 상한 1회).
어디서 얼마나 걸렸는지 로그에 남긴다(느린 서버인지, 정말 막힌 건지 나중에 가를 수 있게)."""
from __future__ import annotations

import time
from typing import Any

from ..core.logging_setup import get_logger

log = get_logger("web.nav")

#: 다시 열 때 기다리는 시간(ms) — 기본 15초의 3배
RETRY_TIMEOUT_MS = 45000


def goto(page: Any, url: str, **kwargs: Any) -> Any:
    """page.goto 와 같다. 시간 초과(TimeoutError)면 한 번만 더 RETRY_TIMEOUT_MS 로 연다. 그 밖의 오류는 그대로 낸다."""
    from playwright.sync_api import TimeoutError as PlaywrightTimeout
    started = time.monotonic()
    try:
        return page.goto(url, **kwargs)
    except PlaywrightTimeout:
        first = time.monotonic() - started
        log.warning("[화면 열기 느림] %.0f초 안에 안 열림 — 한 번 더 %d초까지 기다림: %s", first, RETRY_TIMEOUT_MS // 1000, url)
    kwargs["timeout"] = RETRY_TIMEOUT_MS
    again = time.monotonic()
    result = page.goto(url, **kwargs)
    log.info("[화면 열기 느림] 두 번째에 열림 — 앞 %.0f초 + 이번 %.0f초", first, time.monotonic() - again)
    return result
