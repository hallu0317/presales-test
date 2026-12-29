"""결과 데이터 모델.

JSON 스키마는 대시보드(mcloudoc-qa-dashboard) 연동을 염두에 두고 설계했다.
  - testcase.reference : 대시보드 TestCase.reference(TC 번호)
  - testcase.parameter : TestParameter.number(pN)
  - steps[]            : 실행 절차 단위 결과
연동 시점에는 이 JSON 을 그대로 POST 하거나 적재 스크립트에 넘기면 된다.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Any

SCHEMA_VERSION = "1.0"


class Status:
    PASSED = "passed"
    FAILED = "failed"
    SKIPPED = "skipped"
    ERROR = "error"
    RUNNING = "running"


def utcnow() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


@dataclass
class ErrorInfo:
    type: str
    message: str
    traceback: str = ""

    @classmethod
    def from_exception(cls, exc: BaseException, include_traceback: bool = True) -> "ErrorInfo":
        import traceback as tb

        return cls(
            type=type(exc).__name__,
            message=str(exc),
            traceback="".join(tb.format_exception(type(exc), exc, exc.__traceback__))
            if include_traceback
            else "",
        )


@dataclass
class StepResult:
    name: str
    status: str = Status.RUNNING
    started_at: str = field(default_factory=utcnow)
    finished_at: str | None = None
    duration_ms: int = 0
    #: 스텝이 실제로 관측한 값(메뉴 항목 목록, 승인권자 목록 등)
    data: dict[str, Any] = field(default_factory=dict)
    error: ErrorInfo | None = None

    def to_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        if self.error is None:
            payload.pop("error")
        return payload


@dataclass
class TestCaseRef:
    """대시보드 TC 와 연결하기 위한 식별자."""

    reference: str = ""
    parameter: int | None = None
    title: str = ""
    feature: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {k: v for k, v in asdict(self).items() if v not in ("", None)}


@dataclass
class TestResult:
    nodeid: str
    name: str
    status: str = Status.RUNNING
    started_at: str = field(default_factory=utcnow)
    finished_at: str | None = None
    duration_ms: int = 0
    markers: list[str] = field(default_factory=list)
    testcase: TestCaseRef = field(default_factory=TestCaseRef)
    steps: list[StepResult] = field(default_factory=list)
    #: 테스트가 남기고 싶은 임의의 관측값
    data: dict[str, Any] = field(default_factory=dict)
    #: 스크린샷, UIA 트리 덤프 등 파일 경로
    artifacts: list[dict[str, str]] = field(default_factory=list)
    error: ErrorInfo | None = None
    #: skip 된 이유(왜 검사를 못 했나). skip 은 통과가 아니라 "검사 안 됨"이라 이유가 꼭 남아야 한다.
    skip_reason: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "nodeid": self.nodeid,
            "name": self.name,
            "status": self.status,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "duration_ms": self.duration_ms,
            "markers": self.markers,
            "testcase": self.testcase.to_dict(),
            "steps": [s.to_dict() for s in self.steps],
            "data": self.data,
            "artifacts": self.artifacts,
            **({"error": asdict(self.error)} if self.error else {}),
            **({"skip_reason": self.skip_reason} if self.skip_reason else {}),
        }


@dataclass
class RunResult:
    run_id: str
    started_at: str = field(default_factory=utcnow)
    finished_at: str | None = None
    duration_ms: int = 0
    schema_version: str = SCHEMA_VERSION
    metadata: dict[str, Any] = field(default_factory=dict)
    tests: list[TestResult] = field(default_factory=list)
    #: 정식 회귀용(--strict-skip): skip 이 하나라도 있으면 **실행 전체**를 실패로 본다.
    #: 테스트별 상태는 그대로 skipped(사실 기록) — 실행 판정만 바뀐다.
    strict_skip: bool = False

    @property
    def summary(self) -> dict[str, int]:
        counts = {Status.PASSED: 0, Status.FAILED: 0, Status.SKIPPED: 0, Status.ERROR: 0}
        for test in self.tests:
            counts[test.status] = counts.get(test.status, 0) + 1
        counts["total"] = len(self.tests)
        return counts

    @property
    def status(self) -> str:
        summary = self.summary
        if summary.get(Status.ERROR):
            return Status.ERROR
        if summary.get(Status.FAILED):
            return Status.FAILED
        if self.strict_skip and summary.get(Status.SKIPPED):
            return Status.FAILED
        if summary.get("total", 0) == 0:
            return Status.SKIPPED
        return Status.PASSED

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "run_id": self.run_id,
            "status": self.status,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "duration_ms": self.duration_ms,
            "metadata": self.metadata,
            "summary": self.summary,
            "tests": [t.to_dict() for t in self.tests],
        }
