"""자동화 정책 세팅 **기준(baseline)** — 저장해 둔 '완벽한 세팅'과 서버의 지금 정책을 칸마다 비교한다(11/30 사용자).

왜: 자동화가 기대는 정책(통합정책 Autotest_matrix 와 그 하위 반출 'Autotest'·자가승인·변경·등급 정책 등)을 다른 테스터가 개인
테스트 중에 손으로 바꾸면, 테스트는 **자기가 바꿀 칸만** 읽기 때문에 세팅이 깨진 줄 모르고 돌아 틀린 실패·틀린 Pass 가 나온다.
계정 전용 사본(반출 tests/e2e/_export_copy.py · 외부DRM _drm_policy.own_drm_policy)도 원본을 그대로 복사하므로 원본이 깨지면 같이 깨진다.

흐름:
  ① 사람: VM 에서 `python scripts/policy_baseline.py --save` (읽기만) → config/policy_baseline/<서버>.json
     → 내용을 보고 '완벽한 세팅이 맞다'고 확인하면 `--confirm` (확인 전 기준은 비교·기록만, 테스트를 N/T 로 돌리지 않음)
  ② 실행: 그 실행에서 관리자 세션이 처음 열릴 때 한 번 읽어 비교(session_check) → run.json metadata.policy_baseline · run.log ·
     결과 화면 맨 위 띠
  ③ 바뀐 정책을 쓰는 테스트는 N/T + '정책 세팅이 바뀌어 확인 못 함(어느 칸)'(reason_for) · 계정 전용 사본은 만든 직후 기준으로 맞춰
     그대로 돈다(align — 원본은 안 건드림)

칸 = 정책 값 화면의 **이름 있는 입력 전부**(라디오·체크·선택·글자, 등급 권한 표의 '<등급>,<작업>' 체크 포함 — 고른 정책 id 대신 보이는
이름) + 정책을 고를 때 서버가 준 **값 묶음(dataPack) 전부**('data:<키>' — 화면에 없는 세부값, 예 보안등급 등급별 세부 SLvApproveTypeCustom).
정책 자신의 id·이름·날짜와 화면 칸과 겹치는 값은 뺀다(raw_fields). 그래도 실행마다 바뀌는 칸이 있으면 기준 파일 "ignore" 에 적는다.
"""
from __future__ import annotations

import json
import re
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable

from .core.errors import PreconditionNotMet
from .core.logging_setup import get_logger

log = get_logger("policy_baseline")

PROJECT_ROOT = Path(__file__).resolve().parents[2]
BASELINE_DIR = PROJECT_ROOT / "config" / "policy_baseline"

#: 계정 전용 사본 이름 머리(반출 E2E_반출_<아이디> · 외부DRM E2E_외부DRM_<아이디> …) — 통합정책 칸에 남은 건 지난 실행이 남긴 것
COPY_PREFIX = "E2E_"

#: 기준을 잡는 정책들 — (열쇠, 화면에 보일 이름). 이름은 실행 때 설정·통합정책 칸에서 찾는다(targets_from_settings).
TARGET_TITLES: dict[str, str] = {
    "total": "자동화 통합정책",
    "export": "반출 정책",
    "drm": "외부DRM 반출신청 정책",
    "self_approve": "자가승인 정책",
    "change_grade": "보안등급 변경 정책",
    "change_retention": "보존기한 변경 정책",
    "grade_allow": "등급 권한 기준 정책",
    "grade_write": "등급 권한 쓰기 정책",
}

#: 변경 정책 전용 이름 — tests/e2e/_change_premise.DEFAULT_POLICY 와 같은 값(설정 test_data.change_policy.<kind>.policy 로 바꿈)
CHANGE_DEFAULTS = {"grade": "Autotest_chg_sec", "retention": "Autotest_chg_ret"}

#: 통합정책 관리 화면 칸 — 외부DRM 반출신청 정책(tests/e2e/_drm_policy 와 같은 칸)
DRM_SLOT = "external_drm_policy"


class PolicyBaselineChanged(PreconditionNotMet):
    """정책 세팅이 기준과 달라 결과를 믿을 수 없음 — 실패·통과로 세지 않고 N/T(건너뜀)."""


# --------------------------------------------------------------------------
# 서버·파일
# --------------------------------------------------------------------------
def server_label(base_url: str) -> str:
    """https://192.168.200.7:8443 → 200.7 (scripts/screen_map.server_label 과 같은 규칙 — 결과 화면·화면 지도와 같은 이름)."""
    from .server_label import label_of
    return label_of(base_url)


