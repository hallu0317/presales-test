"""상관 ID(correlation id).

왜 필요한가
----------
반출 신청은 에이전트에서 만들고, 결재는 **웹의 다른 계정**이 한다.
두 화면 사이에 "이게 방금 내가 만든 그 건이다" 를 이어 줄 끈이 없으면
결재 목록에서 자기 신청 건을 고를 수 없다. 신청이 여러 건 쌓여 있으면
엉뚱한 건을 승인하게 되고, 그건 못 찾는 것보다 나쁘다.

제품이 주는 신청번호를 읽어 쓰는 방법도 있지만, 신청 직후 에이전트 화면에
번호가 노출되는지 확인되지 않았다. 반면 **제목은 우리가 직접 써 넣는 값**이라
확실하다. 그래서 제목을 상관 키로 쓴다.

    에이전트   제목(S) = "E2E-20260915-111530-4f2a"
    웹 결재    같은 문자열로 신청 건을 찾아 승인

고정 문자열("E2E 자동화 반출 신청")을 쓰면 안 된다. 두 번째 실행부터
어느 게 이번 건인지 구분할 수 없다.
"""

from __future__ import annotations

import itertools
import re
import uuid
from datetime import datetime

#: `test_data.request_title` 안에서 고유값으로 치환되는 자리표시자
CORRELATION_PLACEHOLDER = "{id}"

#: 상관 ID 형식: 20260915-143906-918c02 (날짜-시각-프로세스+일련번호)
_CORRELATION_RE = re.compile(r"\d{8}-\d{6}-[0-9a-f]{5,}")

#: 프로세스마다 한 번 정해지는 값. 다른 실행/장비와 구분한다.
_PROCESS_SALT = uuid.uuid4().hex[:4]
#: 같은 프로세스 안에서의 일련번호. 충돌을 **확률이 아니라 구조로** 막는다.
_SEQUENCE = itertools.count(1)


def new_correlation_id(now: datetime | None = None) -> str:
    """`20260915-111530-4f2a01` 형태의 고유 문자열.

    세 조각으로 나뉜다.

        20260915-111530   시각. 사람이 결과와 제품 화면을 눈으로 대조할 때 쓴다
        4f2a              프로세스 고유값. 다른 실행/장비와 구분한다
        01                같은 프로세스 안의 일련번호

    일련번호를 붙이는 이유: 난수만 쓰면 **같은 초에 여러 건**이 만들어질 때
    확률적으로 겹친다(실측: 4자리 난수 200건에서 충돌). 상관 ID 가 겹치면
    결재 단계가 **엉뚱한 신청 건을 승인**한다. 못 찾는 것보다 나쁜 실패라
    확률로 두지 않고 구조로 막는다.
    """
    stamp = (now or datetime.now()).strftime("%Y%m%d-%H%M%S")
    return f"{stamp}-{_PROCESS_SALT}{next(_SEQUENCE):02x}"


def extract_correlation_id(text: str | None) -> str | None:
    r"""문자열에서 상관 ID 를 꺼낸다. 없으면 None.

    대상 문서를 우리가 만들었으면 파일명·내용에 상관 ID 가 박혀 있다
    (`e2e-20260915-143906-918c02.txt`). 그 ID 를 제목에도 그대로 써서
    **한 신청 = 하나의 ID** 로 통일하기 위한 것.

    >>> extract_correlation_id("e2e-20260915-143906-918c02.txt")
    '20260915-143906-918c02'
    >>> extract_correlation_id("보고서.docx") is None
    True
    """
    if not text:
        return None
    m = _CORRELATION_RE.search(text)
    return m.group(0) if m else None


def apply_correlation_id(template: str, correlation_id: str | None = None) -> tuple[str, str]:
    """제목 템플릿에 상관 ID 를 넣고 (완성된 제목, 상관 키) 를 돌려준다.

    >>> title, key = apply_correlation_id("E2E-{id}", "20260915-111530-4f2a")
    >>> title
    'E2E-20260915-111530-4f2a'
    >>> key == title
    True

    자리표시자가 없으면 주어진 제목을 그대로 쓴다. 이때도 **제목 전체가
    상관 키**다. 웹에서 찾을 때 쓰는 문자열과 제목이 항상 같아야
    "찾는 값"과 "넣은 값"이 어긋나지 않는다.

    >>> apply_correlation_id("고정 제목")
    ('고정 제목', '고정 제목')

    빈 템플릿은 빈 결과다. 호출자가 제목 입력 단계를 건너뛴다.

    >>> apply_correlation_id("")
    ('', '')
    """
    if not template:
        return "", ""
    if CORRELATION_PLACEHOLDER not in template:
        return template, template
    title = template.replace(CORRELATION_PLACEHOLDER, correlation_id or new_correlation_id())
    return title, title
