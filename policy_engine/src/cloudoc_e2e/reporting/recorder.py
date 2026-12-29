"""테스트 실행 기록기.

테스트 본문에서 스텝 경계를 선언하면 결과 JSON 의 steps[] 가 채워진다.

    with recorder.step("승인권자 리스트 읽기") as step:
        approvers = dialog.get_approvers()
        step.data["approvers"] = [a.to_dict() for a in approvers]
"""

from __future__ import annotations

import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

from ..core.errors import PreconditionNotMet
from ..core.logging_setup import get_logger
from .model import ErrorInfo, RunResult, StepResult, Status, TestCaseRef, TestResult, utcnow

log = get_logger("recorder")


class TestRecorder:
    """테스트 1건의 기록."""

    def __init__(self, result: TestResult, artifact_dir: Path):
        self.result = result
        self.artifact_dir = artifact_dir
        self._t0 = time.monotonic()

    # --- 스텝 --------------------------------------------------------------
    @contextmanager
    def step(self, name: str) -> Iterator[StepResult]:
        entry = StepResult(name=name)
        self.result.steps.append(entry)
        started = time.monotonic()
        log.info("[step] %s", name)
        try:
            yield entry
        except BaseException as exc:
            # 환경 데이터 문제(전제조건)와 제품 결함을 결과에서 구분한다.
            if isinstance(exc, PreconditionNotMet) or type(exc).__name__ == "Skipped":
                entry.status = Status.SKIPPED
                entry.data["reason"] = str(exc)
            else:
                entry.status = Status.FAILED
                entry.error = ErrorInfo.from_exception(exc)
            raise
        else:
            entry.status = Status.PASSED
        finally:
            entry.finished_at = utcnow()
            entry.duration_ms = int((time.monotonic() - started) * 1000)
            mark = {Status.PASSED: "[ok]", Status.SKIPPED: "[skip]"}.get(entry.status, "[fail]")
            log.info("%s %s (%dms)", mark, name, entry.duration_ms)

    def skip_step(self, name: str, reason: str) -> None:
        entry = StepResult(name=name, status=Status.SKIPPED, data={"reason": reason})
        entry.finished_at = utcnow()
        self.result.steps.append(entry)

    # --- 부가 정보 ---------------------------------------------------------
    def record(self, key: str, value: Any) -> None:
        """테스트 수준 관측값을 남긴다."""
        self.result.data[key] = value

    #: 칸 결과 — Pass / Fail / N/T(확인 못 함 — 이유) / N/A(해당 없음 — 이유) / 기록(판정 없이 본 값만)
    CELL_RESULTS = ("pass", "fail", "nt", "na", "record")

    def cell(self, item: str, expected: str, actual: Any = "", result: str | bool | None = None, *,
             group: str = "", reason: str = "") -> dict[str, Any]:
        """TC 표의 한 칸(10/14 — 한 테스트 안에서 여러 칸을 확인하면 칸마다 결과가 보이게).

        item=테스트 항목(그 칸에서 하는 일), expected=기대결과, actual=실제로 본 것, result=True/False 면 pass/fail,
        None 이면 'record'(측정 — 판정 없음). group=구분(설정 값·케이스). 판정 전에 남긴다 — assert 가 먼저 터지면
        뒤 칸은 기록이 없어 결과 화면에서 N/T(확인 못 함)로 보인다."""
        if isinstance(result, bool):
            res = "pass" if result else "fail"
        else:
            res = str(result or "record")
        # ★ 11/16: '기록'에 이유를 단 칸 = 확인하려다 못 한 칸(이력 없음·창 못 엶·값 못 읽음 — '…(기록만)' 54곳).
        #   '기록'은 위 줄로 모을 때 판정에서 빠져 형제 Pass 만으로 위 줄이 Pass 가 됐다 → N/T 로 남긴다.
        #   이유 없는 '기록'(목록·값을 그대로 보이는 관찰 칸)은 그대로.
        if res == "record" and reason:
            res = "nt"
        if res not in self.CELL_RESULTS:
            raise ValueError(f"칸 결과는 {self.CELL_RESULTS} 중 하나: {res!r}")
        entry = {"group": group, "item": item, "expected": expected,
                 "actual": actual if isinstance(actual, (str, int, float, bool)) or actual is None else str(actual),
                 "result": res}
        if reason:
            entry["reason"] = reason
        self.result.data.setdefault("cells", []).append(entry)
        log.info("[칸] %s%s → %s%s%s", f"{group} · " if group else "", item, res, self.known_tag(res, reason),
                 self.fail_actual(res, entry["actual"]))
        raw = self.raw_actual(entry["actual"])
        if raw and res in ("fail", "nt"):
            log.warning("[칸 실제값이 측정 조각] %s — %s 이 보임. 사람이 읽는 문장으로 바꿔 주세요(docs/testing.md '칸 실제값')",
                        item, raw)
        return entry

    #: 칸 실제값에 남으면 사람이 못 읽는 프로그램 값(12/15 사용자 '실패 이유가 왜 저렇게 나와')
    _RAW_ACTUAL = (("True/False/None", r"\b(?:True|False|None)\b"), ("{…} 자료", r"\{'[^{}]*'\s*:"),
                   ("파이썬 목록 [(…)]·[[…]]", r"\[\(|\[\["), ("빈 따옴표 ''", r"(?<![\w'])''(?![\w'])"))

    @classmethod
    def raw_actual(cls, actual: Any) -> str:
        """칸 실제값에 프로그램 값이 남았으면 그 종류('True/False/None, {…} 자료'), 없으면 ''."""
        import re
        t = str(actual or "")
        return ", ".join(name for name, pat in cls._RAW_ACTUAL if re.search(pat, t))

    @staticmethod
    def fail_actual(res: str, actual: Any) -> str:
        """Fail 칸이면 ' — 실제: <이번 실행에서 본 것, 한 줄 90자>' — 실행 화면 실패 목록이 번호(#31)만이 아니라 **어떻게 동작했는지**를
        보이게(11/03 사용자). 기대와 다름 문서의 설명(과거 관찰)이 아니라 그 실행의 측정값."""
        if res != "fail" or actual in (None, ""):
            return ""
        text = " ".join(str(actual).split())
        return f" — 실제: {text[:90]}{'…' if len(text) > 90 else ''}"

    @staticmethod
    def known_tag(res: str, reason: str) -> str:
        """Fail 칸이 이미 아는 것이면 로그 꼬리표 — 실행 화면 실패 목록이 '자동화 고장'과 '제품이 기대와 다름'을 가른다(11/03).
        이유에 'expected_mismatch #N'(기대와 다름 — 결함 판정 보류) 또는 '알려진 결함'이 있을 때만. 판정(Fail)은 그대로."""
        import re
        if res != "fail" or not reason:
            return ""
        # ★ 12/02 문서 점검: 결함으로 확정된 칸(#37·#42·#45·#46)은 이유에 옛 번호도 같이 적혀 '(기대와 다름 #N — 판정 보류)'로 보였다
        #   → '알려진 결함'이 있으면 그게 먼저(번호는 이유 글에 그대로 남음)
        if "알려진 결함" in reason:
            return " (알려진 결함)"
        m = re.search(r"expected_mismatch(?:\.md)?\s*#(\d+)", reason)
        if m:
            return f" (기대와 다름 #{m.group(1)})"
        return " (알려진 결함)" if "알려진 결함" in reason else ""

    def note_row(self, item: str, expected: str, actual: Any = "", result: str | bool | None = None, *,
                 group: str = "", reason: str = "") -> dict[str, Any]:
        """테스트 본래 결과와 별도로 TC 표에 덧붙는 줄(10/14) — 예: 첫 신청이 막혔다 다시 해서 된 경우를 숨기지 않는다.
        cell() 과 같은 모양이지만 data['tc_notes'] 에 쌓여, 칸 기록이 없는 테스트의 케이스 줄을 가리지 않는다."""
        entry = self.cell(item, expected, actual, result, group=group, reason=reason)
        self.result.data["cells"].remove(entry)
        if not self.result.data["cells"]:
            del self.result.data["cells"]
        self.result.data.setdefault("tc_notes", []).append(entry)
        return entry

    def bind_testcase(
        self,
        reference: str = "",
        parameter: int | None = None,
        title: str = "",
        feature: str = "",
    ) -> None:
        """대시보드 TC 와 연결할 식별자를 지정한다."""
        self.result.testcase = TestCaseRef(
            reference=reference, parameter=parameter, title=title, feature=feature
        )

    def attach(self, path: str | Path, kind: str = "file", note: str = "") -> None:
        entry = {"kind": kind, "path": str(path)}
        if note:
            entry["note"] = note
        self.result.artifacts.append(entry)

    def attach_text(self, filename: str, content: str, kind: str = "text") -> Path:
        """텍스트 증적(예: UIA 트리 덤프)을 파일로 남기고 등록한다."""
        self.artifact_dir.mkdir(parents=True, exist_ok=True)
        path = self.artifact_dir / filename
        path.write_text(content, encoding="utf-8")
        self.attach(path, kind=kind)
        return path

    def artifact_path(self, filename: str) -> Path:
        self.artifact_dir.mkdir(parents=True, exist_ok=True)
        return self.artifact_dir / filename

    # --- 종료 --------------------------------------------------------------
    def finish(self, status: str, error: BaseException | None = None) -> TestResult:
        self.result.status = status
        self.result.finished_at = utcnow()
        self.result.duration_ms = int((time.monotonic() - self._t0) * 1000)
        if error is not None and self.result.error is None:
            self.result.error = ErrorInfo.from_exception(error)
        return self.result


class RunRecorder:
    """실행(세션) 전체의 기록."""

    def __init__(self, run_id: str, output_dir: Path, metadata: dict[str, Any] | None = None):
        self.run = RunResult(run_id=run_id, metadata=metadata or {})
        self.output_dir = output_dir
        self._t0 = time.monotonic()

    def new_test(self, nodeid: str, name: str, markers: list[str] | None = None) -> TestRecorder:
        result = TestResult(nodeid=nodeid, name=name, markers=markers or [])
        self.run.tests.append(result)
        return TestRecorder(result, artifact_dir=self.output_dir / "artifacts" / _safe(nodeid))

    def finish(self) -> RunResult:
        self.run.finished_at = utcnow()
        self.run.duration_ms = int((time.monotonic() - self._t0) * 1000)
        return self.run


def _safe(nodeid: str) -> str:
    keep = []
    for ch in nodeid:
        keep.append(ch if ch.isalnum() or ch in "-_." else "_")
    return "".join(keep)[:120]