def baseline_path(settings: Any) -> Path:
    override = str(settings.get("policy_baseline.path") or "").strip()
    if override:
        p = Path(override)
        return p if p.is_absolute() else PROJECT_ROOT / p
    return BASELINE_DIR / f"{server_label(str(settings.get('web.base_url') or ''))}.json"


def load_baseline(path: Path) -> dict | None:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def save_baseline(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1, sort_keys=False), encoding="utf-8")


# --------------------------------------------------------------------------
# 대상 정책
# --------------------------------------------------------------------------
def targets_from_settings(settings: Any) -> list[dict[str, str]]:
    """설정에 이름이 있는 자동화 전용 정책 → [{key, title, name}]. 외부DRM 은 통합정책 칸에서 찾으므로 여기 없다(read_all 이 채움).
    빈 이름은 뺀다(그 서버에 그 정책을 안 쓰는 것)."""
    out: list[dict[str, str]] = []

    def add(key: str, name: Any) -> None:
        name = str(name or "").strip()
        if name and not any(t["key"] == key for t in out):
            out.append({"key": key, "title": TARGET_TITLES[key], "name": name})

    add("total", settings.get("test_data.deploy.total_policy"))
    add("export", settings.get("test_data.policy_name"))
    add("self_approve", settings.get("test_data.self_approve.policy_name"))
    for kind in ("grade", "retention"):
        cfg = settings.get(f"test_data.change_policy.{kind}") or {}
        add(f"change_{kind}", (cfg.get("policy") if isinstance(cfg, dict) else "") or CHANGE_DEFAULTS[kind])
    from .flows.grade_visibility import BASE_POLICY
    eff = settings.get("test_data.grade_permission_effect") or {}
    add("grade_allow", (eff.get("base_policy") if isinstance(eff, dict) else "") or BASE_POLICY)
    add("grade_write", settings.get("test_data.grade_permission.policy_name"))
    return out


def page_for(admin: Any, key: str) -> Any:
    """열쇠 → 그 정책 값 화면(Page Object)."""
    if key == "total":
        from .web.pages.total_policy_mgmt_page import TotalPolicyMgmtPage
        return TotalPolicyMgmtPage(admin.page, admin.settings)
    if key == "export":
        return admin.policy
    if key == "drm":
        return admin.drm_export_policy
    if key == "self_approve":
        return admin.self_approve
    if key.startswith("change_"):
        return admin.change_policy(key.removeprefix("change_"))
    if key in ("grade_allow", "grade_write"):
        return admin.secure_level_permission
    raise ValueError(f"모르는 기준 정책 열쇠: {key}")


def read_one(admin: Any, key: str, name: str) -> dict[str, Any]:
    """정책 하나의 칸 전부 → {name, values, labels} 또는 {name, error}."""
    page = page_for(admin, key)
    try:
        page.open()
        if not page.is_accessible():
            return {"name": name, "error": "화면 접근 불가(관리자 세션) — save_login --as admin"}
        snap = page.snapshot(name=name)
        return {"name": name, "values": snap["values"], "labels": snap.get("labels") or {}}
    except PreconditionNotMet as exc:
        return {"name": name, "error": str(exc)[:300]}
    except Exception as exc:   # noqa: BLE001 - 정책 하나를 못 읽어도 나머지는 본다
        return {"name": name, "error": f"{type(exc).__name__}: {exc}"[:300]}


def drm_name_from_total(total_snap: dict) -> str:
    """통합정책 칸에 걸린 외부DRM 반출신청 정책 이름. 안 씀·계정 사본(지난 실행이 남김)이면 ''."""
    name = str(((total_snap or {}).get("values") or {}).get(DRM_SLOT) or "").strip()
    if not name or name.startswith(COPY_PREFIX) or "사용안" in name.replace(" ", ""):
        return ""
    return name


def read_all(admin: Any, targets: list[dict[str, str]]) -> dict[str, dict]:
    """대상 정책을 차례로 읽는다(읽기만). targets 에 drm 이 없고 total 이 있으면 통합정책 칸에서 외부DRM 정책을 찾아 같이 읽는다."""
    out: dict[str, dict] = {}
    for t in targets:
        out[t["key"]] = {"title": t.get("title") or TARGET_TITLES.get(t["key"], t["key"]), **read_one(admin, t["key"], t["name"])}
        log.info("[정책 기준] %s '%s' 읽음 — %s", out[t["key"]]["title"], t["name"],
                 out[t["key"]].get("error") or f"칸 {len(out[t['key']].get('values') or {})}개")
    if "drm" not in out and "total" in out:
        drm = drm_name_from_total(out["total"])
        if drm:
            out["drm"] = {"title": TARGET_TITLES["drm"], **read_one(admin, "drm", drm)}
    return out


