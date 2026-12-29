"""멈춤 감시 — 주 스레드가 오래 아무 기록도 안 남기면 **어디서 멈췄는지 남기고, 풀어 보고, 끊는다** (11/18).

★ 11/17 165222 전체 실행: 17:50 문서링크 테스트 뒷정리에서 멈춰 15시간 동안 아무 기록 없이 서 있었다. 멈춘 줄을 알 길이 없었다
  (등급 테스트만 hang_trace 를 남겼다). 실행 화면은 '868분째 새 기록 없음'만 보여 줬다.

'살아 있음' = 주 스레드(테스트가 도는 스레드)가 로그를 남기거나 wait_until 이 한 번 더 확인함. 다른 스레드의 로그(웹 세션
keepalive 경고 등)는 안 센다 — 11/17 에도 keepalive 경고가 20분마다 찍혔지만 테스트는 서 있었다.

조용한 시간이 쌓이면 단계별로(기본값, conftest 가 settings run.hang_watch.* 로 바꿈):
  trace_s  (10분) 모든 스레드 위치 → <실행 폴더>/hang_trace.txt (테스트 이름·마지막 로그 줄·떠 있는 에이전트 팝업 같이)
  popup_s  (12분) 에이전트 안내 팝업([확인] 하나뿐)을 win32 로 닫아 본다 — 주 스레드가 그 팝업 때문에 묶였으면 풀린다
  abort_s  (20분) 주 스레드에 HangAbort 예외를 넣는다 → 파이썬으로 돌아오는 순간 그 테스트가 실패로 끝나고 다음 테스트로 간다
                  (파이썬 코드 안에서 도는 중이면 바로 · 네이티브 호출(UIA·COM)에 묶여 있으면 그 호출이 돌아와야 먹힌다)
                  + 등록된 '풀기'(add_unstick_hook)를 부른다 — 웹 드라이버를 끊어 Playwright 응답을 기다리던 호출이 오류로 돌아오게(11/24)
  exit_s   (30분) 그래도 안 풀리면 hang_trace 에 남기고 **pytest 를 끝낸다**(os._exit 3). 끝난 테스트 결과(tests/*.json)와 그때까지의 run.json(11/19)은 남고,
                  밤새 서 있는 것보다 낫다. 정책 원복을 못 할 수 있다 — 통합정책·링크 공통 정책은 다음 실행이 남은 값을 되돌린다.
일부러 오래 조용한 곳(하위 실행 subprocess 1시간 등)은 `with quiet_ok(초, 이유):` 로 감싼다.
"""
from __future__ import annotations

import ctypes
import faulthandler
import logging
import os
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

_log = logging.getLogger("cloudoc.hang_watch")


class HangAbort(Exception):
    """멈춤 감시가 주 스레드에 넣는 예외 — 그 테스트를 실패로 끝낸다(KeyboardInterrupt 와 달리 실행 전체를 멈추지 않음)."""


DEFAULTS = {"trace_s": 600.0, "popup_s": 720.0, "abort_s": 1200.0, "exit_s": 1800.0, "tick_s": 15.0}


