"""기본 정책 템플릿 - 기준 서버의 통합정책 하나와 이어진 하위 정책의 값을 읽어 파일로 둔다. 서버 값은 바꾸지 않는다.

읽는 동안 조회 주소가 아닌 요청은 브라우저에서 끊는다(ReadOnly). 서버마다 다른 정책 번호는 버리고 이름으로만 잇는다.
"""
from __future__ import annotations

import json
import re
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Iterator
from urllib.parse import urlparse

from .. import policy_baseline as pb
from ..core.errors import PreconditionNotMet
from ..server_label import label_of
from ..web.pages.admin_policy_value_page import AdminPolicyValuePage
from ..web.pages.base_page import dom_click
from .project import _write_json

PATH = Path(__file__).resolve().parents[3] / "config" / "presales" / "policies" / "template.json"
STATUS = {"ready": "값까지 읽음", "partial": "일부만 읽음", "name_only": "이름만 읽음", "choose": "정책 선택 필요", "off": "사용 안 함", "error": "읽지 못함"}


class TemplateError(ValueError):
    pass


@dataclass(frozen=True)
class Spec:
    """하위 정책 하나를 어디서 읽나. slot = 통합정책 화면의 칸(없으면 통합정책과 따로 걸리는 정책)."""
    title: str
    slot: str = ""
    kind: str = "form"          # form 값 화면 · rows 목록 화면 · server 서버 공통 설정 · console 디스크락 콘솔 · option 칸 값이 전부
    path: str = ""
    field: str = ""
    ajax: tuple[str, ...] = ()
    note: str = ""


_A = "/adminsvc/"
#: 신청자에게만 연결하는 로컬저장금지 복사본 = 원본 + python 허용 1개(12/29 사용자). 원본에는 넣지 않는다 - python 으로 문서를 꺼낼 수 있다
TEST_COPY = "프리세일즈 로컬저장금지"
SPECS: dict[str, Spec] = {
    "export": Spec("문서 반출", "doc_export_policy"),
    "self_approve": Spec("자가승인"),
    "local_save": Spec("로컬저장금지", "disklock_policy", "console", note="세부 규칙은 디스크락 콘솔에서만 볼 수 있어 이름만 담았어요."),
    "explorer_copy": Spec("탐색기 복사/이동", "movecopy_policy", "console", note="세부 규칙은 디스크락 콘솔에서만 볼 수 있어 이름만 담았어요."),
    "web_except": Spec("웹 반출 예외", "ie_export_policy", "rows", _A + "mgmt_web_export/web_export_exception_policy.jsp?adminCode=li_00159",
                       ajax=("web_export_exception_item_list.jsp",), note="허용 사이트는 고객사마다 다르니 적용 전에 골라야 해요."),
    "capture": Spec("화면 캡처 금지", "screen_capture_policy", "rows", _A + "mgmt_screen_capture/screen_capture_policy.jsp?adminCode=li_00185",
                    ajax=("screen_capture_item_list.jsp",)),
    "clipboard": Spec("클립보드 복사 제어", "clipboard_copy_policy", "rows", _A + "mgmt_clipboard/clipboard_policy.jsp?adminCode=li_00188",
                      ajax=("clipboard_policy_item_list.jsp",)),
    "watermark": Spec("프린트 워터마크", "watermark_policy", "server", _A + "mgmt_print/watermark_policy_info_setting.jsp?adminCode=li_00191",
                      "horizon_align", note="모양은 서버 전체에 하나뿐인 설정이에요. 등록된 이미지와 불투명도는 읽지 못했고, 이미지와 문구는 고객사 것으로 받아야 해요."),
    "print_control": Spec("인쇄 제어", "print_policy", "rows", _A + "mgmt_print/print_control_policy.jsp?adminCode=li_00195",
                          ajax=("print_control_policy_item_list.jsp",), note="프린터를 따로 지정하려면 고객사 프린터 정보가 필요해요."),
    "print_log": Spec("인쇄 로그", "print_log_policy", "option"),
    "revoke": Spec("보안 해제", "security_revoke_policy", "form", _A + "mgmt_security/security_revoke_management_policy.jsp?adminCode=li_90032",
                   "approve_type", ("security_revoke_management_policy_item_list.jsp",)),
    "pc_log": Spec("PC 로그", "pc_log_policy", "rows", _A + "mgmt_log/pclog_policy.jsp?adminCode=li_00239",
                   ajax=("pclog_cpmv_policy_list.jsp", "pclog_policy_item_list.jsp")),
    "drm_export": Spec("외부DRM 반출", "external_drm_policy", note="인증 메일 도메인을 제한하려면 고객사 도메인이 필요해요."),
    "grade_permission": Spec("등급 권한", note="등급 번호와 이름이 고객사와 같은지 확인해야 해요."),
    "grade_change": Spec("보안등급 변경"),
    "retention_change": Spec("보존기한 변경"),
    "proxy_link": Spec("대외용 링크"),
}