# --------------------------------------------------------------------------
# 칸 모으기(순수 함수 — 단위 검사)
# --------------------------------------------------------------------------
_VOLATILE_KEY = re.compile(r"(date|time|regdt|moddt|upddt)$|^(reg|mod|upd)", re.I)


def _norm(key: str) -> str:
    return re.sub(r"[^0-9a-z]", "", key.lower())


def raw_fields(data: Any, *, own_id: str = "", own_name: str = "", form_keys: Iterable[str] = (),
               option_values: Iterable[str] = (), mapped: Iterable[str] = ()) -> dict[str, str]:
    """정책을 고를 때 서버가 준 값 묶음(dataPack) → {'data:<키>': 글자}. 화면 칸과 겹치거나 실행마다 바뀌는 것은 뺀다:
    - 정책 자신의 id·이름(사본은 다르다) · 날짜/시각 키
    - 화면 칸과 같은 이름(밑줄·대소문자 무시)이거나 datapack_map 에 있는 키(화면 칸으로 이미 비교)
    - 값이 화면 선택 칸의 선택지 값(정책 id) — 화면 칸이 그 이름으로 이미 비교한다(서버마다·다시 만들면 id 가 바뀜)"""
    if isinstance(data, list):
        data = data[0] if data and isinstance(data[0], dict) else {}
    if not isinstance(data, dict):
        return {}
    if isinstance(data.get("list"), list) and data["list"] and isinstance(data["list"][0], dict):
        data = data["list"][0]
    forms = {_norm(k) for k in form_keys}
    opts = {str(v) for v in option_values if str(v)}
    skip = set(mapped)
    out: dict[str, str] = {}
    for k, v in data.items():
        if k in skip or _norm(k) in forms or _VOLATILE_KEY.search(k):
            continue
        text = json.dumps(v, ensure_ascii=False, sort_keys=True) if isinstance(v, (dict, list)) else ("" if v is None else str(v))
        if text and (text in (own_id, own_name) or text in opts):
            continue
        out[f"data:{k}"] = text
    return out


# --------------------------------------------------------------------------
# 비교
# --------------------------------------------------------------------------
def compare(base: dict[str, dict], now: dict[str, dict], ignore: Iterable[str] = ()) -> dict[str, list[dict]]:
    """기준 ↔ 지금 → {'changes': [...], 'notes': [...], 'errors': [...]}.
    change = {key, title, policy, field, label, expected, actual}.
    - 기준에 있는 칸이 지금 다르거나 없으면 change. 지금만 있는 칸(제품 새 버전 등)은 무시
    - 통합정책 칸에 계정 사본(E2E_…)이 걸려 있으면 notes(지난 실행이 남긴 것 — 반출·외부DRM 테스트가 시작할 때 되돌림)
    - 기준 정책을 못 읽었으면 errors(바뀐 것으로 세지 않음 — 읽기 실패는 환경 문제), 정책이 목록에 없으면 change('정책' 칸)
    ignore: 'data:Key' · 'export:approve_type' · 'approve_type' 꼴(그 칸을 비교에서 뺌)."""
    ign = set(ignore)
    changes: list[dict] = []
    notes: list[dict] = []
    errors: list[dict] = []
    for key, b in base.items():
        title = b.get("title") or TARGET_TITLES.get(key, key)
        policy = b.get("name") or ""
        cur = now.get(key)
        if cur is None:
            continue   # 이번에 안 읽은 정책(대상 아님)
        if cur.get("error"):
            if "목록에 없" in cur["error"]:
                changes.append({"key": key, "title": title, "policy": policy, "field": "(정책)", "label": "정책",
                                "expected": "있음", "actual": "없음"})
            else:
                errors.append({"key": key, "title": title, "policy": policy, "error": cur["error"]})
            continue
        labels = {**(b.get("labels") or {}), **(cur.get("labels") or {})}
        have = cur.get("values") or {}
        for field, want in (b.get("values") or {}).items():
            if field in ign or f"{key}:{field}" in ign:
                continue
            got = have.get(field)
            if got == want:
                continue
            row = {"key": key, "title": title, "policy": policy, "field": field, "label": labels.get(field) or field,
                   "expected": want, "actual": "(칸 없음)" if got is None else got}
            if key == "total" and isinstance(got, str) and got.startswith(COPY_PREFIX) and not str(want).startswith(COPY_PREFIX):
                notes.append({**row, "note": "지난 실행이 남긴 계정 사본 — 반출·외부DRM 테스트가 시작할 때 원래 정책으로 되돌림"})
                continue
            changes.append(row)
    return {"changes": changes, "notes": notes, "errors": errors}


