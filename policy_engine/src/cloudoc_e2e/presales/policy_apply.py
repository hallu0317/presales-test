"""템플릿대로 정책을 만들고 신청자 한 명에게 적용한다.

- 값이 같은 정책이 서버에 있으면 그대로 쓴다. 이름만 같고 값이 다르면 건드리지 않고 '프리세일즈 <이름>' 으로 따로 만든다.
- 도구가 만든 정책만 채운다. 다 만든 뒤 값이 달라졌으면 사람이 고친 것으로 보고 멈춘다.
- 지우지 않는다. 부서와 전사에는 적용하지 않는다.
저장 방식 측정: docs/presales_policy_apply.md
"""
from __future__ import annotations

import json
import re
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from ..core.errors import PreconditionNotMet
from ..core.waits import watch
from ..web.pages.base_page import dom_click
from . import policy_template as pt
from .policy_status import diff
from .project import _write_json

FILE = "policy_apply.json"
OWN = "프리세일즈 "
STATE = {"reused": "있던 정책 사용", "made": "새로 만듦", "kept": "전에 만든 정책 사용", "wait": "준비 필요", "manual": "직접 확인", "failed": "못 만듦"}
OFF = re.compile(r"사용\s*안\s*함")
PRINTERS = {"모든 프린터": "*", "등록한 모든 프린터": "0"}   # 새 인쇄 정책에 저절로 생기는 두 줄
ADD_ITEM = {"capture": "screen_capture_item_new.jsp", "clipboard": "clipboard_policy_item_new.jsp"}
SAVE = {"revoke": "security_revoke_management_policy_save.jsp"}
DEPLOY = ("self_approve", "grade_permission", "grade_change", "retention_change", "proxy_link")
SETTLE = 10.0   # 초 - 저장 뒤 서버 목록에 나타나기를 기다리는 시간


class ApplyError(ValueError):
    pass


# --------------------------------------------------------------------------
# 판단(순수 함수)
# --------------------------------------------------------------------------
def candidates(name: str) -> list[str]:
    return [name] if name.startswith(OWN) else [name, OWN + name]


def total_candidates(name: str) -> list[str]:
    """통합정책은 고른 모듈에 따라 값이 다르다. 앞 프로젝트가 만든 것을 고치지 않도록 번호를 붙인 이름도 쓴다."""
    names = candidates(name)
    return [*names, *(f"{names[-1]} {n}" for n in range(2, 10))]


def decide(name: str, found: dict[str, list], mine: dict | None, names: list[str] | None = None) -> tuple[str, str]:
    """(할 일, 정책 이름). found = 서버에 있는 후보 이름 → 템플릿과 다른 칸들. mine = 도구가 만든 기록 {name, done}."""
    mine_name, names = (mine or {}).get("name", ""), names or candidates(name)
    for n in names:
        if n in found and not found[n]:
            return ("kept" if n == mine_name else "reused"), n
    if mine_name in found:
        if mine["done"]:
            raise ApplyError(f"'{mine_name}' 정책이 도구가 만든 뒤에 바뀌었어요. 덮어쓰지 않았으니 확인해 주세요")
        return "fill", mine_name
    for n in names:
        if n not in found:
            return "make", n
    raise ApplyError(f"'{name}'과 '{names[-1]}'이 모두 있고 값이 달라요. 어느 정책을 쓸지 확인해 주세요")


def off_text(options: list[str]) -> str:
    return next((o for o in options if OFF.search(o)), "")


def wanted_cells(template: dict, names: dict[str, str], options: dict[str, list[str]]) -> tuple[dict[str, str], list[str]]:
    """통합정책 칸에 넣을 값과 못 넣는 칸. names = 정책 열쇠 → 쓸 이름(고르지 않았거나 준비가 안 됐으면 없음)."""
    owner = {s.slot: k for k, s in pt.SPECS.items() if s.slot}
    cells, left = {}, []
    for slot, c in template["total"].items():
        if slot not in options:
            continue   # 이 서버에 없는 모듈
        value = names.get(owner[slot]) or off_text(options[slot]) if slot in owner else c["value"]
        if value in options[slot]:
            cells[slot] = value
        elif value:
            left.append(c["label"])
    return cells, left


