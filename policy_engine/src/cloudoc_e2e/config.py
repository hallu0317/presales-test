"""실행 설정 로딩.

우선순위: CLI 옵션 > 환경변수 > YAML > 내장 기본값
환경변수는 `CLOUDOC_E2E__<SECTION>__<KEY>` 형태로 중첩 경로를 `__` 로 표현한다.
    예) CLOUDOC_E2E__WINDOWS__TIMEOUTS__DEFAULT=20
"""

from __future__ import annotations

import copy
import getpass
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping
from urllib.parse import urlparse

import yaml

from .core.errors import ConfigError

ENV_PREFIX = "CLOUDOC_E2E__"

DEFAULTS: dict[str, Any] = {
    "run": {
        "product": "Cloudoc",
        "version": "",
        "environment": "local",
        "executed_by": "",
        "server": "",
    },
    "windows": {
        "app": {
            "process": "",
            "window_title_re": ".+",   # Win10 탐색기 제목엔 '파일 탐색기'가 없다(11/30) — 창 종류·폴더로 고른다
            "explorer_path": "",
            "launch_path": "",
            "attach_timeout": 5,
            "launch_timeout": 30,
        },
        "timeouts": {
            "default": 10,
            "dialog": 20,
            "menu": 5,
            "action": 5,
            "poll_interval": 0.3,
        },
        "context_menu": {
            "open_strategy": "message",
            "allow_right_click_fallback": False,
        },
        "capture_on_failure": True,
        "dump_tree_on_failure": True,
        "dump_tree_depth": 6,
    },
    "web": {
        "base_url": "",
        "login_path": "/",
        "paths": {"admin": "", "user": ""},
        "ignore_https_errors": True,
        "headless": True,
        "timeout": 15000,
        "auth_dir": ".auth",
    },
    "report": {
        "output_dir": "results",
        "per_test_file": True,
        "pretty": True,
    },
    "test_data": {
        "target_file": "",
        "approver": "",
        "request_title": "",
        "reason": "",
        "view_password": "",
    },
}


@dataclass
class Timeouts:
    default: float = 10.0
    dialog: float = 20.0
    menu: float = 5.0
    action: float = 5.0
    poll_interval: float = 0.3


@dataclass
class Settings:
    """설정 트리에 대한 얇은 래퍼. `settings.get("windows.timeouts.default")`."""

    data: dict[str, Any] = field(default_factory=dict)
    source: str = "<defaults>"

    # --- 조회 -------------------------------------------------------------
    def get(self, path: str, default: Any = None) -> Any:
        node: Any = self.data
        for part in path.split("."):
            if not isinstance(node, Mapping) or part not in node:
                return default
            node = node[part]
        return node

    def require(self, path: str) -> Any:
        value = self.get(path, _MISSING)
        if value is _MISSING or value in ("", None):
            raise ConfigError(f"설정값이 비어 있습니다: {path} ({self.source})")
        return value

    def section(self, path: str) -> dict[str, Any]:
        value = self.get(path, {})
        return dict(value) if isinstance(value, Mapping) else {}

    # --- 파생 값 -----------------------------------------------------------
    @property
    def timeouts(self) -> Timeouts:
        raw = self.section("windows.timeouts")
        return Timeouts(
            default=float(raw.get("default", 10)),
            dialog=float(raw.get("dialog", 20)),
            menu=float(raw.get("menu", 5)),
            action=float(raw.get("action", 5)),
            poll_interval=float(raw.get("poll_interval", 0.3)),
        )

    @property
    def executed_by(self) -> str:
        value = str(self.get("run.executed_by") or "").strip()
        if value:
            return value
        try:
            return getpass.getuser()
        except Exception:  # pragma: no cover - 환경에 따라 실패 가능
            return "unknown"

    @property
    def server(self) -> str:
        """대상 서버. `run.server` 가 있으면 그 값, 없으면 실제 접속 주소(web.base_url)의 호스트.

        서버마다 문서·그룹·정책이 달라(200.5 ≠ 200.7) 결과를 서버별로 구분해야 한다."""
        value = str(self.get("run.server") or "").strip()
        if value:
            return value
        return urlparse(str(self.get("web.base_url") or "")).hostname or ""

    def run_metadata(self) -> dict[str, Any]:
        return {
            "product": self.get("run.product", "Cloudoc"),
            "version": self.get("run.version", ""),
            "environment": self.get("run.environment", "local"),
            "executed_by": self.executed_by,
            "server": self.server,
        }

    # --- 조립 -------------------------------------------------------------
    def override(self, overrides: Mapping[str, Any]) -> "Settings":
        """`{"test_data.approver": "홍길동"}` 형태의 평면 오버라이드를 적용한다."""
        data = copy.deepcopy(self.data)
        for path, value in overrides.items():
            if value is None:
                continue
            _set_path(data, path.split("."), value)
        return Settings(data=data, source=self.source)


_MISSING = object()


