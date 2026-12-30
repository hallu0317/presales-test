"""테스트 선택실행: 고른 테스트를 하나씩 차례로 실행한다.

화면을 조작하는 테스트는 동시에 실행하면 서로 마우스와 창을 빼앗으므로 항상 하나만 실행한다.
버전관리 (자동)처럼 오래 기다리는 테스트는 기다리는 단계 앞에서 멈춰 두고, 그동안 다른 테스트를 진행한다.
"""
import html
import os
import threading
import time
import traceback
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from automation.recorder import STYLE, duration_text
from automation.screenshot import safe_name
from tests.base import NOT_TESTED, TestRun, note_of, overall, result_root, summary_text

BATCH_NAME = "테스트 선택실행"
REFRESH_SECONDS = 5     # 실행 중에 열어 둔 결과 모음을 브라우저가 새로 읽는 간격(초)
FIRST, WAITING, NORMAL = 0, 1, 2        # 실행 순서. 기다리는 테스트를 앞에 두어야 그동안 다른 테스트를 할 수 있다.


@dataclass
class Item:
    """선택할 수 있는 테스트 하나."""
    name: str                   # 버튼 이름
    test_name: str              # 결과 폴더와 보고서에 쓰는 이름
    build: Callable             # (stop_event, get_run) → 단계 목록
    stop_on_fail: bool = True
    watch: str = "screen"
    order: int = NORMAL
    hold: bool = False          # 멈춰 둔 테스트와 같은 파일을 쓰므로, 그 테스트가 끝난 뒤에 실행한다.


@dataclass
class Entry:
    """실행 기록 한 줄."""
    item: Item
    run: TestRun | None = None
    error: str = ""             # 테스트를 시작하지 못했거나 도중에 멈춘 이유

    @property
    def finished(self) -> bool:
        """끝까지 했는지. 실패한 테스트도 끝난 것으로 보고, 중단된 테스트만 이어서 할 때 다시 한다."""
        return bool(self.error) or self.run is not None and bool(self.run.results) and not (
            self.run.interrupted or self.run.paused_until)

    @property
    def status(self) -> str:
        return "FAIL" if self.error else overall(self.run.results) if self.run else NOT_TESTED


def in_order(items: list[Item]) -> list[Item]:
    """환경 점검 → 기다리는 테스트 → 나머지(목록의 순서)."""
    return sorted(items, key=lambda i: i.order)