def category_parts(name: str, path: str) -> list[str]:
    """'(가>나>다)' 와 '다' → [가, 나, 다]. 경로에 자기 이름이 없으면 붙인다."""
    parts = [p.strip() for p in path.strip().removeprefix("(").removesuffix(")").split(">") if p.strip()]
    return parts if parts and parts[-1] == name else [*parts, name]


def print_apps(text: str) -> list[tuple[str, str]]:
    """'가, 나(다>나)' → [(가, ''), (나, '다>나')]."""
    return [(m[1].strip(), m[2] or "") for m in re.finditer(r"([^,()]+)(?:\(([^()]*)\))?(?:,\s*|$)", text)]


def log_items(rows: list[dict], ids: list[str]) -> str:
    """PC 로그 화면이 [적용] 때 보내는 글자. 새 줄이라 번호 자리는 비우고 'new' 를 적는다."""
    n = len(rows)
    out = []
    for i, (r, cid) in enumerate(zip(rows, ids)):
        cells = ["", r["State"], r["PolicyItemName"], r["Log"], cid, r["CategoryName"], r["value_FolderPath"], r["value_FileName"], r["IncludeSubFolder"],
                 r["OperationType"], r["DiskType"], r["maxIOSize_kb"], r["minIOSize_kb"], r["Memo"], "new", str(n - i)]
        out.append("||".join(cells) + f"@@{n - i}//")
    return "".join(out)


# --------------------------------------------------------------------------
# 서버 쓰기
# --------------------------------------------------------------------------
_POST_JS = r"""async ([url, data]) => { const r = await fetch(url, {method: 'POST', credentials: 'include',
    headers: {'Content-Type': 'application/x-www-form-urlencoded; charset=UTF-8'}, body: new URLSearchParams(data)});
    return {ok: r.ok, status: r.status, text: (await r.text()).trim()}; }"""


def _post(page: Any, name: str, data: dict[str, str]) -> str:
    """이 정책 화면과 같은 폴더의 주소로 보낸다."""
    got = page.page.evaluate(_POST_JS, [name if name.startswith("/") else page.value_path.split("?")[0].rsplit("/", 1)[0] + "/" + name, data])
    if not got["ok"]:
        raise ApplyError(f"서버가 저장을 거절했어요({got['status']})")
    return got["text"]


def _need_success(text: str) -> None:
    if text != "success":
        raise ApplyError(f"서버가 저장을 거절했어요: {text[:120] or '빈 응답'}")


def category_id(page: Any, name: str, path: str, cache: dict[str, list[dict]]) -> str:
    """앱 카테고리 이름 경로 → 이 서버의 번호. 카테고리 트리를 위에서부터 따라간다."""
    if name in ("<모든 애플리케이션>", "모든 애플리케이션"):
        return "0"
    at = "0"
    for part in category_parts(name, path):
        if at not in cache:
            cache[at] = json.loads(_post(page, "/adminsvc/common/info_category_chart.jsp", {"PageType": "application", "CategoryID": at}) or "[]") or []
        hit = [x["id"] for x in cache[at] if re.sub(r"<[^>]+>", "", str(x["text"])).strip() == part]
        if len(hit) != 1:
            raise ApplyError(f"앱 카테고리 '{name}'이 이 서버에 없어요. 앱 카테고리를 먼저 넣어 주세요")
        at = str(hit[0])
    return at


def _names(page: Any, spec: pt.Spec | None) -> list[str]:
    if spec and spec.kind == "rows":
        return [p["name"] for p in pt._list_frame(page)[1]]
    page.open()
    return [p["name"] for p in page.list_policies()]