# --------------------------------------------------------------------------
# 읽기만 하도록 막기
# --------------------------------------------------------------------------
class ReadOnly:
    """GET 과 아는 조회 주소만 통과. 나머지는 서버에 닿기 전에 끊고 적어 둔다."""

    def __init__(self, allowed: set[str]):
        self.allowed = allowed
        self.blocked: list[str] = []

    def permits(self, method: str, url: str) -> bool:
        return method in ("GET", "HEAD") or urlparse(url).path.rsplit("/", 1)[-1] in self.allowed

    def __call__(self, route: Any) -> None:
        r = route.request
        if self.permits(r.method, r.url):
            route.fallback()
            return
        self.blocked.append(f"{r.method} {urlparse(r.url).path}")
        route.abort()


def _page(admin: Any, key: str) -> AdminPolicyValuePage:
    spec = SPECS[key]
    if spec.path:
        page = AdminPolicyValuePage(admin.page, admin.settings)
        page.value_path, page.frame_field = spec.path, spec.field or "policyid"
        page.item_list_ajax = spec.ajax[0] if spec.ajax else ""
        return page
    if key == "proxy_link":
        from ..web.pages.proxy_link_policy_page import ProxyLinkPolicyPage
        return ProxyLinkPolicyPage(admin.page, admin.settings)
    old = {"drm_export": "drm", "grade_permission": "grade_allow", "grade_change": "change_grade", "retention_change": "change_retention"}
    return pb.page_for(admin, old.get(key, key))


# --------------------------------------------------------------------------
# 값 다듬기(순수 함수)
# --------------------------------------------------------------------------
_ID = re.compile(r"ID$")
_WHEN = re.compile(r"^(reg|mod|upd|create)\w*(date|time|dt)$|^(result)$", re.I)


def clean(data: Any, name: str = "") -> dict[str, str]:
    """서버가 준 값 묶음에서 그 서버에서만 뜻이 있는 번호·날짜와 정책 이름을 뺀다."""
    while isinstance(data, (list, dict)):
        if isinstance(data, list):
            data = data[0] if data else {}
        elif isinstance(data.get("list"), list):
            data = data["list"]
        else:
            break
    if not isinstance(data, dict):
        return {}
    return {k: "" if v is None else v if isinstance(v, str) else json.dumps(v, ensure_ascii=False, sort_keys=True)
            for k, v in data.items() if not _ID.search(k) and not _WHEN.search(k) and not (name and v == name)}


def pack(data: Any, name: str = "") -> dict[str, str]:
    """clean 과 같되, 받는 사람 종류마다 한 벌씩 오는 값(대외용 링크)은 '종류.칸' 으로 모두 남긴다."""
    rows = data.get("list") if isinstance(data, dict) else data
    if isinstance(rows, list) and len(rows) > 1 and all(isinstance(r, dict) and r.get("ReceiverType") for r in rows):
        return {f"{r['ReceiverType']}.{k}": v for r in rows for k, v in clean(r, name).items()}
    return clean(data, name)


ACTIONS = {"list": "목록 보기", "read": "읽기", "save": "저장", "other_save": "다른 이름 저장", "copy": "복사", "move": "이동", "delete": "삭제",
           "clipboard": "클립보드", "capture": "화면 캡처", "print": "인쇄", "print_water_mark": "프린트 워터마크", "weblink": "링크메일/웹링크",
           "securelink": "보안 링크메일/웹링크"}
RECEIVERS = {"employee": "내부직원", "affiliate": "계열사직원", "partners": "협력사직원"}


#: 화면 줄 머리글에 칸 이름이 없는 칸(선택지 글자만 있음) - 앞의 받는 사람 종류는 떼고 찾는다
NAMES = {"agent_login_type": "에이전트 로그인", "email_otp_auth_type": "이메일 OTP 인증", "pwd_auth_type": "비밀번호 인증", "approve_use": "결재 사용",
         "download_expiration_date": "다운로드 기한", "download_expiration_date_term": "다운로드 기한(일)",
         "download_max_cnt": "다운로드 횟수", "download_max_cnt_limit": "다운로드 횟수(회)", "equalValue": "받는 사람 종류",
         "partner_editing": "외부 사용자 편집"}
