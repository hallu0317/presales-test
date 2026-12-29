"""결과 JSON 저장.

출력 레이아웃
    results/
      20260911-103500-a1b2/
        run.json                      실행 전체 요약 + 모든 테스트
        tests/<nodeid>.json           테스트 1건(선택)
        artifacts/<nodeid>/*.png|txt  증적
      latest.json                     가장 최근 run.json 사본
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any

from ..core.logging_setup import get_logger
from .model import RunResult, TestResult

log = get_logger("reporter")


class JsonReporter:
    def __init__(self, output_dir: Path, pretty: bool = True, per_test_file: bool = True):
        self.output_dir = Path(output_dir)
        self.pretty = pretty
        self.per_test_file = per_test_file

    # --- 저장 --------------------------------------------------------------
    def write_test(self, test: TestResult) -> Path | None:
        if not self.per_test_file:
            return None
        target = self.output_dir / "tests" / f"{_safe(test.nodeid)}.json"
        return _dump(target, test.to_dict(), self.pretty)

    def write_run(self, run: RunResult, also_latest: bool = True) -> Path:
        payload = run.to_dict()
        path = _dump(self.output_dir / "run.json", payload, self.pretty)
        if also_latest:
            _dump(self.output_dir.parent / "latest.json", payload, self.pretty)
        log.info("결과 JSON 저장: %s", path)
        return path


def _dump(path: Path, payload: dict[str, Any], pretty: bool) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(payload, ensure_ascii=False, indent=2 if pretty else None, default=str)
    # 원자적 교체: 실행 중 파일을 읽는 도구(대시보드 수집기 등)와의 경합 방지
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    # 10/12: 다른 프로세스(프로그램 화면이 15초마다 latest.json 을 읽음 — VM 공유 폴더면 더 오래 잡힘)가 열고 있으면
    # Windows 에서 교체가 WinError 5 로 거부된다 → 잠깐씩 다시 시도, 그래도 안 되면 결과 기록은 살리고 경고만.
    for attempt in range(10):
        try:
            os.replace(tmp, path)
            return path
        except PermissionError:
            time.sleep(0.3)
    try:
        path.write_text(text, encoding="utf-8")
        tmp.unlink(missing_ok=True)
    except OSError as exc:
        log.warning("결과 파일 교체 실패(다른 프로그램이 열고 있음) — %s 에 남김: %s", tmp.name, exc)
    return path


def _safe(nodeid: str) -> str:
    return "".join(ch if ch.isalnum() or ch in "-_." else "_" for ch in nodeid)[:120]