def new_policy(page: Any, name: str, spec: pt.Spec | None = None) -> None:
    """화면의 [+](정책 추가)로 빈 정책을 만들고 서버 목록에 생겼는지 다시 읽는다."""
    page.open()
    page._ensure_dialog_accept()
    frame = next((f for f in page.page.frames if f.evaluate("() => !!document.getElementById('add_policy')")), None)
    if frame is None:
        raise ApplyError("이 화면에는 정책 추가가 없어요")
    frame.evaluate("() => document.getElementById('add_policy').click()")
    box = frame.locator("#policyModal input[type=text]").first
    box.wait_for(state="visible", timeout=page.AJAX_WAIT_MS)
    box.fill(name)
    dom_click(frame.locator("#policyModal #modal_ok"))
    if not watch(lambda: bool(frame.evaluate("n => [...document.querySelectorAll('[data-policy-name]')].some(e => e.getAttribute('data-policy-name') === n)", name)),
                 duration=SETTLE, poll=0.3, description="추가한 정책이 목록에 보임") or name not in _names(page, spec):
        said = "; ".join(getattr(page, "_apply_dialogs", [])[-2:])
        raise ApplyError(f"'{name}' 정책을 만들지 못했어요. {said}"[:200])


#: set_form_values 가 못 넣는 것: 창에서만 고치는 등급별 세부 값(저장할 때 이 숨은 칸을 그대로 보낸다), 템플릿에서 아무것도 안 고른 라디오,
#: 같은 이름의 숨은 칸이 있어 체크가 풀리는 칸(외부DRM 보안 정책), 이름이 없어 읽을 때 빠지는 용량 칸(외부DRM #size)
_REST_JS = r"""([hidden, values, size]) => { const f = document.forms['ItemsetForm'];
    for (const [n, v] of Object.entries(hidden)) if (f && f.elements[n]) f.elements[n].value = v;
    for (const e of document.querySelectorAll('input[type=radio]')) if (values[e.name] === '') e.checked = false;
    for (const [n, v] of Object.entries(values)) { if (v !== 'on' && v !== 'off') continue;
        const boxes = [...document.querySelectorAll('input[type=checkbox]')].filter(e => e.name === n);
        if (boxes.length === 1 && boxes[0].checked !== (v === 'on')) boxes[0].click(); }
    const s = document.querySelector('#size:not([name])');
    if (s && Number(size) > 0) { s.value = size; s.dispatchEvent(new Event('change', {bubbles: true})); } }"""


def hidden_values(data: dict[str, str]) -> dict[str, str]:
    out = {}
    for k, v in data.items():
        who, _, field = k.rpartition(".")
        if field == "SLvApproveTypeCustom" and v:
            out[who.capitalize() + field] = v
    return out


def fill_form(page: Any, want: dict, name: str) -> None:
    page.open()
    page.read(name=name)
    page._form_snapshot()
    page.set_form_values(want["values"], allow_write=True)
    data = want.get("data") or {}
    (page._policy_frame() or page.page).evaluate(_REST_JS, [hidden_values(data), want["values"], data.get("MaxExportSize", "0")])
    if not page.apply(allow_write=True):
        raise ApplyError("저장 응답을 받지 못했어요. " + "; ".join(page._last_apply_dialogs)[:150])


def fill_rows(page: Any, key: str, want: dict, name: str, ids: list) -> None:
    spec = pt.SPECS[key]
    pid = next(p["id"] for p in pt._list_frame(page)[1] if p["name"] == name)
    if key in ADD_ITEM:
        have = [r["CategoryName"] + r["CategoryPath"] for r in pt._rows(page, spec, name)["rows"]]
        need = [i for i, r in zip(ids, want["rows"]) if r["CategoryName"] + r["CategoryPath"] not in have]
        _need_success(_post(page, ADD_ITEM[key], {"applyCategoryList": "\t".join(need), "applyID": "", "policyID": pid}))
    elif key == "print_control":
        pt._rows(page, spec, name)
        items = next(f for f in page.page.frames if f.evaluate("() => !!document.querySelector('tr[data-print-id]')")).evaluate(
            "() => Object.fromEntries([...document.querySelectorAll('tr[data-print-id]')].map(e => [e.dataset.printId, e.id.replace('ttr_', '')]))")
        for (allow, block), row in zip(ids, want["rows"]):
            _post(page, "print_control_policy_item_mod.jsp", {"PolicyItemID": items[PRINTERS[row["printer"]]], "PolicyID": pid, "PrintID": "",
                                                              "AllowAppID": json.dumps(allow), "BlockAppID": json.dumps(block)})
    elif key == "pc_log":
        _need_success(_post(page, "pclog_policy_item_apply.jsp", {"DomainID": "1000000000000", "PolicyID": pid, "itemValues": log_items(want["rows"], ids),
                                                                  "delValues": "", "cpmvData": (want.get("data") or {}).get("matrix", "")}))


