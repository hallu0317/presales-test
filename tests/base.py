"""모든 테스트가 함께 쓰는 단계 실행기.

각 단계 함수는 (판정, 실제 결과)를 돌려준다.
실행기가 시간 측정, 화면 캡처, 로그 기록, 오류 처리를 맡는다.
"""
import sys
import threading
import time
import traceback
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import config
from automation import drives
from automation.recorder import Recorder, append_lines, duration_text
from automation.screenshot import safe_name, wait_settled

PASS = "PASS"
FAIL = "FAIL"
WARNING = "WARNING"
NOT_TESTED = "NOT_TESTED"
STOPPED = "사용자가 중단함"


class StopRequested(Exception):
    """단계 실행 중에 사용자가 중단을 요청함."""


class StepFailed(Exception):
    """원인이 분명한 실패. 예: raise StepFailed("복사 실패", "클립보드가 바뀌지 않음")"""

    def __init__(self, cause: str, message: str):
        super().__init__(message)
        self.cause = cause


def require_box(spec, setting: str, boxes=drives.WORK) -> Path:
    """설정의 경로가 알맞은 문서함에 있는지 확인하고 이 PC의 실제 경로를 돌려준다. boxes: 허용하는 문서함 이름"""
    names = " 또는 ".join(boxes)
    if not str(spec).strip():
        raise StepFailed("테스트 경로 오류", f"config_local.py의 {setting}이(가) 비어 있음. {names}의 경로를 적으세요")
    path = drives.resolve(spec)
    if not path.drive or not Path(path.anchor).exists():
        raise StepFailed("드라이브 없음", f"{setting}의 문서함을 찾지 못함: {spec}. 연결된 드라이브: {drives.describe()}. "
                         "ClouDoc 로그인 상태와 문서함 이름을 확인하세요")
    box = drives.box_of(path)
    if not any(drives.same_name(box, name) for name in boxes):
        raise StepFailed("테스트 경로 오류", f"{setting}은(는) {names}의 경로여야 함: {spec} (지금은 {box or '이름 없는 드라이브'})")
    return path


def result_root() -> Path:
    """결과를 저장할 폴더(config.py의 RESULT_FOLDER)의 실제 경로. 드라이브가 없으면 엉뚱한 곳에 만들지 않게 멈춘다."""
    path = drives.resolve(config.RESULT_FOLDER)
    if not path.drive or not Path(path.anchor).exists():
        raise StepFailed("드라이브 없음", f"결과를 저장할 문서함을 찾지 못함: {config.RESULT_FOLDER}. 연결된 드라이브: {drives.describe()}. "
                         "ClouDoc에 로그인했는지 확인하세요")
    return path


def check_result_folder() -> Path:
    """테스트를 시작하기 전에 결과를 정말 저장할 수 있는지 확인한다. 폴더는 만들어져도 파일은 막힐 수 있어 파일까지 써 본다."""
    root = result_root()
    probe = root / f"저장확인_{datetime.now():%H%M%S%f}.txt"
    try:
        root.mkdir(parents=True, exist_ok=True)
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
    except OSError as error:
        raise StepFailed("결과 저장 불가", f"결과를 저장할 수 없음: {root} ({error.strerror or error}).\n\n"
                         f"로컬저장금지를 적용했다면 관리자가 이 프로그램({Path(sys.executable).name})을 정책에 허용해야 합니다. "
                         "허용한 뒤 ClouDoc에서 정책을 새로고침하세요. 허용되어 있다면 폴더의 쓰기 권한을 확인하세요") from error
    return root


class FeatureMissing(Exception):
    """이 환경에 기능이 보이지 않음. 모듈이나 권한이 꺼진 것일 수 있어 FAIL이 아니라 WARNING으로 남기고 멈춘다."""

    def __init__(self, cause: str, message: str):
        super().__init__(message)
        self.cause = cause


@dataclass
class Step:
    """실행할 단계 하나."""
    name: str
    expected: str
    action: Callable[[], tuple]
    # 오래 기다리는 단계만 쓴다: 기다림이 끝나는 시각. '테스트 선택실행'은 그때까지 다른 테스트를 먼저 진행한다.
    ready_at: Callable[[], datetime] | None = None
    # 중단됐을 때 기다리는 단계(ready_at)로 돌아가 다시 해도 되는 단계. (읽기만 하는 단계)
    repeatable: bool = False


