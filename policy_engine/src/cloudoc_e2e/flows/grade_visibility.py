"""등급 문서가 **보이는** 전제 — 내 계정에 등급 권한 정책(li_00236 값 · li_00237 배포)이 걸려 있나 (11/09).

왜: 11/09 사용자 계정에 등급 권한 정책이 빠져 있었다(조직도 내 줄·부서 줄 '- 정책 상속', 위로 아무것도 없음) →
  문서함의 등급 문서가 하나도 안 보였고, 등급 문서가 필요한 테스트가 '등급 문서가 없습니다'로 조용히 skip 됐다.
  테스트가 매긴 1등급 파일도 안 보이게 돼 지우지 못한 채 남았다. 팀원마다 계정 정책이 다를 수 있다.

- `policy_state` — 읽기만: 내 줄에 보이는 이름, 조직도를 올라가며 찾은 실제 정책 이름(없으면 '').
- `ensure_visible` — 실제 정책이 **없을 때만** 내 계정에 기준 정책(Autotest_level_allow = '전체 허용' 사본, 등급 권한
  테스트와 같은 것)을 걸고, 되돌릴 항목(restore_entry)을 돌려준다. `restore` 가 그걸로 원래대로(상속이면 '지정하지 않음')
  되돌리고 내 줄 표시가 처음과 같은지 확인한다. 남의 정책·부서 정책은 건드리지 않는다(내 계정 줄만).
"""
from __future__ import annotations

import logging
from typing import Any, Callable

log = logging.getLogger("cloudoc.grade_visibility")

#: 기준 정책 — 등급 권한 효과 테스트(tests/e2e/_grade_effect.py)와 같은 이름·원본
BASE_POLICY = "Autotest_level_allow"
ALLOW_SOURCE = "전체 허용"


#: 실행 중 한 번 고른 원본 — {base_url: {name, why, counts}}
_ALLOW_PICK: dict[str, dict[str, Any]] = {}


def allow_source(vp: Any, *, grade: str = "04", limit: int = 20) -> dict[str, Any]:
    """기준 정책을 뜰 원본 = **금지 칸이 가장 적은** 등급 권한 정책(읽기만). '전체 허용'이 있으면 그것(200.7 그대로).
    ★ 11/27 200.5: '전체 허용' 이 없어 기준 정책을 못 만들고 등급 테스트가 다 건너뛰었다(정책 이름은 서버마다 다름 — 실행 때 찾는다).
    고르는 법: 우리 사본(Autotest_·E2E_) 빼고 앞 limit 개를 읽어 그 등급 줄 금지 칸 수 → 같으면 전체 금지 칸 수가 적은 것.
    반환 {name, why, counts}. 못 고르면 name ''."""
    key = str(getattr(vp, "settings", {}).get("web.base_url") if hasattr(vp, "settings") else "") + "|" + grade
    if key in _ALLOW_PICK:
        return _ALLOW_PICK[key]
    vp.open()
    names = [p["name"] for p in vp.list_policies()]
    if ALLOW_SOURCE in names:
        got = {"name": ALLOW_SOURCE, "why": f"'{ALLOW_SOURCE}' 정책이 있음"}
        _ALLOW_PICK[key] = got
        return got
    counts: dict[str, list[int]] = {}
    for n in [x for x in names if not x.startswith(("Autotest_", "E2E_"))][:limit]:
        try:
            vp.open()
            m = vp.read_matrix(name=n) or {}
        except Exception as exc:
            log.info("원본 후보 '%s' 못 읽음: %r", n, exc)
            continue
        row = m.get(grade) or {}
        if row:
            counts[n] = [sum(bool(v) for v in row.values()), sum(bool(v) for r in m.values() for v in (r or {}).values())]
    if not counts:
        return {"name": "", "why": f"'{ALLOW_SOURCE}' 이 없고 등급 {grade} 줄을 읽은 정책도 없음(목록 {names[:8]})"}
    best = min(counts, key=lambda n: counts[n])
    got = {"name": best, "why": f"'{ALLOW_SOURCE}' 이 없어 {grade}등급 금지 칸이 가장 적은 '{best}'(금지 {counts[best][0]}칸)",
           "counts": counts}
    log.info("기준 정책 원본: %s", got["why"])
    _ALLOW_PICK[key] = got
    return got


