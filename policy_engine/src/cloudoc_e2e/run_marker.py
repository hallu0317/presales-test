"""끊긴 실행 대비 기록 파일 — '바꾸기 직전 원래 값'을 results/ 에 적어 두고, 되돌리면 지운다. **서버마다 따로**.

왜(12/10 점검):
- 정책을 계정에 건 채 실행이 강제로 끊기면 다음 실행이 그 정책을 '원래 정책'으로 알고 시작해 영원히 안 되돌렸다
  (정책 묶어 두기·등급 문서 보이게 하기에는 이런 파일이 없었다).
- 있던 파일(링크 공통·문서링크·등급 효과)은 이름에 서버가 없어, 같은 아이디로 200.5·200.7 을 오가면 한 서버의 기록으로
  다른 서버를 되돌릴 수 있었다(12/01 통합정책 칸에서 실제로 일어남 — _total_policy.marker_path).

이름: results/<종류>_<서버>_<아이디>.json (서버 = 접속 주소 끝 두 자리, 예: 200.5). 내용엔 server 도 같이 적는다.
서버 없이 쓰던 옛 파일(<종류>_<아이디>.json)은 어느 서버 것인지 몰라 **읽지 않는다**(남겨 두고 로그만).
"""
from __future__ import annotations

import json
import os
import socket
import time
from pathlib import Path
from typing import Any

from .core.logging_setup import get_logger
from .server_label import label_of

log = get_logger("run_marker")

ROOT = Path(__file__).resolve().parents[2] / "results"


def server_label(settings: Any) -> str:
    """접속 주소에서 서버 이름 — 192.168.200.5 → '200.5', 이름 주소면 그대로. 못 읽으면 ''."""
    label = label_of(str((settings.get("web.base_url") if settings is not None else "") or ""), "")
    return "".join(c if c.isalnum() or c in "-_." else "_" for c in label)


def _safe(s: str) -> str:
    return "".join(c if c.isalnum() or c in "-_" else "_" for c in str(s or "")) or "x"


def path(kind: str, settings: Any, key: str = "") -> Path:
    label = server_label(settings) or "unknown"
    return ROOT / (f"{_safe(kind)}_{label}_{_safe(key)}.json" if key else f"{_safe(kind)}_{label}.json")


def legacy_path(kind: str, key: str) -> Path:
    return ROOT / f"{_safe(kind)}_{_safe(key)}.json"


def write(kind: str, settings: Any, data: dict[str, Any], key: str = "") -> Path:
    p = path(kind, settings, key)
    p.parent.mkdir(parents=True, exist_ok=True)
    body = {**data, "server": server_label(settings), "host": this_host(), "pid": os.getpid(),
            "at": data.get("at") or time.strftime("%Y-%m-%d %H:%M:%S"), "ts": time.time()}
    p.write_text(json.dumps(body, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    return p


def read(kind: str, settings: Any, key: str = "") -> dict[str, Any]:
    """이 서버의 기록. 없거나 깨졌으면 {}. 서버 없는 옛 파일이 있으면 읽지 않고 로그만(어느 서버 것인지 모름)."""
    p = path(kind, settings, key)
    if p.exists():
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except Exception as exc:
            log.warning("끊긴 실행 기록을 못 읽음(%s): %s", p.name, exc)
            return {}
        if data.get("server") and data.get("server") != server_label(settings):
            return {}
        return data
    if key and legacy_path(kind, key).exists():
        log.warning("서버 구분 없는 옛 기록 %s 은 어느 서버 것인지 몰라 쓰지 않음 — 필요하면 사람이 보고 지우세요",
                    legacy_path(kind, key).name)
    return {}


def drop(kind: str, settings: Any, key: str = "") -> None:
    try:
        path(kind, settings, key).unlink(missing_ok=True)
    except OSError as exc:
        log.warning("끊긴 실행 기록 지우기 실패(%s): %s", kind, exc)


def this_host() -> str:
    try:
        return socket.gethostname()
    except Exception:
        return ""


#: 다른 PC 가 쓴 기록은 이만큼 지난 뒤에만 '끊긴 것'으로 본다 — 그 PC 가 지금 도는 중일 수 있다(가장 긴 테스트 약 72분)
OTHER_HOST_STALE_S = 3 * 3600


def leftovers(kind: str, settings: Any) -> list[tuple[Path, dict[str, Any]]]:
    """이 서버의 <종류>_<서버>_*.json 중 **끊긴 실행이 남긴 것** — 이 PC 의 다른(끝난) 프로세스가 쓴 것, 또는 다른 PC 가 쓰고
    3시간 넘게 안 바뀐 것. 지금 프로세스가 쓴 것은 빼다."""
    label = server_label(settings) or "unknown"
    out = []
    for p in sorted(ROOT.glob(f"{_safe(kind)}_{label}_*.json")):
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            continue
        if data.get("server") and data.get("server") != server_label(settings):
            continue
        if data.get("host") == this_host() and data.get("pid") == os.getpid():
            continue
        if data.get("host") and data.get("host") != this_host():
            age = time.time() - float(data.get("ts") or p.stat().st_mtime)
            if age < OTHER_HOST_STALE_S:
                log.info("다른 PC(%s)가 쓴 기록 %s — 아직 도는 중일 수 있어 건드리지 않음(%d분 전)", data.get("host"), p.name, age // 60)
                continue
        out.append((p, data))
    return out
