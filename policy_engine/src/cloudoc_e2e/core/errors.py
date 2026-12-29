"""도메인 예외.

UI 레이어에서 발생한 문제를 테스트가 읽을 수 있는 메시지로 바꾼다.
pywinauto/comtypes 예외가 테스트까지 그대로 올라가지 않게 하는 것이 목적이다.
"""

from __future__ import annotations


class CloudocE2EError(Exception):
    """이 프로젝트에서 발생하는 모든 예외의 루트."""


class ConfigError(CloudocE2EError):
    """설정/로케이터 파일이 잘못된 경우."""


class AppNotFoundError(CloudocE2EError):
    """Cloudoc 클라이언트에 연결하지 못한 경우."""


class ElementNotFoundError(CloudocE2EError):
    """제한 시간 안에 UIA 요소를 찾지 못한 경우."""

    def __init__(self, description: str, timeout: float, tried: list[str] | None = None):
        self.description = description
        self.timeout = timeout
        self.tried = tried or []
        detail = "".join(f"\n    - {t}" for t in self.tried)
        super().__init__(f"요소를 찾지 못했습니다: {description} ({timeout}s 대기)" + detail)


class ElementStateError(CloudocE2EError):
    """요소는 찾았지만 기대한 상태가 아닌 경우(비활성/미선택 등)."""


class ActionFailedError(CloudocE2EError):
    """지원되는 UIA 패턴으로 동작을 수행하지 못한 경우."""


#: 드라이브가 끊겼을 때 나오는 Windows 오류 번호 — 1167 장치가 연결되지 않음 · 53 네트워크 경로 없음 · 64 네트워크 이름 없음 ·
#: 67 네트워크 이름 못 찾음 · 1222 네트워크 없음 · 21 장치가 준비되지 않음
DRIVE_GONE = {1167, 53, 64, 67, 1222, 21}


def drive_gone(exc: BaseException) -> bool:
    """문서함 드라이브가 끊겨서 난 오류인가(환경 문제 — skip 감)."""
    return isinstance(exc, OSError) and getattr(exc, "winerror", None) in DRIVE_GONE


class PreconditionNotMet(CloudocE2EError):
    """제품 결함이 아니라 '이 환경의 데이터'가 테스트 조건을 못 맞춘 경우.

    예) 승인권자 목록이 비어 있다, 지정한 승인권자가 이 환경에 없다.
    이런 건 fail 이 아니라 skip 으로 처리해야 결과가 신뢰를 잃지 않는다.
    승인권자 수처럼 환경마다 달라지는 값은 판정 근거로 쓰지 않는다.
    """


class DocumentStoreError(CloudocE2EError):
    """문서함에 접근하거나 쓸 수 없는 경우. **skip 이 아니라 실패다.**

    드라이브 마운트도 권한 통제도 **이 제품의 기능**이다. 그래서 "문서함이 없다"
    "쓰기가 막혔다" 는 둘 다 두 가지로 읽힌다.

        환경 문제   로그인 전이다 / 이 계정에 원래 권한이 없다
        제품 결함   붙어야 하는데 안 붙었다 / 막히면 안 되는데 막았다

    예외만 보고는 구분되지 않는다. 그런데 **틀렸을 때의 비용이 다르다.**
    skip 으로 틀리면 결함을 조용히 놓치고, 실패로 틀리면 사람이 보고 넘긴다.
    그래서 시끄러운 쪽을 고르고, 대신 메시지에 **어느 쪽을 의심해야 하는지**를 담는다.

    ClouDoc 이 없는 장비에서 골격만 돌릴 때는 `--on-missing-app skip` 으로 내린다.
    기본값이 fail 인 것은 이 프로젝트가 이미 정해 둔 방침이다.
    """


class DocumentStoreUnavailable(DocumentStoreError):
    """문서함(보안 드라이브)에 접근할 수 없는 경우."""


class DocumentWriteBlocked(DocumentStoreError):
    """문서함은 있는데 문서를 만들지 못한 경우."""


class TimeoutExpiredError(CloudocE2EError):
    """조건이 제한 시간 안에 충족되지 않은 경우."""