class _Watch:
    def __init__(self) -> None:
        self.main_ident = threading.main_thread().ident
        self.last = time.monotonic()
        self.last_line = ""
        self.test = ""
        self.quiet_until = 0.0
        self.quiet_why = ""
        self.done: set[str] = set()
        self.cfg = dict(DEFAULTS)
        self.path: Path | None = None
        self.stop = threading.Event()
        self.thread: threading.Thread | None = None
        self.handler: logging.Handler | None = None
        self.events: list[dict] = []
        self.exit_hooks: list = []
        self.unstick_hooks: list = []   # 끊기(abort) 때 부를 함수 — 주 스레드를 묶은 것을 푼다(웹 드라이버 끊기 등, 11/24)

    # ---- 살아 있음 ----
    def touch(self, line: str = "") -> None:
        if threading.get_ident() != self.main_ident:
            return
        self.last = time.monotonic()
        if line:
            self.last_line = line[:300]
        self.done.clear()

    def idle(self) -> float:
        now = time.monotonic()
        return 0.0 if now < self.quiet_until else now - self.last

    # ---- 감시 ----
    def loop(self) -> None:
        while not self.stop.wait(self.cfg["tick_s"]):   # 감시 주기(조건 대기가 아니라 주기 확인 — 멈춤은 이벤트가 없다)
            try:
                self.step()
            except Exception as exc:   # noqa: BLE001 - 감시가 테스트를 깨면 안 됨
                _log.warning("멈춤 감시 오류: %s", exc)

    def step(self) -> None:
        idle = self.idle()
        c = self.cfg
        if idle >= c["trace_s"] and "trace" not in self.done:
            self.done.add("trace")
            self.dump(f"{idle / 60:.0f}분째 주 스레드 기록 없음")
        if idle >= c["popup_s"] and "popup" not in self.done:
            self.done.add("popup")
            closed: list = []
            try:
                from ..windows.agent_popups import close_info_popups
                closed = close_info_popups("멈춤 감시")
            except Exception as exc:   # noqa: BLE001
                closed = [{"error": f"{type(exc).__name__}: {exc}"[:150]}]
            self.note("popup", idle, closed=closed)
            self.write(f"[{idle / 60:.0f}분] 에이전트 안내 팝업 닫기 시도: {closed or '없음'}\n")
        if idle >= c["abort_s"] and "abort" not in self.done:
            self.done.add("abort")
            self.dump(f"{idle / 60:.0f}분째 — 이 테스트를 HangAbort 로 끊습니다")
            n = ctypes.pythonapi.PyThreadState_SetAsyncExc(ctypes.c_ulong(self.main_ident), ctypes.py_object(HangAbort))
            # ★ 11/24 팀원 PC 164039: 주 스레드가 Playwright 응답(드라이버 쪽)을 기다리며 묶여 예외가 안 먹혔고, 30분째 pytest 가
            #   통째로 끝나 뒤 테스트가 다 안 돌았다 → 묶은 쪽(웹 드라이버)을 끊어 그 호출이 오류로 돌아오게 한다.
            #   그 실행의 웹 테스트는 그 뒤 실패하지만 Windows 테스트와 나머지 실행은 계속 간다(30분 전체 종료보다 낫다).
            unstuck = []
            for name, hook in list(self.unstick_hooks):
                try:
                    unstuck.append(f"{name}: {hook()}")
                except Exception as exc:   # noqa: BLE001
                    unstuck.append(f"{name}: 실패 {type(exc).__name__}: {exc}"[:150])
            self.write(f"[{idle / 60:.0f}분] 끊기 예외 전달={bool(n)} · 풀기: {unstuck or '등록 없음'}\n")
            self.note("abort", idle, delivered=bool(n), unstuck=unstuck)
        if idle >= c["exit_s"] and "exit" not in self.done:
            self.done.add("exit")
            self.dump(f"{idle / 60:.0f}분째 — 끊기도 안 먹혀(네이티브 호출에 묶임) pytest 를 끝냅니다(os._exit 3)")
            self.note("exit", idle)
            for hook in self.exit_hooks:   # ★ 11/19: 끝내기 전에 그때까지의 결과(run.json)를 남긴다(conftest)
                try:
                    hook(f"{self.test} 에서 {idle / 60:.0f}분 동안 기록 없음 · 마지막 줄: {self.last_line[:150]}")
                except Exception as exc:   # noqa: BLE001
                    self.write(f"끝내기 전 결과 저장 실패: {type(exc).__name__}: {exc}\n")
            for h in logging.getLogger().handlers + logging.getLogger("cloudoc").handlers:
                try:
                    h.flush()
                except Exception:   # noqa: BLE001
                    pass
            os._exit(3)

    def note(self, stage: str, idle: float, **extra) -> None:
        self.events.append({"stage": stage, "test": self.test, "idle_s": round(idle), "at": time.strftime("%H:%M:%S"),
                            "last_line": self.last_line, **extra})
        _log.warning("[멈춤 감시] %s · %s · %.0f분째 · 마지막 줄: %s", stage, self.test, idle / 60, self.last_line[:120])

    def write(self, text: str) -> None:
        if self.path is None:
            return
        with open(self.path, "a", encoding="utf-8") as fh:
            fh.write(text)

    def dump(self, why: str) -> None:
        popups: list = []
        dialogs: list = []
        try:
            from ..windows.agent_popups import info_popups, visible_dialogs
            popups = [{k: p[k] for k in ("title", "text", "exe")} for p in info_popups()]
            dialogs = visible_dialogs()   # 거르는 조건(Plus*·[확인] 하나)이 맞았는지 나중에 보려고
        except Exception as exc:   # noqa: BLE001
            popups = [f"못 읽음: {exc}"]
        try:   # ★ 11/19: 11/18 181508 은 화면 잠김 때문에 멈췄다 — 멈춘 순간 잠김 여부를 같이
            from ..windows.screen_lock import lock_state
            lock = lock_state()
        except Exception as exc:   # noqa: BLE001
            lock = {"locked": None, "why": f"못 읽음: {exc}"}
        self.write(f"\n===== {time.strftime('%m-%d %H:%M:%S')} {why}\n테스트: {self.test}\n"
                   f"마지막 주 스레드 로그: {self.last_line}\n떠 있는 에이전트 안내 팝업: {popups or '없음'}\n"
                   f"보이는 대화상자 전부(#32770): {dialogs or '없음'}\n화면 잠김: {lock}\n")
        if self.path is not None:
            with open(self.path, "a", encoding="utf-8") as fh:
                faulthandler.dump_traceback(file=fh, all_threads=True)
        self.note("trace", self.idle(), popups=popups)