class BatchRun:
    def __init__(self, items: list[Item], stop_event: threading.Event, *, on_log=print, on_step=lambda *_: None,
                 on_result=lambda _: None, on_notice=lambda *_: None,
                 on_start: Callable[[TestRun], None] = lambda _: None,
                 on_done: Callable[[object, str, object], None] = lambda *_: None):
        """on_start(실행): 시작하거나 이어서 할 때. on_done(실행, 판정, 이어서 할 시각): 끝나거나 멈췄을 때."""
        self.entries = [Entry(item) for item in in_order(items)]
        self.stop_event = stop_event
        self.on_log, self.on_start, self.on_done = on_log, on_start, on_done
        self.callbacks = {"on_log": on_log, "on_step": on_step, "on_result": on_result, "on_notice": on_notice}
        self.current: TestRun | None = None
        now = datetime.now()
        self.folder: Path = result_root() / now.strftime("%Y-%m-%d") / f"{now:%H%M%S}_{safe_name(BATCH_NAME)}"
        self.report = self.folder / "timeline.html"
        self.save_errors: dict[str, str] = {}   # 저장하지 못한 결과 모음 → 이유
        self.active: Entry | None = None        # 지금 실행 중인 항목
        self.running = False
        self.began, self.elapsed = 0.0, 0.0     # 이번에 시작한 시각, 그 전까지 실행한 시간(초). 중단해 둔 시간은 세지 않는다.

    def log(self, message: str) -> None:
        self.on_log(f"{datetime.now():%H:%M:%S} [{BATCH_NAME}] {message}")

    def remaining(self) -> list[Entry]:
        return [entry for entry in self.entries if not entry.finished]

    def execute(self) -> None:
        """남은 테스트를 실행한다. 중단된 뒤 다시 부르면 끝난 테스트는 두고 나머지만 이어서 한다.

        중단된 테스트는 화면이 중간 상태일 수 있어 처음부터 다시 한다. 다만 저장을 마치고 기다리던
        버전관리 (자동)은 다시 저장하지 않고, 저장한 시각부터 센 나머지 시간만 기다린다.
        """
        queue, paused = self.remaining(), None
        for entry in list(queue):
            if entry.run and paused is None and entry.run.rewind():
                paused = entry
                queue.remove(entry)
            else:
                entry.run = None
        self.running, self.began = True, time.monotonic()
        self.save_report()
        self.log("순서: " + " → ".join(e.item.name for e in ([paused] if paused else []) + queue))
        try:
            while (queue or paused) and not self.stop_event.is_set():
                ready = next((e for e in queue if not (paused and e.item.hold)), None)
                # 이어서 할 시각이 되었거나 그동안 할 테스트가 없으면 멈춰 둔 테스트로 돌아간다.
                # 다른 테스트가 실행 중일 때 시각이 되면, 그 테스트를 마친 뒤 여기로 온다.
                if paused and (ready is None or datetime.now() >= paused.run.paused_until):
                    entry, paused = paused, None
                    self.run_one(entry)
                    continue
                queue.remove(ready)
                self.run_one(ready, pausable=paused is None)
                if ready.run and ready.run.paused_until and not ready.error:
                    paused = ready
            if paused:      # 중단했어도 멈춰 둔 테스트의 결과와 타임라인을 마무리한다.
                self.run_one(paused)
        finally:
            self.elapsed, self.running = self.total_seconds(), False
            self.save_report()
            self.log("종료: " + ", ".join(f"{e.item.name} {e.status}" for e in self.entries))
            self.log(f"결과 모음: {self.report}")

    def run_one(self, entry: Entry, pausable: bool = False) -> None:
        """테스트 하나를 실행하거나 이어서 한다. 어떤 오류가 나도 다음 테스트로 넘어간다."""
        until = None
        self.active = entry
        self.save_report()
        try:
            if entry.run is None:
                steps = entry.item.build(self.stop_event, lambda: entry.run)
                entry.run = TestRun(entry.item.test_name, steps, stop_on_fail=entry.item.stop_on_fail,
                                    stop_event=self.stop_event, watch=entry.item.watch, **self.callbacks)
            self.current = entry.run
            self.on_start(entry.run)
            close_left_menu()
            entry.run.execute(pausable)
            until = entry.run.paused_until
            if until:
                self.log(f"{entry.item.name}: {until:%H:%M:%S} 이후에 이어서 진행합니다. 그동안 다른 테스트를 진행합니다.")
        except Exception as error:
            entry.error = f"{type(error).__name__}: {error}"
            self.log(f"{entry.item.name}을(를) 실행하지 못함\n{traceback.format_exc()}")
        self.active = None
        self.save_report()      # 전체가 끝나기 전에도 끝난 테스트의 판정을 볼 수 있게 한다.
        self.on_done(entry.run, entry.status, until)

    def results(self) -> list:
        return [result for entry in self.entries if entry.run for result in entry.run.results]

    def total_seconds(self) -> float:
        return self.elapsed + (time.monotonic() - self.began if self.running else 0)

    def state(self, entry: Entry) -> tuple[str, str]:
        """결과 모음에 적을 (글자, 색). 실행 중에는 아직 하지 않은 테스트를 NOT_TESTED로 적지 않는다."""
        if entry is self.active:
            return "실행 중", "WARNING"
        if self.running and not entry.finished:
            if entry.run and entry.run.paused_until:
                return f"{entry.run.paused_until:%H:%M} 이후 이어서 진행", "NOT_TESTED"
            return "대기 중", "NOT_TESTED"
        return entry.status, entry.status

    def save_report(self) -> None:
        """결과 모음을 쓰지 못해도 (디스크 부족, 파일 잠김 등) 테스트는 계속한다."""
        try:
            self.write_report()
            self.save_errors.clear()
        except OSError as error:
            self.save_errors[self.report.name] = str(error)
            self.log(f"결과 모음을 저장하지 못함: {error}")

    def write_report(self) -> None:
        """테스트마다 있는 타임라인으로 가는 표. 테스트가 시작하고 끝날 때마다 새로 쓴다."""
        e, rows = html.escape, []
        for number, entry in enumerate(self.entries, start=1):
            state, color = self.state(entry)
            shown = entry.run and (entry.finished or entry.run.paused_until or not self.running)
            link, detail, seconds = "", entry.error, ""
            if shown and (entry.run.folder / "timeline.html").is_file():
                target = Path(os.path.relpath(entry.run.folder / "timeline.html", self.folder)).as_posix()
                link = f'<a href="{e(target)}">타임라인 열기</a>'
            if shown and entry.run.results:
                note = note_of(entry.run.results)
                detail = detail or (f"[{note}] " if note else "") + summary_text(entry.run.results, seconds=False)
                seconds = duration_text(sum(r.seconds for r in entry.run.results), 1)
            rows.append(f"<tr><td>{number}<td>{e(entry.item.name)}<td class={color}>{e(state)}"
                        f"<td>{e(detail)}<td class=n>{seconds}<td>{link}</tr>")
        done = sum(entry.finished and entry is not self.active for entry in self.entries)
        head = f"테스트 {len(self.entries)}개 중 {done}개 완료 · 총 소요 시간 {duration_text(self.total_seconds(), 0)}"
        refresh = ""
        if self.running:
            head += f"<br>실행 중입니다. 이 화면은 {REFRESH_SECONDS}초마다 새로 고쳐집니다. ({datetime.now():%H:%M:%S} 기준)"
            refresh = f'<meta http-equiv=refresh content="{REFRESH_SECONDS}">'
        text = (f"<!DOCTYPE html><html lang=ko><meta charset=utf-8>{refresh}<title>{BATCH_NAME} 결과</title><style>{STYLE}</style>"
                f"<h1>{BATCH_NAME} 결과</h1><p>{head}</p>"
                f"<table><tr><th>#<th>테스트<th>판정<th>내용<th>소요 시간<th>타임라인</tr>{''.join(rows)}</table></html>")
        self.folder.mkdir(parents=True, exist_ok=True)
        fresh = self.report.with_suffix(".tmp")     # 브라우저가 쓰다 만 파일을 읽지 않게 다 쓴 뒤 바꾼다.
        fresh.write_text(text, encoding="utf-8")
        fresh.replace(self.report)


def close_left_menu() -> None:
    """앞 테스트가 실패하면서 남긴 우클릭 메뉴를 닫는다. 메뉴가 없으면 아무 키도 누르지 않는다."""
    from automation import explorer
    explorer.close_menu()
