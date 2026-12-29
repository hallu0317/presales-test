"""폴링 기반 대기 유틸.

sleep 을 코드 곳곳에 흩뿌리지 않고 조건 기반으로만 기다리기 위한 최소 도구.
"""

from __future__ import annotations

import logging
import time
from typing import Callable, TypeVar

from . import hang_watch
from .errors import PreconditionNotMet, TimeoutExpiredError

T = TypeVar("T")

DEFAULT_POLL = 0.3
#: 이만큼(초) 이상 기다릴 수 있는 대기는 run.log 에 '[대기] … · 최대 N초' / '[대기 끝] … N초' 를 남긴다(11/02 — 실행 화면·작업 표시줄이
#: 이 줄로 '기다리는 중'을 보여 준다. 멈춘 건지 기다리는 건지 팀원이 알 수 있게). 첫 확인에서 바로 참이면 안 남긴다(줄이 넘치지 않게).
LOG_AT = 10.0
END_AT = 3.0
_log = logging.getLogger("cloudoc.wait")


def wait_until(
    condition: Callable[[], T],
    timeout: float,
    poll: float = DEFAULT_POLL,
    description: str = "조건",
    ignore: tuple[type[BaseException], ...] = (Exception,),
) -> T:
    """`condition()` 이 truthy 를 반환할 때까지 기다렸다가 그 값을 돌려준다.

    UIA 호출은 창이 떠 있는 도중에 COMError 를 던지는 일이 잦아 기본적으로 예외를
    삼키고 재시도한다. 마지막 예외는 타임아웃 메시지에 붙여 준다.
    """
    t0 = time.monotonic()
    deadline = t0 + timeout
    last_error: BaseException | None = None
    announced = False
    while True:
        hang_watch.touch()   # 확인할 때마다 '살아 있음'(11/18 — 확인 안에서 묶이면 안 불려 멈춤으로 잡힘)
        try:
            value = condition()
            if value:
                if announced and time.monotonic() - t0 >= END_AT:
                    _log.info("[대기 끝] %s · %.0f초", description, time.monotonic() - t0)
                return value
        except ignore as exc:  # noqa: PERF203 - 재시도가 목적
            if isinstance(exc, PreconditionNotMet):   # ★ 11/03: '이 환경에선 못 함'(권한 없음 창 등)은 삼키지 않는다 — 시간만 다 쓰고 끝났다
                raise
            last_error = exc
        if time.monotonic() >= deadline:
            break
        if not announced and timeout >= LOG_AT:
            announced = True
            _log.info("[대기] %s · 최대 %.0f초", description, timeout)
        time.sleep(poll)
    if announced:
        _log.info("[대기 끝] %s · %.0f초(시간 초과)", description, time.monotonic() - t0)

    suffix = f" (마지막 오류: {type(last_error).__name__}: {last_error})" if last_error else ""
    raise TimeoutExpiredError(f"{description} 대기 시간 초과({timeout}s){suffix}")


def call_bounded(fn: Callable[[], T], timeout: float, description: str = "호출") -> T:
    """`fn()` 을 별도 스레드에서 부르고 `timeout` 초 안에 안 돌아오면 TimeoutExpiredError — 부른 쪽은 계속 간다.
    ★ 11/13 172438 hang_trace: 메모장 인쇄 창의 UIA 칸 읽기(descendants)가 5분 넘게 안 돌아와 wait_until 의 기한(45초)도
      소용없이 실행 전체가 멈췄다(같은 자리 11/11 175833 도). 다른 프로세스 창을 UIA 로 훑는 호출은 이걸로 감싼다.
    안 돌아온 스레드는 그대로 남는다(daemon — 실행 끝에 같이 정리). 같은 창을 다시 훑으면 또 묶일 수 있으니 부른 쪽이 그 창은 그만 본다."""
    import threading

    box: dict = {}

    def work() -> None:
        try:
            import pythoncom   # UIA(COM) — 새 스레드는 COM 초기화가 따로 필요
            pythoncom.CoInitialize()
        except Exception:
            pythoncom = None   # type: ignore[assignment]
        try:
            box["value"] = fn()
        except BaseException as exc:   # noqa: BLE001 - 부른 스레드로 넘긴다
            # traceback 을 떼고 넘긴다 — COM 개체를 붙잡은 채 다른 스레드에서 풀리면 파이썬이 죽은 적 있음(office._run, 11/10)
            box["error"] = exc.with_traceback(None)
            del exc
        finally:
            if pythoncom is not None:
                try:
                    pythoncom.CoUninitialize()
                except Exception:
                    pass

    th = threading.Thread(target=work, daemon=True, name=f"bounded:{description[:30]}")
    th.start()
    th.join(timeout)
    if th.is_alive():
        _log.warning("[묶임] %s — %.0f초 안에 안 돌아옴(그 스레드는 두고 계속)", description, timeout)
        raise TimeoutExpiredError(f"{description} — {timeout:.0f}초 안에 안 돌아옴")
    if "error" in box:
        raise box["error"]
    return box.get("value")   # type: ignore[return-value]


def watch(
    condition: Callable[[], T],
    duration: float,
    poll: float = DEFAULT_POLL,
    description: str = "변화",
) -> T | None:
    """`duration` 동안 지켜보다가 `condition()` 이 truthy 가 되는 **그 순간** 그 값을 돌려준다. 끝까지 안 되면 None(예외 아님).
    '이 시간 동안 바뀌면 안 된다'(승인 전 값이 그대로인가)처럼 **안 바뀌는 것**이 기대일 때 — 고정 sleep 대신(11/03).
    ★ wait_until 과 달리 **오류를 삼키지 않는다**(11/03 리뷰) — 조건 안에서 오류가 나면 바로 올라온다(창을 여닫는 확인을 조용히
      되풀이하거나, 빈 기록 목록에서 엉뚱한 IndexError 로 끝나 진짜 원인이 사라지지 않게). UIA 순간 오류를 견뎌야 하면 조건 안에서 잡는다."""
    try:
        return wait_until(condition, timeout=duration, poll=poll, description=description, ignore=())
    except TimeoutExpiredError:
        return None


def wait_for_time(when, description: str = "정한 시각", *, poll: float = 1.0) -> float:
    """시각 `when`(datetime)이 될 때까지 — 기다리는 대상이 **시각**일 때(링크 만료·자동 해제 일시). 기다린 초를 돌려준다.
    sleep 을 흩뿌리지 않게 여기서만(11/03). 오래면 '[대기] … · 최대 N초' 가 남는다."""
    from datetime import datetime
    left = (when - datetime.now()).total_seconds()
    if left <= 0:
        return 0.0
    t0 = time.monotonic()
    wait_until(lambda: datetime.now() >= when, timeout=left + 5.0, poll=poll,
               description=f"{description}({when:%H:%M:%S}) 까지")
    return round(time.monotonic() - t0, 1)


def wait_while(
    condition: Callable[[], bool],
    timeout: float,
    poll: float = DEFAULT_POLL,
    description: str = "조건 해제",
) -> None:
    """`condition()` 이 falsy 가 될 때까지 기다린다(창 닫힘 확인 등)."""
    wait_until(
        lambda: not condition(),
        timeout=timeout,
        poll=poll,
        description=description,
    )
