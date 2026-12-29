"""에이전트 '정책 새로고침' 뒤에 관리자 콘솔에서 무엇이 바뀌었을 수 있나 — 같은 실행(한 pytest 프로세스) 안에서만.

12/14 사용자 허락: 반출 정책 사본을 걸고 트레이 새로고침을 한 직후, 정책 가드가 **바꾼 것이 없는데** 또 새로고침했다
(실행마다 약 13초). 그 경우만 생략한다 — 단, 안전 쪽으로:
- 마지막 새로고침이 **성공**했고(실패해 대기로 넘어간 것은 안 셈) MAX_AGE_S 안이며,
- 그 뒤 관리자 화면에서 **GET 이 아닌 요청**(저장·적용·사본 등 쓰기일 수 있는 것)이 하나도 없을 때만.
  읽기인데 POST 로 가는 요청이 있으면 생략이 안 될 뿐(예전처럼 새로고침) — 실측으로 확인한 것만 READ_ONLY_POSTS 에 넣는다.
"""
from __future__ import annotations

import threading
import time

#: 마지막 새로고침이 이보다 오래됐으면 생략하지 않는다(초)
MAX_AGE_S = 300.0
#: GET 이 아니어도 정책을 바꾸지 않는 관리자 요청 주소의 끝부분 — **실측으로 확인한 것만**(짐작으로 넣지 않는다)
READ_ONLY_POSTS: tuple[str, ...] = (
    # 12/14 VM 실측: 정책 가드가 값을 읽을 때 유일하게 나간 POST — 정책 값 화면의 '값 불러오기'(AdminPolicyValuePage.load_policy 가
    # 정책을 누르면 오는 item_list_ajax). 모든 정책 값 화면이 같은 이름 꼴(<정책>_item_list.jsp)이라 끝부분으로 본다.
    "_item_list.jsp",
)

_lock = threading.Lock()
_synced_at: float | None = None
_writes_since: list[str] = []


def mark_synced() -> None:
    """트레이 '정책 새로고침'이 성공했다."""
    global _synced_at
    with _lock:
        _synced_at = time.monotonic()
        _writes_since.clear()


def note_admin_request(method: str, url: str) -> None:
    """관리자 화면 요청 하나(웹 세션이 부른다). GET 이 아니고 읽기 목록에 없으면 '바뀌었을 수 있음'."""
    if str(method or "").upper() in ("GET", "HEAD", "OPTIONS"):
        return
    path = str(url or "").split("?", 1)[0]
    path = "/" + path.split("://", 1)[-1].split("/", 1)[-1] if "://" in path else path
    if any(path.endswith(p) for p in READ_ONLY_POSTS):
        return
    with _lock:
        if _synced_at is not None and len(_writes_since) < 50:
            _writes_since.append(f"{str(method).upper()} {path}")


def clean() -> tuple[bool, str]:
    """(새로고침을 생략해도 되나, 이유). 생략 못 하는 이유도 돌려준다(기록용)."""
    with _lock:
        if _synced_at is None:
            return False, "이 실행에서 성공한 새로고침이 아직 없음"
        age = time.monotonic() - _synced_at
        if age > MAX_AGE_S:
            return False, f"마지막 새로고침이 {age:.0f}초 전(>{MAX_AGE_S:.0f}초)"
        if _writes_since:
            return False, f"마지막 새로고침 뒤 관리자 요청 {len(_writes_since)}건: {', '.join(_writes_since[:4])}"
        return True, f"마지막 새로고침 {age:.0f}초 전, 그 뒤 관리자 쓰기 요청 없음"


def reset() -> None:
    """검사용."""
    global _synced_at
    with _lock:
        _synced_at = None
        _writes_since.clear()