class _Touch(logging.Handler):
    def emit(self, record: logging.LogRecord) -> None:
        if record.thread == _W.main_ident and record.name != "cloudoc.hang_watch":
            try:
                _W.touch(f"{time.strftime('%H:%M:%S', time.localtime(record.created))} {record.name} | {record.getMessage()}")
            except Exception:   # noqa: BLE001
                pass


_W = _Watch()


def start(run_dir: Path | str, cfg: dict | None = None) -> None:
    """실행 시작 때 한 번. run_dir/hang_trace.txt 에 남긴다."""
    if _W.thread is not None:
        return
    _W.cfg.update({k: float(v) for k, v in (cfg or {}).items() if k in DEFAULTS and v not in (None, "")})
    _W.path = Path(run_dir) / "hang_trace.txt"
    _W.handler = _Touch(level=logging.DEBUG)
    logging.getLogger().addHandler(_W.handler)
    logging.getLogger("cloudoc").addHandler(_W.handler)   # cloudoc 로거가 위로 안 넘기게 설정돼 있어도 보이게
    _W.touch("멈춤 감시 시작")
    _W.thread = threading.Thread(target=_W.loop, daemon=True, name="hang_watch")
    _W.thread.start()


def stop() -> None:
    _W.stop.set()
    if _W.handler is not None:
        logging.getLogger().removeHandler(_W.handler)
        logging.getLogger("cloudoc").removeHandler(_W.handler)


def begin_test(nodeid: str) -> list[dict]:
    """테스트 시작 — 이름을 바꾸고 시계를 새로. 앞 테스트에서 일어난 감시 일(돌려줌)은 비운다."""
    _W.test = nodeid
    _W.quiet_until = 0.0
    _W.touch(f"테스트 시작 {nodeid}")
    ev, _W.events = _W.events, []
    return ev


def add_exit_hook(fn) -> None:
    """강제 종료(os._exit) 직전에 부를 함수 — fn(이유 글). 감시 스레드에서 불린다."""
    _W.exit_hooks.append(fn)


def add_unstick_hook(name: str, fn) -> object:
    """끊기(abort_s) 때 부를 함수 — fn() 이 돌려준 글을 hang_trace 에 남긴다. 감시 스레드에서 불린다. 돌려준 값으로 뺀다."""
    entry = (name, fn)
    _W.unstick_hooks.append(entry)
    return entry


def remove_unstick_hook(entry: object) -> None:
    try:
        _W.unstick_hooks.remove(entry)
    except ValueError:
        pass


def events() -> list[dict]:
    return list(_W.events)


def touch() -> None:
    """wait_until 이 확인할 때마다 부른다 — 기다리는 중은 멈춘 게 아님(주 스레드에서만 셈)."""
    _W.touch()


@contextmanager
def quiet_ok(seconds: float, why: str) -> Iterator[None]:
    """일부러 오래 조용한 구간(하위 실행 등) — 그동안은 seconds 까지 멈춤으로 안 본다."""
    _W.quiet_until = time.monotonic() + seconds
    _W.quiet_why = why
    try:
        yield
    finally:
        _W.quiet_until = 0.0
        _W.touch(f"조용한 구간 끝: {why}")
