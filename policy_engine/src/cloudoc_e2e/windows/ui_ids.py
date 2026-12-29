"""AutomationId 를 테스트 코드에 쓰지 않게 — `config/locators/cloudoc_windows.yaml` 의 로케이터 키로 값을 꺼낸다(11/02).

탐색 엔진(driver.find)을 거치지 않는 곳 — 관리자 권한 도우미(scripts/disklock_console_helper.py)에 넘기는 aid, Page Object 의
`_by_id(...)`, 표준 Windows 창(#32770)의 단추 번호 비교 — 에서 쓴다. 제품 화면이 바뀌면 YAML 한 곳만 고친다.

    from cloudoc_e2e.windows.ui_ids import ui_id
    call("invoke", aid=ui_id("renewed_console.btn_add_policy"))
"""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from ..core.errors import ConfigError
from ..core.locators import LocatorRepository

LOCATOR_FILE = Path(__file__).resolve().parents[3] / "config" / "locators" / "cloudoc_windows.yaml"


@lru_cache(maxsize=1)
def _repo() -> LocatorRepository:
    return LocatorRepository.from_file(LOCATOR_FILE)


def ui_id(key: str) -> str:
    """로케이터 키('구역.이름') → 그 요소의 automation_id. 키가 없거나 automation_id 가 비면 ConfigError(어디를 채울지 알려 줌)."""
    if not _repo().has(key):
        raise ConfigError(f"로케이터 '{key}' 가 {LOCATOR_FILE.name} 에 없습니다 — 그 구역에 automation_id 를 적어 주세요.")
    for loc in _repo().get(key):
        if loc.automation_id:
            return loc.automation_id
    raise ConfigError(f"로케이터 '{key}' 에 automation_id 가 없습니다({LOCATOR_FILE.name}).")