def row_ids(page: Any, key: str, want: dict, cache: dict) -> list:
    """줄마다 필요한 앱 카테고리 번호. 하나라도 없으면 정책을 만들기 전에 멈춘다."""
    if key != "print_control":
        return [category_id(page, r["CategoryName"], r["CategoryPath"], cache) for r in want["rows"]]
    if any(r["printer"] not in PRINTERS for r in want["rows"]):
        raise ApplyError("프린터를 따로 지정한 줄은 자동으로 만들 수 없어요")
    return [tuple([category_id(page, n, p, cache) for n, p in print_apps(r.get(k, ""))] for k in ("허용", "차단")) for r in want["rows"]]


# --------------------------------------------------------------------------
# 정책 하나 준비
# --------------------------------------------------------------------------
def _read(page: Any, key: str, name: str) -> dict:
    spec = pt.SPECS[key]
    if spec.kind == "rows":
        return pt._rows(page, spec, name)
    page.open()
    return pt._form(page, name)


def ensure(admin: Any, key: str, want: dict, options: list[str], record: dict, save: Callable[[], None], cache: dict) -> dict:
    """정책 하나를 쓸 수 있게 한다 → {state, name, why}. name 이 비면 통합정책에서 '사용 안 함'으로 둔다."""
    spec, name = pt.SPECS[key], want["name"]
    if spec.slot and not options:
        return {"state": "wait", "name": "", "why": "이 서버의 통합정책 화면에 이 정책의 칸이 없어요. 모듈이 켜져 있는지 확인해 주세요"}
    if spec.kind == "console":
        if key == "local_save" and pt.TEST_COPY in options:
            return {"state": "reused", "name": pt.TEST_COPY, "why": f"'{name}'에 자동 테스트용 python 허용 1개를 더한 복사본이에요. 이 신청자에게만 쓰세요"}
        if key == "local_save" and name in options:
            return {"state": "reused", "name": name, "why": f"python 허용이 없는 원본이라 자동 테스트가 문서함에 쓰지 못할 수 있어요. 'DiskLock 정책 넣기'에서 '{pt.TEST_COPY}'을 넣고 다시 적용해 주세요"}
        if name in options:
            return {"state": "reused", "name": name, "why": "이름이 같은 정책을 연결했어요. 세부 규칙은 디스크락 콘솔에서 확인해 주세요"}
        return {"state": "wait", "name": "", "why": f"디스크락 정책 '{name}'을 서버에 먼저 넣은 뒤 다시 적용해 주세요"}
    if spec.kind in ("server", "option"):
        if name not in options:
            return {"state": "wait", "name": "", "why": f"이 서버에서 '{name}'을 고를 수 없어요"}
        why = "모양은 서버 전체 설정이라 바꾸지 않았어요. 이미지와 문구를 확인해 주세요" if spec.kind == "server" else ""
        return {"state": "manual" if why else "reused", "name": name, "why": why}
    page = pt._page(admin, key)
    page.save_ajax = page.save_ajax or SAVE.get(key, "")
    listed = _names(page, spec)
    found = {n: diff(want, _read(page, key, n)) for n in candidates(name) if n in listed}
    mine = record["made"].get(key)
    if key == "web_except" and not any(not d for d in found.values()):
        return {"state": "wait", "name": "", "why": "허용 사이트가 고객사마다 달라 만들지 않았어요. 예외가 필요하면 관리자 화면에서 정해 주세요"}
    todo, name = decide(name, found, mine)
    if todo in ("reused", "kept"):
        if mine and mine["name"] == name and not mine["done"]:
            mine["done"] = True
            save()
        return {"state": todo, "name": name, "why": ""}
    ids = row_ids(page, key, want, cache) if spec.kind == "rows" else []
    if todo == "make":
        # 만들기 전에 적는다 - 중간에 끊겨도 다음에 이어서 채운다. 이 이름은 방금 서버에 없던 것을 확인했다
        record["made"][key] = {"name": name, "done": False}
        save()
        new_policy(page, name, spec)
    if spec.kind == "rows":
        fill_rows(page, key, want, name, ids)
    else:
        fill_form(page, want, name)
    left = diff(want, _read(page, key, name))
    if left:
        text = ", ".join(f"{d['label']}({d['expected']} → {d['actual']})" for d in left[:4])
        raise ApplyError(f"'{name}'을 만들었지만 {len(left)}칸이 템플릿과 달라요: {text}")
    record["made"][key]["done"] = True
    save()
    return {"state": "made", "name": name, "why": ""}