def _show(v: Any) -> str:
    v = "" if v is None else str(v)
    return {"": "(빈 값)", "on": "체크", "off": "해제"}.get(v, v if len(v) <= 60 else v[:57] + "…")


def describe(change: dict) -> str:
    """"'Autotest' 용량 제한: limit → 0" 꼴 한 줄."""
    field = str(change.get("field") or "")
    if field == "(정책)":
        return f"{change.get('title')} '{change.get('policy')}' 이 목록에 없음"
    label = str(change.get("label") or field)
    if re.fullmatch(r"[^,]+,[^,]+", field) and field.split(",")[1] not in label:   # 등급 권한 표 '<등급>,<작업>' — 줄 머리글 + 작업
        label = f"{label} {field.split(',')[1]}"
    return f"'{change.get('policy')}' {label}: {_show(change.get('expected'))} → {_show(change.get('actual'))}"


def summary(changes: list[dict], limit: int = 5) -> str:
    if not changes:
        return ""
    text = " · ".join(describe(c) for c in changes[:limit])
    return text + (f" 외 {len(changes) - limit}칸" if len(changes) > limit else "")


# --------------------------------------------------------------------------
# 실행 상태(세션 점검 결과) — 테스트가 reason_for 로 묻는다
# --------------------------------------------------------------------------
_STATE: dict[str, Any] = {}


def set_state(result: dict | None) -> None:
    _STATE.clear()
    if result:
        _STATE.update(result)


def state() -> dict[str, Any]:
    return dict(_STATE)


def changes_for(keys: Iterable[str], *, ignore_fields: dict[str, Iterable[str]] | None = None,
                only_prefix: dict[str, str] | None = None) -> list[dict]:
    """이번 실행 점검에서 바뀐 칸 중 keys(정책 열쇠)에 든 것. 기준이 확정(confirmed) 안 됐으면 [] — 확인 전엔 N/T 로 돌리지 않는다."""
    if not _STATE.get("confirmed"):
        return []
    keys = set(keys)
    ign = {k: set(v) for k, v in (ignore_fields or {}).items()}
    pre = only_prefix or {}
    out = []
    for c in _STATE.get("changes") or []:
        k = c.get("key")
        if k not in keys or c.get("field") in ign.get(k, ()):
            continue
        if k in pre and c.get("field") != "(정책)" and not str(c.get("field") or "").startswith(pre[k]):
            continue
        out.append(c)
    return out


def reason_for(keys: Iterable[str], **kw: Any) -> str:
    """바뀐 칸이 있으면 N/T 이유 글, 없으면 ''."""
    got = changes_for(keys, **kw)
    if not got:
        return ""
    return f"정책 세팅이 바뀌어 확인 못 함({summary(got)}) — 기준: {_STATE.get('path_name') or '정책 기준 파일'}"


def require_unchanged(keys: Iterable[str], **kw: Any) -> None:
    """바뀐 칸이 있으면 PolicyBaselineChanged(→ N/T)."""
    why = reason_for(keys, **kw)
    if why:
        raise PolicyBaselineChanged(why)


def grade_row_changes(entry: dict | None, grade: str, row: dict[str, bool], *, policy: str = "") -> list[dict]:
    """등급 권한 표 한 줄(row = {작업: 금지?}) ↔ 기준 항목의 '<등급>,<작업>' 칸(on = 금지). 기준이 없거나 그 칸이 기준에 없으면 안 셈."""
    vals = (entry or {}).get("values") or {}
    labels = (entry or {}).get("labels") or {}
    out = []
    for act, blocked in row.items():
        field = f"{grade},{act}"
        if field not in vals:
            continue
        got = "on" if blocked else "off"
        if vals[field] != got:
            out.append({"key": "grade_allow", "title": TARGET_TITLES["grade_allow"], "policy": policy or (entry or {}).get("name", ""),
                        "field": field, "label": labels.get(field) or f"{grade}등급 {act} 금지", "expected": vals[field], "actual": got})
    return out