#: 실행(pytest 세션)이 등록하는 '처음 한 번 확인·맞추기' 함수 — tests/conftest.py grade_visibility_hook. 없으면(스크립트 등) 아무것도 안 함
_HOOK: Callable[[], dict[str, Any]] | None = None
#: 정책을 걸 때마다 +1 — 문서함 훑은 결과(tests/e2e/_grade_docs._SURVEY)를 버리라는 표시(보이는 문서가 바뀜)
GENERATION = 0


#: 지금 테스트가 열어 둔 웹 세션(conftest web_session 이 알려 줌) — ★ 11/09 163747: 테스트 웹 세션이 열린 채 새 브라우저를 띄우니
#  'Playwright Sync API inside the asyncio loop' 로 확인이 실패했다(한 스레드에 sync playwright 둘) → 열려 있으면 그걸 쓴다
_CURRENT_WEB: Any = None


def set_hook(fn: Callable[[], dict[str, Any]] | None) -> None:
    global _HOOK
    _HOOK = fn


def set_current_web(web: Any) -> None:
    global _CURRENT_WEB
    _CURRENT_WEB = web


def current_web() -> Any:
    return _CURRENT_WEB


def need_visible() -> dict[str, Any]:
    """등급 문서를 찾기 전에 부른다 — 실행 중 처음 한 번 내 계정 정책을 확인하고(없으면 --submit 때 기준 정책을 건다) 그 결과.
    훅이 없으면 {}."""
    if _HOOK is None:
        return {}
    try:
        return _HOOK() or {}
    except Exception as exc:   # 확인이 실패해도 테스트는 원래대로(문서함 훑기) 간다 — 이유만 남긴다
        log.warning("등급 권한 정책 확인 실패: %r", exc)
        return {"error": f"{type(exc).__name__}: {exc}"[:200]}


def missing_hint(done: dict[str, Any]) -> str:
    """등급 문서를 못 찾았을 때 skip 이유에 붙일 말 — 정책이 없어서인지(그리고 왜 안 맞췄는지)."""
    if not done:
        return ""
    st = done.get("state") or {}
    if done.get("need") and not done.get("changed"):
        why = done.get("error") or "--submit 없이 돌려 정책을 걸지 않음"
        return (f" · 원인: 내 계정({st.get('login')})에 등급 권한 정책이 없음(조직도 위까지 '정책 상속') → 등급 문서가 안 보임. "
                f"{why} — --submit 으로 돌리면 테스트가 '{BASE_POLICY}' 을 잠깐 걸고 끝에 되돌립니다(또는 관리자 콘솔에서 정책을 거세요)")
    if st.get("effective"):
        return f" · 내 계정 등급 권한 정책 '{st['effective']}' — 그 정책이 등급 문서를 막고 있을 수 있음(목록 보기·읽기 금지)"
    if done.get("error") or st.get("error"):
        return f" · 등급 권한 정책 확인 못 함: {done.get('error') or st.get('error')}"
    return ""


def my_account(settings: Any) -> tuple[str, str]:
    """(login, dept) — test_data.grade_permission_deploy · self_approve('내 설정')."""
    dep = settings.get("test_data.grade_permission_deploy") or {}
    sa = settings.get("test_data.self_approve") or {}
    return str(dep.get("login") or sa.get("login") or ""), str(dep.get("dept_id") or sa.get("dept") or "")


def policy_state(admin: Any, settings: Any) -> dict[str, Any]:
    """{login, dept, shown(내 줄 표시), effective(실제 걸린 정책 이름 — 없으면 ''), chain} 또는 {error}. 읽기만."""
    login, dept = my_account(settings)
    if not (login and dept):
        return {"error": "내 계정 ID·부서 번호 미설정(프로그램 '내 설정')"}
    try:
        ap = admin.grade_permission_apply
        ap.open()
        if not ap.is_accessible():
            return {"error": "등급 권한 배포 화면(li_00237)에 못 들어감 — admin 세션 확인"}
        ap.expand_dept(dept, login)
        shown = ap.current_policy_name(login)
        eff = ap.effective_policy(login)
    except Exception as exc:
        return {"error": f"{type(exc).__name__}: {exc}"[:200]}
    return {"login": login, "dept": dept, "shown": shown, "effective": eff["name"], "chain": eff["chain"][:6]}