@dataclass
class StepResult:
    """단계 하나의 결과. 5단계에서 이 내용을 보고서에 그대로 사용한다."""
    test_name: str
    step_name: str
    expected: str
    actual: str = ""
    status: str = NOT_TESTED
    started_at: str = ""
    seconds: float = 0.0
    screenshot: str = ""
    error: str = ""
    cause: str = ""     # 실패 원인 분류 (README의 표 참고)
    log: str = ""       # 이 단계를 실행하는 동안의 실행 로그


class TestRun:
    """테스트 한 번의 실행. 결과는 RESULT_FOLDER/날짜/시각_테스트명/ 에 저장된다."""

    def __init__(self, test_name: str, steps: list[Step], *, stop_on_fail: bool = True,
                 stop_event: threading.Event | None = None,
                 watch: str = "",
                 on_log: Callable[[str], None] = print,
                 on_step: Callable[[int, int, str], None] = lambda *_: None,
                 on_result: Callable[[StepResult], None] = lambda _: None,
                 on_notice: Callable[[str, bool], None] = lambda *_: None):
        """watch: ""=화면 감시 안 함, "screen"=화면 전환을 글로 기록, "tree"=창 캡처와 UI 구조까지 저장"""
        self.test_name = test_name
        self.steps = steps
        self.stop_on_fail = stop_on_fail
        self.stop_event = stop_event or threading.Event()
        self.on_log, self.on_step, self.on_result = on_log, on_step, on_result
        self.on_notice = on_notice      # 안내 팝업: (글자, 새로 띄울지). 글자가 비면 닫는다.
        self.results: list[StepResult] = []
        now = datetime.now()
        # 밀리초까지 넣어 연속 실행해도 폴더가 겹치지 않게 한다.
        stamp = now.strftime("%H%M%S_%f")[:-3]
        self.folder: Path = (result_root() / now.strftime("%Y-%m-%d")
                             / f"{stamp}_{safe_name(test_name)}")
        self.save_errors: dict[str, str] = {}   # 저장하지 못한 파일 → 이유. 나중에 저장되면 지운다.
        self.recorder = Recorder(self.folder, test_name, self.log, self.save_errors)
        self.watch = watch
        self.recorder.clean = config.CLEAR_SCREEN and watch != "tree"
        self.watcher = None
        self.missing = False    # 이 환경에 없는 기능이라 나머지 단계를 실행하지 않음
        self.skip_reason = ""   # 나머지 단계를 실행하지 않는 이유
        self.paused_until: datetime | None = None       # 기다리는 단계 앞에서 멈췄으면 이어서 할 시각
        self.cleanup = None     # 중단하거나 끝났을 때 한 번 부르는 함수 (따로 실행한 프로그램 정리)
        self.lines: list[str] = []      # 지금까지의 실행 로그
        self.unsaved: list[str] = []    # 아직 run.log에 쓰지 못한 줄
        self.log_lock = threading.Lock()  # 화면 감시 스레드도 같은 로그에 쓴다.

    def log(self, message: str) -> None:
        """화면과 run.log 파일에 함께 기록한다. 비밀번호를 넘기지 말 것."""
        line = f"{datetime.now():%H:%M:%S} {message}"
        with self.log_lock:
            self.lines.append(line)
            self.unsaved.append(line)
            append_lines(self.folder / "run.log", self.unsaved, self.save_errors)
        self.on_log(line)

    def execute(self, pausable: bool = False) -> list[StepResult]:
        """단계를 차례로 실행한다.

        pausable: 오래 기다리는 단계(ready_at) 앞에서 멈추고 paused_until을 정한 뒤 돌아온다.
        다시 부르면 남은 단계부터 이어서 실행하며, 결과는 같은 폴더와 타임라인에 쌓인다.
        """
        self.paused_until = None
        self.folder.mkdir(parents=True, exist_ok=True)
        self.log(f"[{self.test_name}] {'이어서 진행' if self.results else '시작'}")
        if self.watch != "tree":    # 기능 모니터링은 사용자가 쓰는 화면을 기록하므로 창을 닫지 않는다.
            self.close_explorers("이전 테스트가 남긴")
        if self.watch:
            from automation.screen_watcher import ScreenWatcher
            self.watcher = ScreenWatcher(self.recorder, save_tree=self.watch == "tree")
            self.watcher.start()
        try:
            self._run_steps(pausable)
        finally:
            if self.cleanup and not self.paused_until:
                try:
                    self.cleanup()
                except Exception:  # 정리에 실패해도 보고서는 남긴다.
                    self.log(traceback.format_exc())
            if self.watcher:
                self.watcher.stop()
            if self.watch != "tree":
                self.close_explorers("테스트가 연")
            summary = summary_text(self.results)
            path = self.folder / "timeline.html"
            try:
                self.recorder.write_timeline(self.results, summary)
                self.save_errors.pop(path.name, None)
            except OSError as error:    # 결과를 저장하지 못해도 화면의 판정은 남기고, 끝난 뒤 알린다.
                self.save_errors[path.name] = str(error)
            state = f"{self.paused_until:%H:%M:%S}까지 멈춤" if self.paused_until else "종료"
            self.log(f"[{self.test_name}] {state}: {summary}")
            self.log(f"타임라인: {self.save_errors.get(path.name) or path}")
        return self.results

    @property
    def interrupted(self) -> bool:
        """사용자가 중단해 끝까지 하지 못했는지."""
        return any(r.status == NOT_TESTED and r.actual == STOPPED for r in self.results)

    def rewind(self) -> bool:
        """중단된 실행을 기다리는 단계 앞으로 되돌린다. 그럴 수 없어 처음부터 다시 해야 하면 False."""
        stopped = next((n for n, r in enumerate(self.results) if r.actual == STOPPED), None)
        waiting = next((n for n, s in enumerate(self.steps) if s.ready_at), None)
        if stopped is None or waiting is None or stopped < waiting or not self.steps[stopped].repeatable:
            return False
        del self.results[waiting:]
        self.skip_reason = ""
        self.paused_until = self.steps[waiting].ready_at()
        return True

    @property
    def completed(self) -> bool:
        """모든 단계의 판정이 나왔는지. 사용자가 중단했거나 멈춰 둔 실행은 완료가 아니다."""
        return bool(self.steps) and len(self.results) == len(self.steps) and not self.interrupted

    def close_explorers(self, which: str) -> None:
        """테스트가 연 탐색기 창을 모두 닫는다. 사용자가 직접 연 창은 닫지 않는다."""
        from automation import explorer
        try:
            count, left = explorer.close_all()
        except Exception:  # 창을 닫지 못해도 테스트와 보고서에는 영향을 주지 않는다.
            self.log(traceback.format_exc())
            return
        if count:
            self.log(f"{which} 탐색기 창 {count}개를 닫음")
        if left:
            self.log(f"{which} 탐색기 창 {left}개는 대화상자가 열려 있어 닫지 않음")

    def _run_steps(self, pausable: bool) -> None:
        done = len(self.results)        # 멈췄다가 이어서 하면 이미 끝난 단계는 건너뛴다.
        for number, step in enumerate(self.steps[done:], start=done + 1):
            if self.stop_event.is_set():
                self.skip_reason = STOPPED
            if pausable and step.ready_at and not self.skip_reason and step.ready_at() > datetime.now():
                self.paused_until = step.ready_at()
                return
            first_line = len(self.lines)
            if self.skip_reason:
                result = StepResult(self.test_name, step.name, step.expected, self.skip_reason)
            else:
                self.on_step(number, len(self.steps), step.name)
                result = self._run_step(number, step)
                if result.status == FAIL and self.stop_on_fail:
                    self.skip_reason = f"앞 단계 실패로 미실행 ({step.name})"
                elif self.missing:
                    self.skip_reason = f"이 환경에 기능이 보이지 않아 미실행 ({step.name})"
            self.results.append(result)
            cause = f"[{result.cause}] " if result.cause else ""
            self.log(f"{result.status:<10} {step.name} - {cause}{result.actual}")
            result.log = "\n".join(self.lines[first_line:])
            self.on_result(result)

    def _run_step(self, number: int, step: Step) -> StepResult:
        result = StepResult(self.test_name, step.name, step.expected,
                            started_at=datetime.now().isoformat(sep=" ", timespec="seconds"))
        self.recorder.start_step(f"{number:02d}{step.name}")
        self.recorder.record("단계 시작", step.name, step.expected)
        start = time.perf_counter()
        try:
            # 단계 함수는 (판정, 실제 결과) 또는 (판정, 실제 결과, 원인)을 돌려준다.
            result.status, result.actual, *cause = step.action()
            result.cause = cause[0] if cause else ""
        except StopRequested:
            result.actual = STOPPED  # 판정은 기본값인 NOT_TESTED로 남는다.
        except StepFailed as error:
            result.status, result.cause, result.actual = FAIL, error.cause, str(error)
        except FeatureMissing as error:
            result.status, result.cause, result.actual = WARNING, error.cause, str(error)
            self.missing = True
        except Exception as error:  # 어떤 오류든 FAIL로 남기고 프로그램은 계속 살아 있게 한다.
            result.status, result.cause = FAIL, "예상하지 못한 오류"
            result.actual = "실행 중 오류 발생"
            result.error = f"{type(error).__name__}: {error}"
            self.log(traceback.format_exc())
        result.seconds = round(time.perf_counter() - start, 2)

        if result.status == FAIL and not self.recorder.external and not self.recorder.proved:
            wait_settled(3)  # 늦게 그려지는 창이나 오류 팝업까지 증빙에 담는다.
            self.recorder.failure()
        if result.status == PASS and self.recorder.shot_error:  # 증빙이 없으면 PASS로 확정하지 않는다.
            result.status, result.cause = WARNING, "증빙 화면 없음"
            result.actual += f" ({self.recorder.shot_error})"

        reason = " / ".join(x for x in (result.cause, result.error) if x)
        event = self.recorder.record("단계 종료", step.name, result.actual, result.status, reason)
        if result.status == FAIL and self.watcher:
            self.watcher.save_failure_tree(event.number)
        if self.recorder.step_shot:
            result.screenshot = str(self.folder / self.recorder.step_shot)
        return result