#: 외부DRM 화면에서만 머리글이 비는 칸(반출 화면은 머리글이 제대로 있다)
NO_HEAD = {"고정 최대 일": {"expire_term": "반출 기한", "term": "반출 기한(일)"}}


def label(field: str, row: str, texts: dict[str, str]) -> str:
    """칸 이름. 줄 머리글에 붙어 온 선택지 글자는 떼고, 체크 하나짜리는 그 체크의 글자를 붙인다."""
    grade, _, action = field.partition(",")
    if action:
        return f"{grade}등급 {ACTIONS.get(action, action)}"
    who = RECEIVERS.get(field.split("_")[0], "")
    known = NAMES.get(field.split("_", 1)[1] if who else field) or NO_HEAD.get(row, {}).get(field)
    if known:
        return " · ".join(x for x in (who, known) if x)
    names = list(texts.values())
    if len(names) > 1:
        at = row.find(" ".join(names[:2]))
        row = row[:at].strip() if at > 0 else row
    elif names and names[0] not in row:
        row = f"{row} · {names[0]}" if row else names[0]
    return " · ".join(x for x in (who, row or field) if x)


def shown(values: dict[str, str], choices: dict[str, dict[str, str]]) -> dict[str, str]:
    """저장된 값 → 화면에 보이는 글자. 모르는 값은 넣지 않는다."""
    out = {}
    for field, v in values.items():
        texts = choices.get(field) or {}
        if re.fullmatch(r"[^,]+,[^,]+", field) and v in ("on", "off") and len(texts) == 1:   # 등급 권한 표 - 체크의 뜻은 화면 글자대로(금지·출력)
            word = next(iter(texts.values()))
            out[field] = word if v == "on" else "허용" if word == "금지" else f"{word} 안 함"
        elif len(texts) == 1 and v in ("on", "off"):
            out[field] = "체크" if v == "on" else "해제"
        elif v and all(x in texts for x in v.split(",")):
            out[field] = ", ".join(texts[x] for x in v.split(","))
    return out


def by_grade(text: str, texts: dict[str, str]) -> str:
    """'01,all_block;02,all_previous' → '01등급 금지 · 02등급 선결재'. 모르는 값이 있으면 ''."""
    parts = [p.split(",") for p in text.split(";") if p]
    if not parts or any(len(p) != 2 or p[1] not in texts for p in parts):
        return ""
    return " · ".join(f"{g}등급 {texts[v]}" for g, v in parts)


def flat(policy: dict) -> dict[str, dict]:
    """비교용 - 후보가 여럿이면 후보마다 하나씩, 목록 줄은 'n번째 줄:칸' 으로 편다."""
    out = {}
    for one in policy.get("candidates") or [policy]:
        values = {**(one.get("values") or {}), **{f"data:{k}": v for k, v in (one.get("data") or {}).items()}}
        for n, row in enumerate(one.get("rows") or [], 1):
            values.update({f"{n}번째 줄:{k}": v for k, v in row.items()})
        if one.get("rows") is not None:
            values["줄 수"] = str(len(one["rows"]))
        out[one.get("name") or ""] = {"title": policy.get("title"), "name": one.get("name") or "", "values": values,
                                      "labels": one.get("labels") or {}, **({"error": one["error"]} if one.get("error") else {})}
    return out


def compare(template: dict, now: dict) -> dict[str, list[dict]]:
    """템플릿 ↔ 지금 읽은 값. 서버에만 새로 생긴 칸은 세지 않는다(policy_baseline.compare 와 같은 규칙)."""
    base = {"total": {"title": "통합정책", "name": template["source"], "values": {k: c["value"] for k, c in template["total"].items()},
                      "labels": {k: c["label"] for k, c in template["total"].items()}}}
    cur = {"total": {"name": now["source"], "values": {k: c["value"] for k, c in now["total"].items()}}}
    for key, policy in template["policies"].items():
        have = flat(now["policies"].get(key) or {})
        for name, entry in flat(policy).items():
            if entry.get("error"):
                continue
            base[f"{key}/{name}"] = entry
            cur[f"{key}/{name}"] = have.get(name) or {"error": "이 서버 목록에 없음"}
    return pb.compare(base, cur)


# --------------------------------------------------------------------------
# 서버에서 읽기
# --------------------------------------------------------------------------
_CHOICES_JS = r"""() => { const out = {};
    for (const e of document.querySelectorAll('input[type=radio][name], input[type=checkbox][name]')) {
        const t = ((e.labels && e.labels[0] || {}).innerText || '').replace(/\s+/g, ' ').trim();
        if (t) (out[e.name] = out[e.name] || {})[e.value] = t; }
    return out; }"""