def load_settings(path: str | Path | None = None, server: str | None = None) -> Settings:
    """설정을 읽는다. 병합 순서: 기본값 → settings.yaml → settings.local.yaml → 서버 파일 → 환경변수.

    `server` 를 주면 같은 폴더의 `settings.server-<server>.yaml` 을 위에 얹는다(예: "200.5").
    기준 서버(200.7)가 아닌 서버에서 일부 기능만 돌릴 때 — 환경변수를 매번 넣거나 VM 전체를
    바꾸지 않고(같은 VM 에서 200.7 테스트도 돈다) 명령에 `--server 200.5` 만 붙인다.
    """
    data = copy.deepcopy(DEFAULTS)
    source = "<defaults>"

    if path is not None:
        file_path = Path(path)
        if not file_path.exists():
            raise ConfigError(f"설정 파일이 없습니다: {file_path}")
        _deep_merge(data, _read_yaml_mapping(file_path))
        source = str(file_path)

        # 장비별 덮어쓰기: 같은 폴더의 settings.local.yaml(gitignore, 커밋 안 함).
        # 팀 공유 settings.yaml 을 안 건드리고 이 장비에서만 값을 바꾼다
        # (예: explorer_path, 계정/세션 이름). 있으면 공유 설정 위에 병합한다.
        local_path = file_path.with_name(f"{file_path.stem}.local{file_path.suffix}")
        if local_path.exists():
            _deep_merge(data, _read_yaml_mapping(local_path))
            source = f"{source} + {local_path.name}"

        if server:
            # ★ 공유 서버 파일 + **그 서버용 내 값**(settings.local.server-<이름>.yaml)을 같이 얹고,
            #   그 서버에 안 적은 내 값(문서함·계정 등)은 **비운다** — 안 그러면 settings.local.yaml 의
            #   기준 서버(200.7) 값을 빌려 쓴다. 10/15 실측: `--server 200.5` 인데 문서함이 200.7 의
            #   'NETIDQA\품질보증팀' 으로 잡혀 테스트 5건이 전부 setup 에서 깨졌다.
            #   스크립트(apply_server_env)는 이미 server_profile 을 거쳐 같은 규칙으로 돌고 있었다.
            from .server_profile import overrides as _server_overrides

            server_path = file_path.with_name(f"{file_path.stem}.server-{server}{file_path.suffix}")
            if not server_path.exists():
                raise ConfigError(f"서버 설정 파일이 없습니다: {server_path}")
            try:
                flat = _server_overrides(server, config_dir=file_path.parent)
            except FileNotFoundError as exc:
                raise ConfigError(str(exc)) from None
            for dotted, value in flat.items():
                _set_dotted(data, dotted, value)
            personal = file_path.with_name(f"{file_path.stem}.local.server-{server}{file_path.suffix}")
            source = f"{source} + {server_path.name}" + (f" + {personal.name}" if personal.exists() else "")

    env_overrides = _env_overrides()
    if env_overrides:
        _deep_merge(data, env_overrides)
        source = f"{source} + env"

    return Settings(data=data, source=source)


def _set_dotted(data: dict[str, Any], dotted: str, value: Any) -> None:
    """'windows.app.explorer_path' 같은 점 경로에 값을 넣는다(없는 단계는 만든다)."""
    parts = dotted.split(".")
    node = data
    for part in parts[:-1]:
        nxt = node.get(part)
        if not isinstance(nxt, dict):
            nxt = {}
            node[part] = nxt
        node = nxt
    node[parts[-1]] = value


def _read_yaml_mapping(file_path: Path) -> Mapping[str, Any]:
    """YAML 파일을 읽어 최상위 매핑으로 돌려준다. 매핑이 아니면 ConfigError."""
    with file_path.open(encoding="utf-8") as fh:
        loaded = yaml.safe_load(fh) or {}
    if not isinstance(loaded, Mapping):
        raise ConfigError(f"설정 파일 최상위는 매핑이어야 합니다: {file_path}")
    return loaded


def _env_overrides() -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, raw in os.environ.items():
        if not key.startswith(ENV_PREFIX):
            continue
        parts = [p.lower() for p in key[len(ENV_PREFIX):].split("__") if p]
        if not parts:
            continue
        _set_path(result, parts, _coerce(raw))
    return result


def _coerce(raw: str) -> Any:
    lowered = raw.strip().lower()
    if lowered in {"true", "yes", "on"}:
        return True
    if lowered in {"false", "no", "off"}:
        return False
    # ★ 11/25 팀원 PC(200.5): 서버 파일 값은 환경변수로 넘어오는데 폴더 번호 '00001'·등급 코드 '02' 가 1·2 가 됐다
    #   → 관리자 트리에서 노드를 못 찾음. 0 으로 시작하는 숫자는 번호·코드라 글자 그대로 둔다(숫자 0 하나는 숫자).
    stripped = raw.strip()
    if len(stripped) > 1 and stripped.startswith("0") and stripped.isdigit():
        return stripped
    try:
        return int(raw)
    except ValueError:
        pass
    try:
        return float(raw)
    except ValueError:
        return raw


def _set_path(target: dict[str, Any], parts: list[str], value: Any) -> None:
    node = target
    for part in parts[:-1]:
        nxt = node.get(part)
        if not isinstance(nxt, dict):
            nxt = {}
            node[part] = nxt
        node = nxt
    node[parts[-1]] = value


def _deep_merge(base: dict[str, Any], incoming: Mapping[str, Any]) -> None:
    for key, value in incoming.items():
        if isinstance(value, Mapping) and isinstance(base.get(key), dict):
            _deep_merge(base[key], value)
        else:
            base[key] = copy.deepcopy(value) if isinstance(value, (dict, list)) else value