def detail_text(result: StepResult, folder: Path) -> str:
    """단계 하나의 전체 내용과 관련 로그. 메일이나 메신저에 그대로 붙여넣을 수 있는 글자로 만든다."""
    head = [("테스트", result.test_name), ("단계", result.step_name), ("판정", result.status), ("원인", result.cause),
            ("시작", result.started_at), ("걸린 시간", duration_text(result.seconds)), ("캡처", result.screenshot),
            ("결과 폴더", str(folder))]
    parts = ["\n".join(f"{name}: {value}" for name, value in head if value),
             f"[기대 결과]\n{result.expected}", f"[실제 결과]\n{result.actual}"]
    if result.error:
        parts.append(f"[오류]\n{result.error}")
    parts.append(f"[관련 로그]\n{result.log or '없음'}")
    return "\n\n".join(parts) + "\n"


def summarize(results: list[StepResult]) -> dict:
    """건수, 성공률, 소요 시간 집계. 성공률 = PASS / 전체 (미실행도 분모에 포함)."""
    counts = {s: sum(r.status == s for r in results) for s in (PASS, FAIL, WARNING, NOT_TESTED)}
    total = len(results)
    return {"total": total, **counts,
            "success_rate": round(counts[PASS] / total * 100, 1) if total else 0.0,
            "seconds": round(sum(r.seconds for r in results), 2)}


def overall(results: list[StepResult]) -> str:
    """테스트 하나의 판정. 단계 중 가장 나쁜 판정을 따른다."""
    statuses = {r.status for r in results}
    return next((s for s in (FAIL, WARNING, NOT_TESTED) if s in statuses), PASS if statuses else NOT_TESTED)


def note_of(results: list[StepResult]) -> str:
    """실패는 아니지만 나머지 단계를 하지 않은 이유. 예: '정책 미적용'. 확인한 단계가 PASS와 함께 원인을 남긴 경우다."""
    return next((r.cause for r in results if r.status == PASS and r.cause), "")


def summary_text(results: list[StepResult], seconds: bool = True) -> str:
    s = summarize(results)
    return (f"전체 {s['total']} · 성공 {s[PASS]} · 실패 {s[FAIL]} · 경고 {s[WARNING]} · "
            f"미실행 {s[NOT_TESTED]} · 성공률 {s['success_rate']}%" + (f" · {duration_text(s['seconds'])}" if seconds else ""))
