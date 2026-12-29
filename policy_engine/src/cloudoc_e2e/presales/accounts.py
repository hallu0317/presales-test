"""새 서버에 시험 계정(신청자·승인권자)을 만든다. svcadmin 의 '사용자 관리 › 추가' 화면을 쓴다(측정: docs/presales_svcadmin.md).

이미 있는 아이디는 건드리지 않는다. 고치기·지우기는 없다. 비밀번호는 저장 직전에만 받아 화면 칸에 넣고, 결과·로그·오류 글에 넣지 않는다.
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Callable

from ..core.errors import PreconditionNotMet, TimeoutExpiredError
from ..core.waits import wait_until
from ..web.pages.base_page import dom_click

ROLE = "svcadmin"
FILE = "accounts.json"
LABELS = {"user_a": "신청자", "approver": "승인권자"}      # 만드는 계정의 이름으로도 쓴다
ORG_TOOL = Path(__file__).resolve().parents[3] / "scripts" / "presales_org_setup.bat"
LIST = "/adminsvc/mgmt_member/member_list.jsp?adminCode=li_90010"
FORM = "/adminsvc/mgmt_member/make_member_form.jsp"
SEARCH = "/adminsvc/common/userid_search.jsp"      # 등록 화면의 중복 확인. 'true' = 쓸 수 있음, 'false' = 이미 있음
HAVE, MAKE, MADE, FAILED = "있음", "만들기", "만들었음", "실패"
_ID = re.compile(r"[a-z0-9@^$()_\-=\[\]~!.{}]{5,40}")
_MAIL = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]+")


class AccountError(ValueError):
    """화면에 그대로 보여 줄 수 있는 문구."""


def validated(want: list[dict]) -> list[dict]:
    """만들 계정 [{role, login, name, email}]을 제품 규칙(12/28 화면)대로 살펴본다."""
    out, seen = [], set()
    for w in want:
        a = {k: str(w.get(k) or "").strip() for k in ("role", "login", "name", "email")}
        if not _ID.fullmatch(a["login"]):
            raise AccountError(f"아이디 '{a['login']}'은 쓸 수 없어요. 영문 소문자와 숫자로 5자에서 40자까지 넣어 주세요")
        if a["login"] in seen:
            raise AccountError(f"아이디 '{a['login']}'이 두 번 들어 있어요. 신청자와 승인권자는 서로 다른 계정이어야 해요")
        if not a["name"] or len(a["name"]) > 40:
            raise AccountError(f"'{a['login']}'의 이름을 1자에서 40자까지 넣어 주세요")
        if not _MAIL.fullmatch(a["email"]):
            raise AccountError(f"'{a['login']}'의 이메일을 확인해 주세요")
        seen.add(a["login"])
        out.append(a)
    return out


def wanted(info: dict) -> list[dict]:
    """기본 정보의 두 계정. 이름과 메일은 화면 표시용이라 정해진 값으로 채운다(메일은 실제로 가지 않는 example.com)."""
    rows = [("user_a", LABELS["user_a"], info.get("applicant_id")), ("approver", LABELS["approver"], info.get("approver_id"))]
    for _r, label, login in rows:
        if not login:
            raise AccountError(f"기본 정보에 {label} 계정을 넣고 저장해 주세요")
    return validated([{"role": r, "login": login, "name": label, "email": f"{login}@example.com"} for r, label, login in rows])


def company(session: Any) -> str:
    """조직도 맨 위 이름(관리자 화면 로고의 설명 글). 조직도 도구가 서버를 잘못 고르지 않았는지 볼 때 쓴다."""
    from html import unescape
    base = _base(session)
    html = session.context.request.get(base + LIST, headers={"Referer": base + "/adminsvc/index/index.jsp"}).text()
    m = re.search(r'<img[^>]*navbar-brand-logo[^>]*\balt="([^"]*)"', html)
    return unescape(m.group(1)).strip() if m else ""


def org_tool(info: dict, root: str, dept: str) -> bytes:
    """에이전트가 깔린 PC 에서 돌릴 조직도 도구(부서 → 소속 → 문서관리자). 부서문서함은 사람이 만들므로 만들지 않는다. 비밀번호는 들어가지 않는다."""
    dept = dept.strip()
    if not root:
        raise AccountError("조직도 맨 위 이름을 모르겠어요. [계정 확인]을 먼저 눌러 주세요")
    if not dept or len(dept) > 50 or re.search(r"[\\/:*?\"<>|\x00-\x1f]", dept):
        raise AccountError("시험 부서 이름을 50자 안에서 넣어 주세요. \\ / : * ? \" < > | 는 쓸 수 없어요")
    want = wanted(info)
    cfg = {"server": info["server_url"], "root": root, "dept": dept, "members": [a["login"] for a in want],
           "manager": want[1]["login"], "box": "", "gb": 1}
    text = json.dumps(cfg, ensure_ascii=False)
    # PowerShell 은 굽은 작은따옴표(‘’‚‛)도 글의 끝으로 읽는다 → 모두 \\u 로 적는다
    text = re.sub("['\u2018-\u201b]", lambda m: f"\\u{ord(m.group()):04x}", text)
    return ORG_TOOL.read_bytes().decode("utf-8").replace("__CONFIG__", text).encode("utf-8")


def plan(want: list[dict], have: set[str]) -> list[dict]:
    known = {h.lower() for h in have}
    return [{**a, "state": HAVE if a["login"].lower() in known else MAKE} for a in validated(want)]


def _base(session: Any) -> str:
    return str(session.settings.get("web.base_url") or "").rstrip("/")


def taken(session: Any, login: str) -> bool:
    """이 아이디가 서버에 있나(조회만)."""
    base = _base(session)
    r = session.context.request.get(base + SEARCH, params={"userid": login}, headers={"Referer": base + FORM})
    text = r.text().strip()
    if not r.ok or text not in ("true", "false"):
        raise PreconditionNotMet("서버에서 아이디를 확인하지 못했어요. svcadmin 로그인이 끊겼는지 확인해 주세요.")
    return text == "false"


def inspect(session: Any, want: list[dict]) -> list[dict]:
    """읽기만. 이미 있는 계정과 만들 계정을 가른다."""
    want = validated(want)
    return plan(want, {a["login"] for a in want if taken(session, a["login"])})


def create(session: Any, want: list[dict], password: Callable[[str], str], log: Callable[[str], None] = print) -> list[dict]:
    """없는 계정만 만든다. 하나라도 실패하면 거기서 멈춘다. 만든 뒤 서버에서 다시 확인한 것만 '만들었음'."""
    got = inspect(session, want)
    secrets = {a["login"]: password(a["login"]) or "" for a in got if a["state"] == MAKE}
    for login, value in secrets.items():      # 하나도 만들기 전에 모두 본다
        if not 8 <= len(value) <= 20:
            raise AccountError(f"'{login}'의 비밀번호를 8자에서 20자까지 넣어 주세요")
    for a in got:
        if a["state"] == HAVE:
            log(f"{a['login']}: 이미 있어서 그대로 둡니다")
            continue
        log(f"{a['login']}: 만드는 중")
        said = _submit(session, a, secrets[a["login"]])
        if taken(session, a["login"]):
            a["state"] = MADE
            log(f"{a['login']}: 만들었습니다")
            continue
        a["state"], a["why"] = FAILED, said or "저장했지만 서버에 계정이 보이지 않아요"
        log(f"{a['login']}: 실패 - {a['why']}")
        break
    return got


_ERRORS = "() => [...document.querySelectorAll('#checkform span.has-error')].filter(e => e.offsetWidth && e.innerText.trim()).map(e => e.innerText.trim())"


def _submit(session: Any, a: dict, secret: str) -> str:
    """등록 화면을 채우고 [확인]. 제품이 알린 문구를 돌려준다(없으면 빈 글)."""
    base, said = _base(session), []
    page = session.context.new_page()

    def on_dialog(d: Any) -> None:
        said.append(" ".join(d.message.split()))
        d.accept()

    try:
        page.on("dialog", on_dialog)
        page.goto(base + FORM, wait_until="load", referer=base + LIST)
        form = page.locator("#checkform")
        if form.count() != 1 or "make_member.jsp" not in (form.get_attribute("action") or ""):
            raise PreconditionNotMet("사용자 추가 화면을 열지 못했어요. " + (said[0] if said else "svcadmin 로그인을 확인해 주세요."))
        said.clear()
        for field, value in (("name", a["name"]), ("userid", a["login"]), ("password", secret), ("password_confirm", secret), ("email", a["email"])):
            form.locator(f"#{field}").fill(value)
        dom_click(form.locator("button[type=submit]"))
        errors: list[str] = []

        def settled() -> bool:
            if said or "make_member_form" not in page.url:
                return True
            errors[:] = page.evaluate(_ERRORS)
            return bool(errors)
        try:
            wait_until(settled, timeout=20, poll=0.3, description="계정 저장 결과")
        except TimeoutExpiredError:
            return "저장을 눌렀지만 20초 안에 응답이 없어요"
        return " / ".join(t.replace(secret, "***") for t in dict.fromkeys(said + errors))
    finally:
        page.close()