def ensure_total(admin: Any, template: dict, names: dict[str, str], record: dict, save: Callable[[], None]) -> dict:
    """통합정책 → {state, name, why, left}. 도구가 만든 통합정책은 마지막에 저장한 칸 그대로일 때만 고친다."""
    total = pt.open_total(admin)
    options = {slot: got for slot in template["total"] if (got := total.options(slot))}
    cells, left = wanted_cells(template, names, options)
    listed, names_all = [p["name"] for p in total.list_policies()], total_candidates(template["source"])
    now = {n: {k: c["value"] for k, c in pt.total_cells(total, n).items()} for n in names_all if n in listed}

    def off_by(n: str) -> list[str]:
        return [k for k, v in cells.items() if now[n].get(k) != v]
    mine = record["made"].get("total")
    if mine and mine["name"] in now and mine["done"] and off_by(mine["name"]) and all(now[mine["name"]].get(k) == v for k, v in mine["cells"].items()):
        mine["done"] = False   # 사람이 고치지 않았고, 나중에 준비된 정책(디스크락 등)을 넣을 차례다
    todo, name = decide(template["source"], {n: off_by(n) for n in now}, mine, names_all)
    out = {"state": {"make": "made", "fill": "made"}.get(todo, todo), "name": name, "why": f"넣지 못한 칸: {', '.join(left)}" if left else ""}
    if todo in ("make", "fill"):
        if todo == "make":
            record["made"]["total"] = mine = {"name": name, "done": False, "cells": {}}
            save()
            new_policy(total, name)
        total.open()
        total.read(name=name)
        total._form_snapshot()
        for slot, value in cells.items():
            got = total.choose(slot, value, allow_write=True)
            if got.get("error"):
                raise ApplyError(f"통합정책 칸을 고르지 못했어요: {template['total'][slot]['label']} {value}")
        if not total.apply(allow_write=True):
            raise ApplyError("통합정책 저장 응답을 받지 못했어요")
        total.open()
        have = {k: c["value"] for k, c in pt.total_cells(total, name).items()}
        bad = [template["total"][k]["label"] for k, v in cells.items() if have.get(k) != v]
        if bad:
            raise ApplyError(f"통합정책 '{name}'에 저장되지 않은 칸이 있어요: {', '.join(bad)}")
        mine.update(done=True, cells=cells)
        save()
    return out


# --------------------------------------------------------------------------
# 신청자에게 적용
# --------------------------------------------------------------------------
def deploy_page(admin: Any, key: str) -> Any:
    if key == "total":
        from ..web.pages.total_policy_page import TotalPolicyPage
        return TotalPolicyPage(admin.page, admin.settings)
    if key == "self_approve":
        return admin.self_approve_apply
    if key == "grade_permission":
        return admin.grade_permission_apply
    if key == "proxy_link":
        from ..web.pages.proxy_link_policy_apply_page import ProxyLinkPolicyApplyPage
        return ProxyLinkPolicyApplyPage(admin.page, admin.settings)
    return admin.change_policy_apply({"grade_change": "grade", "retention_change": "retention"}[key])


def _shown(page: Any, login: str) -> tuple[str, str]:
    """(신청자 부서, 지금 표시된 정책)."""
    page.open()
    found = page.find_user_dept(login)
    if not found.get("node"):
        raise ApplyError(f"정책 적용 화면의 조직도에 '{login}'이 없어요. 계정과 시험 부서를 먼저 만들어 주세요")
    watch(lambda: bool(page.current_policy_name(login)), duration=3.0, poll=0.2, description="사용자 줄의 정책 이름")
    return found.get("dept", ""), page.current_policy_name(login)


