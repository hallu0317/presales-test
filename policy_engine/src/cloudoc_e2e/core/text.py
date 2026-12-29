"""UI 문자열 정규화.

Win32 계열 UI 의 Name 에는 니모닉과 말줄임이 섞여 들어온다. 실측 예시:
    "반출 신청(X)..."      컨텍스트 메뉴 항목
    "신청(R)"              버튼
    "승인권자(A):"         레이블/콤보박스
    "반출 사유(O) :"       Document
테스트에는 사람이 읽는 이름("반출 신청", "신청", "승인권자")만 쓰고,
매칭 차이는 여기서 흡수한다.

주의: 니모닉은 **끝에 붙은 한 글자 영문 괄호**만 제거한다.
      "새 텍스트 문서 (3).txt" 의 "(3)" 이나
      "홍길동(gdhong) - 설계팀1" 의 "(gdhong)" 을 지우면 안 되기 때문이다.
"""

from __future__ import annotations

import re

#: 끝에 붙은 니모닉 "(X)" — 영문 한 글자만, 문자열 끝에 있을 때만
_MNEMONIC_SUFFIX = re.compile(r"\(\s*[A-Za-z]\s*\)\s*$")
#: 말줄임(..., …)
_ELLIPSIS = re.compile(r"(\.\.\.|…)\s*$")
#: 뒤에 붙는 구분자 (":", "-")
_TRAILING_PUNCT = re.compile(r"[\s:：\-]+$")
_WHITESPACE = re.compile(r"\s+")


def normalize_ui_text(text: str | None) -> str:
    """비교용 정규화 문자열.

    >>> normalize_ui_text("반출 신청(X)...")
    '반출신청'
    >>> normalize_ui_text("신청(R)")
    '신청'
    >>> normalize_ui_text("반출 사유(O) :")
    '반출사유'
    >>> normalize_ui_text("승인권자(A):")
    '승인권자'
    >>> normalize_ui_text("&Open")
    'open'

    니모닉이 아닌 괄호는 보존한다.

    >>> normalize_ui_text("새 텍스트 문서 (3).txt")
    '새텍스트문서(3).txt'
    >>> normalize_ui_text("홍길동(gdhong) - 설계팀1")
    '홍길동(gdhong)-설계팀1'
    """
    if not text:
        return ""
    value = text.replace("&", "")
    value = _ELLIPSIS.sub("", value)
    # "반출 사유(O) :" 처럼 니모닉 뒤에 구분자가 오는 경우를 위해 먼저 떼어 낸다.
    value = _TRAILING_PUNCT.sub("", value)
    value = _MNEMONIC_SUFFIX.sub("", value)
    value = _TRAILING_PUNCT.sub("", value)
    value = _WHITESPACE.sub("", value)
    return value.casefold()


def text_matches(actual: str | None, expected: str | None) -> bool:
    """정규화 후 완전 일치."""
    return normalize_ui_text(actual) == normalize_ui_text(expected)


def text_contains(actual: str | None, expected: str | None) -> bool:
    """정규화 후 부분 일치."""
    needle = normalize_ui_text(expected)
    return bool(needle) and needle in normalize_ui_text(actual)
