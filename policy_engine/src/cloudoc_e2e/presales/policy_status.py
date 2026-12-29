"""고객사 서버의 지금 정책 ↔ 템플릿. 서버 값은 읽기만 한다(policy_template.guarded)."""
from __future__ import annotations

import json
from collections import Counter
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from .. import server_profile
from ..config import load_settings
from ..core.errors import PreconditionNotMet
from . import policy_template as pt

STATE = {"same": "같음", "diff": "값이 다름", "none": "없음", "manual": "직접 확인", "error": "확인 못 함"}
FILE = "policy_status.json"
TWIN_LIMIT = 20      # 같은 이름이 없을 때 값이 같은 정책을 찾아볼 최대 개수
_ORDER = "Priority"  # 줄 하나가 끼면 모두 밀리는 번호 - 순서는 따로 본다


class ServerNotReady(ValueError):
    pass


# --------------------------------------------------------------------------
# 비교(순수 함수)
# --------------------------------------------------------------------------
_MAIN = ("Url", "printer", "CategoryName", "PolicyItemName")   # 줄을 알아보게 앞에 적을 칸


def _row_text(row: tuple) -> str:
    r = dict(row)
    first = [r.pop(k) for k in _MAIN if r.get(k, "").strip()]
    return " · ".join(dict.fromkeys(first + [v for v in r.values() if v.strip()]))


def diff(want: dict, have: dict) -> list[dict]:
    """템플릿 정책 ↔ 서버 정책의 다른 칸 [{label, expected, actual}]. 서버에만 있는 칸(제품 새 버전)은 세지 않는다."""
    out = []
    ws, hs = want.get("shown") or {}, have.get("shown") or {}
    for part, head in (("values", ""), ("data", "data:")):
        mine = have.get(part) or {}
        for k, v in (want.get(part) or {}).items():
            if mine.get(k) != v:
                label = (want.get("labels") or {}).get(k) or k if not head else f"세부 값 {k}"
                out.append({"label": label, "expected": ws.get(head + k, v),
                            "actual": hs.get(head + k, mine[k]) if k in mine else "(칸 없음)"})
    if "rows" in want:
        a, b = ([tuple(sorted((k, v) for k, v in r.items() if k != _ORDER)) for r in x.get("rows") or []] for x in (want, have))
        out += [{"label": "목록", "expected": _row_text(r), "actual": "없음"} for r in (Counter(a) - Counter(b)).elements()]
        out += [{"label": "목록", "expected": "없음", "actual": _row_text(r)} for r in (Counter(b) - Counter(a)).elements()]
        if Counter(a) == Counter(b) and a != b:
            out.append({"label": "목록 순서", "expected": "템플릿 순서", "actual": "순서가 다름"})
    return out


def judge(want: dict, found: dict | None, others: list[dict]) -> dict:
    """같은 이름의 정책(found)이 있으면 값 비교, 없으면 이름만 다르고 값이 같은 정책을 알린다."""
    if found is None:
        twins = [o["name"] for o in others if not diff(want, o)]
        return {"state": "none", "diffs": [], "why": f"이름은 다르지만 값이 같은 정책이 있어요: {', '.join(twins)}" if twins else ""}
    d = diff(want, found)
    return {"state": "diff" if d else "same", "diffs": d, "why": ""}


def judge_total(template: dict, cells: dict | None, keys: list[str]) -> dict:
    """통합정책 비교. 고르지 않은 모듈의 칸은 보지 않는다."""
    if cells is None:
        return {"state": "none", "diffs": [], "why": ""}
    owner = {s.slot: k for k, s in pt.SPECS.items() if s.slot}
    out = []
    for slot, c in template["total"].items():
        if slot in owner and owner[slot] not in keys or slot not in owner and slot not in cells:
            continue
        got = cells[slot]["value"] if slot in cells else "(칸 없음)"
        if got != c["value"] and not (owner.get(slot) == "local_save" and got == pt.TEST_COPY):
            out.append({"label": c["label"], "expected": c["value"], "actual": got})
    return {"state": "diff" if out else "same", "diffs": out, "why": ""}


# --------------------------------------------------------------------------
# 어느 서버 설정을 쓰나
# --------------------------------------------------------------------------
def _address(url: str) -> tuple:
    u = urlparse(url if "://" in url else "http://" + url)
    return u.scheme, (u.hostname or "").lower(), u.port or {"http": 80, "https": 443}.get(u.scheme)


def settings_for(url: str, config: Path = server_profile.CONFIG_DIR) -> Any:
    """프로젝트의 서버 주소와 같은 서버를 테스트 도구(run.bat)에 등록된 것에서 찾는다."""
    for name in server_profile.servers(config):
        s = load_settings(str(config / "settings.yaml"), server=None if name == server_profile.DEFAULT_SERVER else name)
        base = str(s.get("web.base_url") or "")
        if base and _address(base) == _address(url):
            return s
    raise ServerNotReady(f"{url} 서버가 아직 등록되지 않았어요. run.bat 화면의 [+ 새 서버]에서 이 주소를 추가하고 관리자 로그인 정보를 넣은 뒤 다시 눌러 주세요.")


def admin_role(settings: Any) -> str:
    """새 서버에는 svcadmin 만 있다 - 그 비밀번호를 저장했으면 svcadmin 으로, 아니면 QA 도구가 쓰던 관리자로 들어간다."""
    from ..web import credentials
    return "svcadmin" if credentials.login_id(str(settings.get("web.base_url") or ""), "svcadmin") else "admin"


