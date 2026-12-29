"""모든 테스트가 함께 쓰는 단계 실행기.

각 단계 함수는 (판정, 실제 결과)를 돌려준다.
실행기가 시간 측정, 화면 캡처, 로그 기록, 오류 처리를 맡는다.
"""
import threading
import time
import traceback
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import config
from automation import drives
from automation.recorder import Recorder
from automation.screenshot import safe_name, wait_settled

PASS = "PASS"
FAIL = "FAIL"
WARNING = "WARNING"
NOT_TESTED = "NOT_TESTED"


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
    """테스트 한 번의 실행. 결과는 evidence/날짜/시각_테스트명/ 에 저장된다."""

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
        self.folder: Path = (config.EVIDENCE_DIR / now.strftime("%Y-%m-%d")
                             / f"{stamp}_{safe_name(test_name)}")
        self.recorder = Recorder(self.folder, test_name, self.log)
        self.watch = watch
        self.watcher = None
        self.missing = False    # 이 환경에 없는 기능이라 나머지 단계를 실행하지 않음
        self.cleanup = None     # 중단하거나 끝났을 때 한 번 부르는 함수 (따로 실행한 프로그램 정리)
        self.lines: list[str] = []      # 지금까지의 실행 로그
        self.log_lock = threading.Lock()  # 화면 감시 스레드도 같은 로그에 쓴다.

    def log(self, message: str) -> None:
        """화면과 run.log 파일에 함께 기록한다. 비밀번호를 넘기지 말 것."""
        line = f"{datetime.now():%H:%M:%S} {message}"
        with self.log_lock, open(self.folder / "run.log", "a", encoding="utf-8") as file:
            file.write(line + "\n")
            self.lines.append(line)
        self.on_log(line)

    def execute(self) -> list[StepResult]:
        self.folder.mkdir(parents=True, exist_ok=True)
        self.log(f"[{self.test_name}] 시작")
        if self.watch != "tree":    # 기능 모니터링은 사용자가 쓰는 화면을 기록하므로 창을 닫지 않는다.
            self.close_explorers("이전 테스트가 남긴")
        if self.watch:
            from automation.screen_watcher import ScreenWatcher
            self.watcher = ScreenWatcher(self.recorder, save_tree=self.watch == "tree")
            self.watcher.start()
        try:
            self._run_steps()
        finally:
            if self.cleanup:
                try:
                    self.cleanup()
                except Exception:  # 정리에 실패해도 보고서는 남긴다.
                    self.log(traceback.format_exc())
            if self.watcher:
                self.watcher.stop()
            if self.watch != "tree":
                self.close_explorers("테스트가 연", keep_last=True)
            summary = summary_text(self.results)
            path = self.recorder.write_timeline(self.results, summary)
            self.log(f"[{self.test_name}] 종료: {summary}")
            self.log(f"타임라인: {path}")
        return self.results

    def close_explorers(self, which: str, keep_last: bool = False) -> None:
        """테스트가 연 탐색기 창을 닫는다. keep_last: 결과를 볼 수 있게 마지막에 보여 준 창은 남긴다."""
        from automation import explorer
        try:
            count = explorer.close_opened(keep=(explorer.last_window,) if keep_last else ())
        except Exception:  # 창을 닫지 못해도 테스트와 보고서에는 영향을 주지 않는다.
            self.log(traceback.format_exc())
            return
        if count:
            self.log(f"{which} 탐색기 창 {count}개를 닫음" + (" (마지막 창은 남김)" if keep_last else ""))

    def _run_steps(self) -> None:
        skip_reason = ""
        for number, step in enumerate(self.steps, start=1):
            if self.stop_event.is_set():
                skip_reason = "사용자가 중단함"
            first_line = len(self.lines)
            if skip_reason:
                result = StepResult(self.test_name, step.name, step.expected, skip_reason)
            else:
                self.on_step(number, len(self.steps), step.name)
                result = self._run_step(number, step)
                if result.status == FAIL and self.stop_on_fail:
                    skip_reason = f"앞 단계 실패로 미실행 ({step.name})"
                elif self.missing:
                    skip_reason = f"이 환경에 기능이 보이지 않아 미실행 ({step.name})"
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
            result.actual = "사용자가 중단함"  # 판정은 기본값인 NOT_TESTED로 남는다.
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

        if result.status == FAIL and not self.recorder.external:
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
            ("시작", result.started_at), ("걸린 시간", f"{result.seconds:.2f}초"), ("캡처", result.screenshot),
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


def summary_text(results: list[StepResult]) -> str:
    s = summarize(results)
    return (f"전체 {s['total']} · 성공 {s[PASS]} · 실패 {s[FAIL]} · 경고 {s[WARNING]} · "
            f"미실행 {s[NOT_TESTED]} · 성공률 {s['success_rate']}% · {s['seconds']}초")
