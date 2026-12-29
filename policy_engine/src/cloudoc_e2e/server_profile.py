"""서버 고르기(200.7 기준 / 200.5 …) — 서버별 값을 환경변수(CLOUDOC_E2E__…)로 얹는다.

config.load_settings 는 환경변수를 **마지막에** 얹으므로, 여기서 환경변수를 만들어 두면 테스트·스크립트·프로그램 화면이
같은 방식으로 그 서버 값을 쓴다(config.py 를 고치지 않고).

  config/settings.server-<이름>.yaml          그 서버의 공용 값(주소·로그인 기록 폴더·서버 고유 대상) — git 에 올림
  config/settings.local.server-<이름>.yaml    그 서버에서 쓰는 **내** 값(문서함 경로·내 계정 등) — git 제외

나중 것이 이긴다: 공용 서버 값 < 내 서버 값. 목록 값은 환경변수로 못 넘겨서 빈 목록만 빈 값("")으로 넘긴다
(서버 파일에서 '이 서버에선 쓰지 마'를 표시하는 용도 — 비어 있으면 테스트가 건너뛴다).

**내 값(PERSONAL_FIELDS)은 서버마다 따로다.** 다른 서버에서 안 적은 칸은 빈 값으로 넘겨, 밑에 깔린
settings.local.yaml(기준 서버 = 200.7 의 내 값)을 빌려 쓰지 않는다 — 10/13 전엔 200.5 에서 비운 문서함·승인권자가
200.7 값으로 채워져 그 서버 값으로 돌 수 있었다. 비어 있으면 테스트는 건너뛴다(PreconditionNotMet).
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Mapping

ROOT = Path(__file__).resolve().parents[2]
CONFIG_DIR = ROOT / "config"
ENV_PREFIX = "CLOUDOC_E2E__"
DEFAULT_SERVER = "기준"

#: '내 설정' 칸 → 그 값을 쓰는 설정 경로들. 프로그램 화면(scripts/app_server.FIELDS)도 이 목록을 쓴다.
PERSONAL_FIELDS: dict[str, tuple[str, ...]] = {
    "explorer_path": ("windows.app.explorer_path",),
    "login": ("test_data.deploy.login", "test_data.self_approve.login", "test_data.doclink.login",
              "test_data.grade_approver.diagnose_login"),
    "dept": ("test_data.deploy.dept", "test_data.self_approve.dept", "test_data.doclink.dept"),
    "approver": ("test_data.approver", "test_data.batch_approval.approver", "test_data.change_request.approver",
                 "test_data.link_share.approver", "test_data.doclink.approver", "test_data.drm_export.other_approver"),
    "recipient": ("test_data.link_share.recipient",),
    "my_email": ("test_data.doclink.otp_email",),
    "grade_approver": ("test_data.export_grade.approvers.security",),
    "privacy_approver": ("test_data.export_grade.approvers.privacy",),
}


def servers(config_dir: Path = CONFIG_DIR) -> list[str]:
    """기준(settings.yaml) + settings.server-<이름>.yaml 마다 하나."""
    names = sorted(p.name[len("settings.server-"):-len(".yaml")] for p in config_dir.glob("settings.server-*.yaml"))
    return [DEFAULT_SERVER, *names]


def personal_file(server: str, config_dir: Path = CONFIG_DIR) -> Path:
    return config_dir / f"settings.local.server-{server}.yaml"


def _flatten(prefix: list[str], node: Any, out: dict[str, Any]) -> None:
    if isinstance(node, Mapping):
        for k, v in node.items():
            _flatten([*prefix, str(k)], v, out)
    elif isinstance(node, list):
        if not node:
            out[".".join(prefix)] = ""      # 빈 목록 = 이 서버에선 비워 둠
    else:
        out[".".join(prefix)] = "" if node is None else node


def overrides(server: str | None, config_dir: Path = CONFIG_DIR) -> dict[str, Any]:
    """그 서버의 값(점 경로 → 값). 기준 서버면 빈 dict."""
    if not server or server == DEFAULT_SERVER:
        return {}
    import yaml
    shared = config_dir / f"settings.server-{server}.yaml"
    if not shared.exists():
        raise FileNotFoundError(f"서버 설정 파일이 없습니다: {shared}")
    out: dict[str, Any] = {}
    for path in (shared, personal_file(server, config_dir)):
        if path.exists():
            _flatten([], yaml.safe_load(path.read_text(encoding="utf-8")) or {}, out)
    for paths in PERSONAL_FIELDS.values():   # 이 서버에 안 적은 내 값은 비움(기준 서버 값을 빌리지 않음)
        for dotted in paths:
            out.setdefault(dotted, "")
    return out


def overrides_personal(server: str | None, config_dir: Path = CONFIG_DIR) -> dict[str, Any]:
    """그 서버에서 쓰는 '내' 값만(settings.local.server-<이름>.yaml). 화면에 '이 서버용으로 적은 것'을 보여 줄 때."""
    if not server or server == DEFAULT_SERVER:
        return {}
    import yaml
    path = personal_file(server, config_dir)
    out: dict[str, Any] = {}
    if path.exists():
        _flatten([], yaml.safe_load(path.read_text(encoding="utf-8")) or {}, out)
    return out


def env_for(server: str | None, base: Mapping[str, str] | None = None, config_dir: Path = CONFIG_DIR) -> dict[str, str]:
    """자식 프로세스 환경 — 예전 서버 값(CLOUDOC_E2E__…)은 지우고 이 서버 값을 넣는다."""
    env = {k: v for k, v in dict(os.environ if base is None else base).items() if not k.startswith(ENV_PREFIX)}
    for dotted, value in overrides(server, config_dir).items():
        env[ENV_PREFIX + "__".join(p.upper() for p in dotted.split("."))] = str(value)
    return env


def apply_server_env(server: str | None) -> None:
    """이 프로세스에 서버 값을 얹는다(스크립트의 --server). load_settings 를 부르기 전에."""
    if not server or server == DEFAULT_SERVER:
        return
    for key in [k for k in os.environ if k.startswith(ENV_PREFIX)]:
        os.environ.pop(key)
    os.environ.update({k: v for k, v in env_for(server).items() if k.startswith(ENV_PREFIX)})