# --------------------------------------------------------------------------
# 서버에서 읽기
# --------------------------------------------------------------------------
def _check(admin: Any, key: str, want: dict, options: dict[str, list[str]], cells: dict | None) -> dict:
    spec = pt.SPECS[key]
    if spec.slot and spec.slot not in options:
        raise PreconditionNotMet("이 서버의 통합정책 화면에 이 정책의 칸이 없어요. 모듈이 켜져 있는지 확인해 주세요.")
    if spec.kind == "console":
        there = want["name"] in options[spec.slot]
        return {"state": "manual", "diffs": [], "why": ("같은 이름의 정책은 있어요. " if there else "같은 이름의 정책이 없어요. ") + "세부 규칙은 디스크락 콘솔에서 확인해 주세요."}
    if spec.kind == "option":
        if cells is None:
            return {"state": "none", "diffs": [], "why": "통합정책을 만들 때 함께 정하는 값이에요."}
        got = cells[spec.slot]["value"]
        d = [] if got == want["name"] else [{"label": spec.title, "expected": want["name"], "actual": got}]
        return {"state": "diff" if d else "same", "diffs": d, "why": ""}
    page = pt._page(admin, key)
    if spec.kind == "rows":
        names = [p["name"] for p in pt._list_frame(page)[1]]

        def one(n: str) -> dict:
            return pt._rows(page, spec, n)
    else:
        page.open()
        if not page.is_accessible():
            raise PreconditionNotMet("정책 화면이 열리지 않아요. 이 서버에서 모듈이 켜져 있는지 확인해 주세요.")
        if spec.kind == "server":
            form = page._form_snapshot()
            return {"state": "manual", "diffs": diff(want, form), "why": "서버 전체에 하나뿐인 설정이에요. 등록된 이미지와 불투명도는 화면에서 확인해 주세요."}
        names = [p["name"] for p in page.list_policies()]

        def one(n: str) -> dict:
            page.open()
            return pt._form(page, n)
    if want["name"] in names:
        return judge(want, one(want["name"]), [])
    got = judge(want, None, [one(n) for n in names[:TWIN_LIMIT]])
    if len(names) > TWIN_LIMIT:
        got["why"] = (got["why"] + f" 정책 {len(names)}개 중 앞의 {TWIN_LIMIT}개만 비교했어요.").strip()
    return got


PRINT = "/adminsvc/mgmt_print/"
PRINTER_PAGES = {"control": PRINT + "print_control_device_reg.jsp?adminCode=li_00194", "watermark": PRINT + "watermark_print_control_device_reg.jsp?adminCode=li_00344"}
_PRINTERS = """() => ({rows: [...document.querySelectorAll('table tr')].map(r => [...r.querySelectorAll('td')].map(d => d.innerText.trim())).filter(r => r.length > 2).map(r => r.join('\\n')),
    filter: (document.querySelector('input[name=filter_watermark_printer]:checked') || {}).value || '', ready: !!document.querySelector('[name=likeColumn]')})"""


def printers(admin: Any) -> dict:
    """인쇄 제어에 등록한 프린터와 워터마크 프린터 목록(읽기만)."""
    base, out = str(admin.settings.get("web.base_url")).rstrip("/"), {}
    for key, path in PRINTER_PAGES.items():
        admin.page.goto(base + path, wait_until="domcontentloaded", referer=base + "/adminsvc/index/index.jsp")
        admin.page.wait_for_load_state("networkidle", timeout=15000)
        out[key] = admin.page.evaluate(_PRINTERS)
    return out


def pdf_printer(folder: Path, url: str, name: str = "microsoft print to pdf") -> dict | None:
    """마지막 서버 비교에서 읽은 것 중 PDF 프린터 → {registered, watermark_on}. 못 읽었으면 None."""
    try:
        d = json.loads((folder / FILE).read_text(encoding="utf-8"))
        if d["server_url"] != url or not all(d["printers"][k]["ready"] for k in PRINTER_PAGES):
            return None
        have = {k: any(name in r.lower() for r in d["printers"][k]["rows"]) for k in PRINTER_PAGES}
        return {"registered": have["control"], "watermark_on": have["watermark"] == (d["printers"]["watermark"]["filter"] == "whitelist")}
    except (OSError, ValueError, KeyError, TypeError):
        return None


def read(admin: Any, template: dict, keys: list[str], url: str, log: Any = print) -> dict:
    out: dict[str, Any] = {}
    with pt.guarded(admin) as guard:
        total = pt.open_total(admin)
        names = [p["name"] for p in total.list_policies()]
        cells = pt.total_cells(total, template["source"]) if template["source"] in names else None
        options = {slot: got for slot in template["total"] if (got := total.options(slot))}
        for n, key in enumerate(keys, 1):
            want = template["policies"][key]
            log(f"{want['title']} ({n}/{len(keys)})")
            try:
                got = _check(admin, key, want, options, cells)
            except PreconditionNotMet as exc:
                got = {"state": "error", "diffs": [], "why": str(exc)[:300]}
            except Exception as exc:   # noqa: BLE001 - 하나를 못 읽어도 나머지는 본다
                got = {"state": "error", "diffs": [], "why": f"{type(exc).__name__}: {exc}"[:300]}
            out[key] = {"name": want["name"], **got}
        try:
            seen = printers(admin)
        except Exception:   # noqa: BLE001 - 프린터 목록을 못 읽어도 비교는 남긴다
            seen = None
    return {"server_url": url, "at": datetime.now().isoformat(timespec="seconds"), "template_at": template["read_at"],
            "total": {"name": template["source"], **judge_total(template, cells, keys)}, "policies": out, "printers": seen, "blocked": guard.blocked}