def base_entry(key: str) -> dict | None:
    """이번 실행에서 읽은 기준 파일의 그 정책 항목(확정된 기준일 때만)."""
    if not _STATE.get("confirmed"):
        return None
    return ((_STATE.get("baseline") or {}).get("policies") or {}).get(key)


# --------------------------------------------------------------------------
# 실행 시작 점검
# --------------------------------------------------------------------------
def session_check(admin: Any, settings: Any) -> dict[str, Any]:
    """기준 파일이 있으면 기준 정책을 읽어 비교하고 실행 상태에 둔다(읽기만). 결과 dict(run.json metadata.policy_baseline 용)."""
    path = baseline_path(settings)
    base = load_baseline(path)
    if not base or not base.get("policies"):
        res = {"server": server_label(str(settings.get("web.base_url") or "")), "baseline": None,
               "message": f"정책 기준 파일이 없어 비교 안 함({path.name}) — VM 에서 python scripts/policy_baseline.py --save"}
        set_state({**res, "confirmed": False})
        log.info("[정책 기준] %s", res["message"])
        return res
    targets = [{"key": k, "title": v.get("title") or TARGET_TITLES.get(k, k), "name": v.get("name") or ""}
               for k, v in base["policies"].items() if v.get("name")]
    now = read_all(admin, targets)
    cmp = compare(base["policies"], now, base.get("ignore") or [])
    res = {"server": base.get("server") or server_label(str(settings.get("web.base_url") or "")),
           "path_name": f"config/policy_baseline/{path.name}", "confirmed": bool(base.get("confirmed")),
           "saved_at": base.get("saved_at") or "", "checked_at": datetime.now().isoformat(timespec="seconds"),
           "changes": cmp["changes"], "notes": cmp["notes"], "errors": cmp["errors"]}
    set_state({**res, "baseline": base})
    if cmp["changes"]:
        lead = "정책 세팅이 기준과 달라요" + ("" if res["confirmed"] else "(기준 미확정 — 기록만)")
        log.warning("[정책 기준] %s — %d칸: %s", lead, len(cmp["changes"]), summary(cmp["changes"], 20))
        for c in cmp["changes"]:
            log.warning("[정책 기준]   %s", describe(c))
    else:
        log.info("[정책 기준] 기준과 같음(%s, 정책 %d개)", res["path_name"], len(now))
    for n in cmp["notes"]:
        log.info("[정책 기준] 참고: %s — %s", describe(n), n.get("note"))
    for e in cmp["errors"]:
        log.warning("[정책 기준] '%s' 을 못 읽어 비교 못 함: %s", e.get("policy"), e.get("error"))
    return res


# --------------------------------------------------------------------------
# 계정 전용 사본 맞추기
# --------------------------------------------------------------------------
def align(page: Any, name: str, entry: dict | None, *, allow_write: bool, keep: Iterable[str] = ()) -> dict[str, Any]:
    """정책 `name`(계정 전용 사본)의 칸을 기준 항목(entry)과 같게 맞춘다 — 다른 칸만 화면에서 바꾸고 [적용] → 다시 읽어 확인.
    keep: 맞추지 않을 칸(테스트가 따로 정하는 칸). 화면에 없는 'data:' 칸은 못 맞춤 → left.
    → {before: [바뀐 칸 글], fixed: [...], left: [못 맞춘 칸 글]}. 기준이 없으면 {skipped}."""
    if not entry or not entry.get("values"):
        return {"skipped": "확정된 정책 기준 없음"}
    keep = set(keep)
    want = {k: v for k, v in entry["values"].items() if k not in keep}
    labels = entry.get("labels") or {}

    def diffs() -> dict[str, tuple[str, Any]]:
        page.open()
        snap = page.snapshot(name=name)
        have = snap["values"]
        return {k: (v, have.get(k)) for k, v in want.items() if have.get(k) != v}

    def text(d: dict[str, tuple[str, Any]]) -> list[str]:
        return [describe({"policy": name, "label": labels.get(k) or k, "field": k, "expected": v, "actual": "(칸 없음)" if g is None else g})
                for k, (v, g) in d.items()]

    before = diffs()
    out: dict[str, Any] = {"policy": name, "before": text(before)}
    if not before:
        return out
    settable = {k: v for k, (v, g) in before.items() if not k.startswith("data:") and g is not None}
    if not allow_write:
        out["dryrun"] = True
        out["left"] = out["before"]
        return out
    if settable:
        out["set"] = page.set_form_values(settable, allow_write=True)
        out["saved"] = page.apply(allow_write=True)
    after = diffs()
    out["fixed"] = [t for k, t in zip(before, out["before"]) if k not in after]
    out["left"] = text(after)
    log.info("[정책 기준] 사본 '%s' 을 기준으로 맞춤: 고침 %d칸 · 남음 %s", name, len(out["fixed"]), out["left"] or "없음")
    return out