_PRINT_JS = r"""() => [...document.querySelectorAll('tr[data-print-id]')].map(tr => {
    const box = tr.nextElementSibling, one = s => (s || '').replace(/\s+/g, ' ').trim();
    const row = {printer: one(tr.cells[0].textContent)};
    for (const em of box ? box.querySelectorAll('em') : []) {
        const names = []; let e = em.closest('p').nextElementSibling;
        for (; e && e.tagName === 'UL'; e = e.nextElementSibling) names.push(...[...e.querySelectorAll('li')].map(li => one(li.textContent)));
        row[one(em.textContent)] = names.join(', '); }
    return row; })"""
_LIST_JS = r"""() => [...document.querySelectorAll('li[data-policy-name]')].map(e => ({id: e.id, name: e.getAttribute('data-policy-name')}))"""


def _form(page: AdminPolicyValuePage, name: str) -> dict:
    snap = page.snapshot(name=name)
    values = {k: v for k, v in snap["values"].items() if not k.startswith("data:")}
    choices = (page._policy_frame() or page.page).evaluate(_CHOICES_JS)
    data, text = pack(page._last_raw, name), shown(values, choices)
    for k, v in data.items():
        got = by_grade(v, choices.get("security_approve_type") or choices.get("security_type") or {}) if ";" in v else ""
        if got:
            text[f"data:{k}"] = got
    labels = {k: label(k, snap["labels"].get(k, ""), choices.get(k) or {}) for k in values}
    return {"name": name, "values": values, "shown": text, "labels": labels, "data": data}


def _list_frame(page: AdminPolicyValuePage) -> tuple[Any, list[dict]]:
    """목록 화면을 열고 (정책 목록이 든 프레임, 정책들). 목록이 없으면 (None, [])."""
    page.open()
    for f in page.page.frames:
        found = f.evaluate(_LIST_JS)
        if found:
            return f, found
    return None, []


def _rows(page: AdminPolicyValuePage, spec: Spec, name: str) -> dict:
    frame, listed = _list_frame(page)
    target = next((p for p in listed if p["name"] == name), None)
    if target is None:
        raise PreconditionNotMet(f"정책 '{name}' 이 이 서버 목록에 없습니다")
    source = frame.content()   # 제품 버전에 따라 없는 조회가 있다(구버전 PC 로그) - 화면이 부르는 것만 기다린다
    asks = [a for a in spec.ajax if a in source] or list(spec.ajax)
    with ExitStack() as stack:
        waits = [stack.enter_context(page.page.expect_response(lambda r, a=a: a in r.url and target["id"] in (r.request.post_data or ""),
                                                               timeout=page.AJAX_WAIT_MS)) for a in asks]
        dom_click(frame.locator(f"[id=\"{target['id']}\"]"))
    got = [w.value for w in waits]
    if spec.ajax[0].startswith("print_control"):
        want = got[0].text().count("data-print-id=")
        frame.wait_for_function("n => document.querySelectorAll('tr[data-print-id]').length === n", arg=want)
        return {"name": name, "rows": frame.evaluate(_PRINT_JS)}
    out: dict[str, Any] = {"name": name, "rows": []}
    for r in got:
        body = r.json()
        if isinstance(body, list):
            out["rows"] += [clean(x) for x in body]
        else:
            out["data"] = clean(body)
    return out


def _read(admin: Any, key: str, linked: str, wanted: list[str]) -> dict:
    spec = SPECS[key]
    out: dict[str, Any] = {"title": spec.title, "slot": spec.slot, "kind": spec.kind, "note": spec.note, "name": linked}
    if spec.kind in ("console", "option"):
        return {**out, "status": "name_only" if spec.kind == "console" else "ready"}
    if spec.slot and re.search(r"사용\s*안\s*함", linked):
        return {**out, "status": "off"}
    page = _page(admin, key)
    if spec.kind == "rows":
        return {**out, **_rows(page, spec, linked), "status": "ready"}
    page.open()
    if not page.is_accessible():
        raise PreconditionNotMet("화면을 열지 못함(관리자 로그인 확인)")
    if spec.kind == "server":
        form = page._form_snapshot()
        return {**out, "values": form["values"], "labels": form["labels"], "shown": {}, "status": "partial"}
    names = [linked] if spec.slot else wanted or [p["name"] for p in page.list_policies() if not pb.is_automation_name(p["name"])]
    if not names:
        raise PreconditionNotMet("이 서버에 읽을 정책이 없음")
    found = []
    for n in names:
        found.append(_form(page, n))
        page.open()
    if len(found) == 1:
        return {**out, **found[0], "status": "ready"}
    return {**out, "name": "", "candidates": found, "status": "choose"}


