r"""ClouDoc 제품 버전 감지 (레지스트리 **읽기 전용**).

왜 필요한가
----------
결과 JSON 에 "어느 제품 버전에서 돈 실행인지" 가 남지 않으면
"3.240 에서 깨졌는데 3.234 에서는 괜찮았나" 를 비교할 수 없다.
버전을 사람이 `settings.yaml` 에 손으로 적게 두면 반드시 낡는다.
그래서 실행할 때 제품에서 직접 읽는다.

실측 근거
--------
    HKLM\SOFTWARE\NetID\PlusDrive
        dwMajorVersion = 3
        dwMinorVersion = 234      ->  "3.234"
        InstallPath / ProductName

이 모듈은 레지스트리를 **읽기만** 한다. 쓰지 않는다.

`core/` 가 아니라 패키지 루트에 두는 이유: 제품 고유 지식이라 UI 비의존
공용 계층(core)에 넣지 않는다. windows/ 에 넣으면 설정·리포팅이
windows 를 import 하게 되어 계층이 뒤집힌다.
"""

from __future__ import annotations

from typing import Any

from .core.logging_setup import get_logger

log = get_logger("product")

#: 실측 경로. 제품이 키를 옮기면 여기만 고친다.
REGISTRY_PATH = r"SOFTWARE\NetID\PlusDrive"
VALUE_MAJOR = "dwMajorVersion"
VALUE_MINOR = "dwMinorVersion"
VALUE_INSTALL_PATH = "InstallPath"
VALUE_PRODUCT_NAME = "ProductName"


def format_version(major: Any, minor: Any) -> str:
    """레지스트리 값 두 개를 "3.234" 형태로 합친다.

    >>> format_version(3, 234)
    '3.234'
    >>> format_version("3", "236")
    '3.236'
    >>> format_version(None, 234)
    ''
    >>> format_version(3, None)
    '3'
    """
    if major in (None, ""):
        return ""
    if minor in (None, ""):
        return str(major).strip()
    return f"{str(major).strip()}.{str(minor).strip()}"


def read_value(name: str) -> Any:
    r"""`HKLM\SOFTWARE\NetID\PlusDrive` 의 값 하나를 읽는다. 없으면 None.

    32bit 파이썬이 64bit Windows 에서 돌면 레지스트리가 Wow6432Node 로
    리디렉션된다. 두 뷰를 모두 시도한다.
    """
    try:
        import winreg
    except ImportError:  # Windows 밖
        return None

    views = (0, getattr(winreg, "KEY_WOW64_64KEY", 0), getattr(winreg, "KEY_WOW64_32KEY", 0))
    for extra_flag in views:
        try:
            with winreg.OpenKey(
                winreg.HKEY_LOCAL_MACHINE, REGISTRY_PATH, 0, winreg.KEY_READ | extra_flag
            ) as key:
                return winreg.QueryValueEx(key, name)[0]
        except OSError:
            continue
    return None


def detect_version() -> str:
    """설치된 ClouDoc 버전. 못 읽으면 빈 문자열(예외를 던지지 않는다).

    제품이 없는 장비(개발용 리눅스/맥, 미설치 VM)에서도 테스트 골격은
    돌아야 하므로 실패를 예외로 만들지 않는다. 비어 있으면 결과 JSON 에
    버전이 안 남을 뿐이고, 그 자체가 "감지 못 했다"는 정보다.
    """
    version = format_version(read_value(VALUE_MAJOR), read_value(VALUE_MINOR))
    if version:
        log.debug("제품 버전 감지: %s", version)
    else:
        log.debug("제품 버전을 읽지 못했습니다(%s).", REGISTRY_PATH)
    return version


def detect_product_info() -> dict[str, str]:
    """진단용 상세 정보. 값이 있는 항목만 담는다."""
    info = {
        "version": detect_version(),
        "install_path": str(read_value(VALUE_INSTALL_PATH) or ""),
        "product_name": str(read_value(VALUE_PRODUCT_NAME) or ""),
    }
    return {k: v for k, v in info.items() if v}