# --------------------------------------------------------------------------
# 다른 서버 기준과 비교(읽기만, 11/30 사용자 — 200.7 확정 기준 ↔ 200.5 지금 값, scripts/policy_baseline.py --compare-to)
# --------------------------------------------------------------------------
_GRADE_CELL = re.compile(r"([^,]+),([^,]+)")
_AUTOMATION_NAME = re.compile(r"^(Autotest|E2E_)")
_NO_POLICY = re.compile(r"사용\s*안\s*함|지정\s*하지\s*않음|^$")


def is_automation_name(name: str) -> bool:
    return bool(_AUTOMATION_NAME.match(name or ""))


def compare_servers(src_policies: dict[str, dict], dst_now: dict[str, dict]) -> dict[str, Any]:
    """기준 서버 기준(src_policies) ↔ 이 서버 지금 값(dst_now — read_all 결과). **읽기만** — 아무것도 바꾸지 않는다.
    서버마다 원래 다른 것은 같은 값으로 치거나 자리를 맞추고, 맞출 수 없으면 '비교 못 함 + 이유':
    - 정책 이름: 자동화 정책끼리(열쇠가 같은 정책)는 이 서버 이름으로 바꿔 비교. 통합정책 모듈 칸에 자동화 정책이 아닌 정책이 걸려
      값이 다르면 같은 역할인지 모르니 비교 못 함('정책 사용안함'끼리는 비교)
    - 등급 권한 칸 '<등급>,<작업>': 등급 코드가 이 서버에 없으면 줄 머리글(등급 이름)이 같은 줄의 같은 작업 칸과
    - 정책 id·이름·날짜는 칸 모을 때 이미 뺐다(raw_fields)
    → {policies: [{key, title, src_name, dst_name, same, diffs: [{field, label, src, dst}], uncomparable: [{field, label, src, dst, why}]}],
       missing: [{key, title, why}]}"""
    names = {str(e.get("name") or ""): str((dst_now.get(k) or {}).get("name") or "") for k, e in src_policies.items()
             if e.get("name") and (dst_now.get(k) or {}).get("name")}
    out: dict[str, Any] = {"policies": [], "missing": []}
    for key, entry in src_policies.items():
        title = entry.get("title") or TARGET_TITLES.get(key, key)
        cur = dst_now.get(key)
        if not cur or cur.get("error"):
            out["missing"].append({"key": key, "title": title, "src_name": entry.get("name"),
                                   "why": (cur or {}).get("error") or "이 서버에서 이 정책을 못 찾음(설정·통합정책 칸에 없음)"})
            continue
        now, labels_src, labels_now = cur.get("values") or {}, entry.get("labels") or {}, cur.get("labels") or {}
        rep = {"key": key, "title": title, "src_name": entry.get("name"), "dst_name": cur.get("name"),
               "same": 0, "diffs": [], "uncomparable": []}
        for field, want in (entry.get("values") or {}).items():
            label = labels_src.get(field) or labels_now.get(field) or field
            dst = field
            m = _GRADE_CELL.fullmatch(field)
            if m:
                label = f"{label} {m.group(2)}" if m.group(2) not in label else label
                if field not in now and labels_src.get(field):
                    dst = next((k for k in now if (mm := _GRADE_CELL.fullmatch(k)) and mm.group(2) == m.group(2)
                                and labels_now.get(k) == labels_src[field]), field)
            got = now.get(dst)
            row = {"field": field if dst == field else f"{field} → {dst}", "label": label, "src": want, "dst": got}
            if got is None:
                rep["uncomparable"].append({**row, "dst": "(칸 없음)",
                                            "why": "이 서버 화면에 이 칸이 없음" + (" (등급 코드·이름이 다름)" if m else "")})
                continue
            want2 = names.get(want, want)
            if got == want2:
                rep["same"] += 1
                continue
            if key == "total" and not field.startswith("data:") and not is_automation_name(want) and not _NO_POLICY.search(want):
                rep["uncomparable"].append({**row, "why": "서버마다 다른 정책 이름 — 같은 역할 정책인지 모름(사람이 확인)"})
                continue
            rep["diffs"].append({**row, "src": want2 if want2 != want else want})
        out["policies"].append(rep)
    return out