@contextmanager
def guarded(admin: Any) -> Iterator[ReadOnly]:
    """이 안에서는 조회 요청만 서버로 나간다."""
    from ..web.pages.total_policy_mgmt_page import TotalPolicyMgmtPage

    asks = {TotalPolicyMgmtPage.item_list_ajax, *(a for s in SPECS.values() for a in s.ajax),
            *(_page(admin, k).item_list_ajax for k, s in SPECS.items() if s.kind == "form")}
    guard = ReadOnly(asks)
    admin.context.route("**/*", guard)
    try:
        yield guard
    finally:
        admin.context.unroute("**/*", guard)


def open_total(admin: Any) -> Any:
    from ..web.pages.total_policy_mgmt_page import TotalPolicyMgmtPage

    total = TotalPolicyMgmtPage(admin.page, admin.settings)
    total.open()
    if not total.is_accessible():
        raise PreconditionNotMet("통합정책 화면을 열지 못했습니다 - 관리자 로그인을 확인하세요.")
    return total


def total_cells(total: Any, name: str) -> dict[str, dict]:
    snap = total.snapshot(name=name)
    return {k: {"label": snap["labels"].get(k, k), "value": v} for k, v in snap["values"].items() if not k.startswith("data:")}


def read(admin: Any, source: str, template: dict | None = None, log: Any = print) -> dict:
    """통합정책 `source` 와 이어진 정책을 읽는다. template 을 주면 통합정책과 따로 걸리는 정책은 거기 적힌 이름으로 읽는다."""
    with guarded(admin) as guard:
        cells = total_cells(open_total(admin), source)
        policies = {}
        for key, spec in SPECS.items():
            old = ((template or {}).get("policies") or {}).get(key) or {}
            wanted = [c["name"] for c in old.get("candidates") or [old] if c.get("name")]
            try:
                if spec.slot and spec.slot not in cells:
                    raise PreconditionNotMet("이 서버의 통합정책 화면에 이 칸이 없음")
                policies[key] = _read(admin, key, cells[spec.slot]["value"] if spec.slot else "", wanted)
            except Exception as exc:   # noqa: BLE001 - 하나를 못 읽어도 나머지는 읽고, 못 읽은 것은 그대로 적는다
                policies[key] = {"title": spec.title, "slot": spec.slot, "kind": spec.kind, "note": spec.note, "status": "error",
                                 "name": cells.get(spec.slot, {}).get("value", ""), "error": f"{type(exc).__name__}: {exc}"[:300]}
            log(f"{spec.title}: {STATUS[policies[key]['status']]} {policies[key]['name']} {policies[key].get('error', '')}".rstrip())
    return {"source": source, "server": label_of(str(admin.settings.get("web.base_url") or "")),
            "read_at": datetime.now().isoformat(timespec="seconds"), "confirmed": False, "confirmed_at": "",
            "blocked": guard.blocked, "total": cells, "policies": policies}


# --------------------------------------------------------------------------
# 파일
# --------------------------------------------------------------------------
def load(path: Path = PATH) -> dict | None:
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except ValueError as exc:
        raise TemplateError(f"정책 템플릿 파일을 읽을 수 없어요: {exc}") from exc


def save(data: dict, path: Path = PATH) -> None:
    """확정한 템플릿은 덮어쓰지 않는다. 다시 만들려면 사람이 파일을 옮긴 뒤에 한다."""
    if (load(path) or {}).get("confirmed"):
        raise TemplateError("이미 확정한 템플릿이 있어 덮어쓰지 않았어요.")
    path.parent.mkdir(parents=True, exist_ok=True)
    _write_json(path, data)


def pick(data: dict, key: str, name: str) -> None:
    """후보 가운데 기본으로 쓸 정책 하나를 정한다."""
    policy = data["policies"].get(key) or {}
    one = next((c for c in policy.get("candidates") or [] if c["name"] == name), None)
    if one is None:
        raise TemplateError(f"고를 수 없는 정책이에요: {key} / {name}")
    del policy["candidates"]
    policy.update(one, status="ready")


def confirm(path: Path = PATH) -> dict:
    data = load(path)
    if not data:
        raise TemplateError("템플릿 파일이 없어요.")
    left = [p["title"] for p in data["policies"].values() if p["status"] in ("choose", "error")]
    if left:
        raise TemplateError("아직 확정할 수 없어요. 남은 정책: " + ", ".join(left))
    if not data["confirmed"]:
        data.update(confirmed=True, confirmed_at=datetime.now().isoformat(timespec="seconds"))
        _write_json(path, data)
    return data