def deploy(admin: Any, key: str, login: str, name: str, record: dict, save: Callable[[], None]) -> dict:
    page = deploy_page(admin, key)
    dept, before = _shown(page, login)
    if before == name:
        return {"state": "already", "name": name, "before": record["before"].get(key, before)}
    record["before"].setdefault(key, before)   # 처음 값만 남긴다
    save()
    page.deploy(dept_id=dept, login=login, policy_name=name, allow_write=True)
    now = _shown(page, login)[1]
    if now != name:
        raise ApplyError(f"적용했지만 서버에는 '{now or '없음'}'으로 보여요")
    return {"state": "applied", "name": name, "before": record["before"][key]}


# --------------------------------------------------------------------------
# 전체
# --------------------------------------------------------------------------
def load(folder: Path, url: str, login: str) -> dict:
    """같은 서버와 신청자로 한 지난 기록. 없거나 다르면 새로."""
    try:
        d = json.loads((folder / FILE).read_text(encoding="utf-8"))
        if d["server_url"] == url:
            return d if d["login"] == login else {**d, "login": login, "before": {}, "deployed": {}, "policies": {}, "finished": False}
    except (OSError, ValueError, KeyError):
        pass
    return {"server_url": url, "login": login, "made": {}, "before": {}, "policies": {}, "deployed": {}, "finished": False}


def run(admin: Any, template: dict, keys: list[str], url: str, login: str, folder: Path, log: Callable[[str], None] = print) -> dict:
    """정책을 준비하고 login 한 명에게 적용한다. 못 만든 정책이 있으면 적용하지 않는다."""
    record = load(folder, url, login)
    record.update(policies={}, deployed={}, finished=False)

    def save() -> None:
        record["at"] = datetime.now().isoformat(timespec="seconds")
        _write_json(folder / FILE, record)

    _shown(deploy_page(admin, "total"), login)   # 신청자가 없으면 아무것도 만들기 전에 멈춘다
    total = pt.open_total(admin)
    options = {pt.SPECS[k].slot: total.options(pt.SPECS[k].slot) for k in keys if pt.SPECS[k].slot}
    cache: dict = {}
    save()
    for n, key in enumerate(keys, 1):
        want = template["policies"][key]
        log(f"{want['title']} 정책 준비 ({n}/{len(keys)})")
        try:
            got = ensure(admin, key, want, options.get(pt.SPECS[key].slot, []), record, save, cache)
        except (ApplyError, PreconditionNotMet) as exc:
            got = {"state": "failed", "name": "", "why": str(exc)[:300]}
        except Exception as exc:   # noqa: BLE001 - 하나를 못 만들어도 나머지는 준비한다
            got = {"state": "failed", "name": "", "why": f"{type(exc).__name__}: {exc}"[:300]}
        record["policies"][key] = got
        save()
    bad = [template["policies"][k]["title"] for k, g in record["policies"].items() if g["state"] == "failed"]
    if bad:
        raise ApplyError(f"{', '.join(bad)} 정책을 준비하지 못해 {login}에게 적용하지 않았어요")
    names = {k: g["name"] for k, g in record["policies"].items() if g["name"]}
    log("통합정책으로 묶고 있어요")
    record["policies"]["total"] = ensure_total(admin, template, names, record, save)
    save()
    for key in ["total", *(k for k in DEPLOY if k in names)]:
        title = "통합정책" if key == "total" else template["policies"][key]["title"]
        log(f"{login}에게 {title} 적용")
        try:
            record["deployed"][key] = deploy(admin, key, login, record["policies"][key]["name"], record, save)
        except Exception as exc:
            record["deployed"][key] = {"state": "failed", "why": f"{exc}"[:300]}
            save()
            raise ApplyError(f"{title}을 {login}에게 적용하지 못했어요: {exc}"[:300]) from exc
        save()
    record["finished"] = True
    save()
    return record