def ensure_visible(admin: Any, settings: Any, *, allow_write: bool) -> dict[str, Any]:
    """실제 정책이 없으면 기준 정책을 내 계정에 건다. {state, changed, restore_entry?, error?}.
    allow_write=False(--submit 없음)면 바꾸지 않고 {changed: False, need: True} 만."""
    out: dict[str, Any] = {"changed": False}
    if allow_write:   # ★ 12/10 점검: 끊긴 실행이 건 채 남긴 기준 정책 — 먼저 되돌려야 아래가 그걸 '원래 정책'으로 안 본다
        left = restore_leftovers(admin, settings)
        if left:
            out["leftovers"] = left
    st = policy_state(admin, settings)
    out["state"] = st
    if st.get("error") or st.get("effective"):
        return out
    out["need"] = True
    if not allow_write:
        return out
    from .policy_setup import ensure_policy

    vp = admin.secure_level_permission
    src = allow_source(vp)
    out["allow_source"] = src
    made = ensure_policy(vp, name=BASE_POLICY, source_name=src.get("name") or ALLOW_SOURCE, allow_write=True)
    out["base_policy"] = made
    if not made.get("ok"):
        out["error"] = f"기준 정책 '{BASE_POLICY}' 을 못 만듦: {made.get('error') or made}"
        return out
    ap = admin.grade_permission_apply
    ap.open()
    dep = ap.deploy(dept_id=st["dept"], login=st["login"], policy_name=BASE_POLICY, allow_write=True)
    out["deploy"] = {k: dep.get(k) for k in ("result", "before_policy_id")}
    out["restore_entry"] = dep.get("restore_entry")
    from .. import run_marker
    run_marker.write(MARKER_KIND, settings, {"state": st, "restore_entry": out["restore_entry"], "changed": True}, st["login"])
    ap.open()
    ap.expand_dept(st["dept"], st["login"])
    out["shown_after"] = ap.current_policy_name(st["login"])
    out["changed"] = True
    log.info("내 계정에 등급 권한 정책이 없어 '%s' 을 걸었습니다(끝에 되돌림): %s", BASE_POLICY, out["shown_after"])
    return out


def restore(admin: Any, settings: Any, done: dict[str, Any]) -> dict[str, Any]:
    """ensure_visible 이 건 것을 되돌리고 내 줄 표시가 처음과 같은지. 바꾼 게 없으면 {skipped}."""
    if not done.get("changed") or not done.get("restore_entry"):
        return {"skipped": True}
    st = done["state"]
    ap = admin.grade_permission_apply
    ap.open()
    ap.expand_dept(st["dept"], st["login"])
    res = ap.apply([done["restore_entry"]], allow_write=True)
    ap.open()
    ap.expand_dept(st["dept"], st["login"])
    now = ap.current_policy_name(st["login"])
    ok = now == st["shown"]
    log.info("등급 권한 정책 되돌림: %s → 지금 %r (처음 %r)", res, now, st["shown"])
    if ok:
        from .. import run_marker
        run_marker.drop(MARKER_KIND, settings, st["login"])
    return {"result": res, "now": now, "was": st["shown"], "ok": ok}


#: 끊긴 실행 기록 — results/grade_visibility_pending_<서버>_<아이디>.json(ensure_visible 이 기준 정책을 건 직후 씀)
MARKER_KIND = "grade_visibility_pending"


def restore_leftovers(admin: Any, settings: Any) -> list[dict[str, Any]]:
    """끊긴 실행이 내 계정에 기준 정책을 건 채 남겼으면 되돌린다. 지금 걸린 게 기준 정책이 아니면(사람이 이미 고침 등) 기록만 지운다."""
    from .. import run_marker
    from ..web.pages.admin_apply_page import same_policy
    out: list[dict[str, Any]] = []
    for p, data in run_marker.leftovers(MARKER_KIND, settings):
        st = data.get("state") or {}
        rec: dict[str, Any] = {"file": p.name, "login": st.get("login"), "was": st.get("shown")}
        try:
            ap = admin.grade_permission_apply
            ap.open()
            ap.expand_dept(st["dept"], st["login"])
            now = ap.current_policy_name(st["login"])
            rec["now"] = now
            if not same_policy(now, BASE_POLICY) or not data.get("restore_entry"):
                rec["cleared"] = True   # 기준 정책이 아니다 — 되돌릴 것 없음
                p.unlink(missing_ok=True)
            else:
                rec.update(restore(admin, settings, {"changed": True, "state": st, "restore_entry": data["restore_entry"]}))
                if rec.get("ok"):
                    p.unlink(missing_ok=True)
        except Exception as exc:
            rec.update(ok=False, error=f"{type(exc).__name__}: {exc}"[:200])
        log.warning("끊긴 실행이 남긴 등급 권한 정책 처리: %s", rec)
        out.append(rec)
    return out
