"""테스트용 **전용 정책이 없으면 만든다**(10/15).

왜: 전용 정책(자가승인 Autotest_selfapprove · 변경 Autotest_chg_* · 등급 Autotest_level_allow)은 여태
`scripts/setup_*.py` 를 사람이 미리 돌려야 했다. 안 돌리면 테스트가 조용히 전부 건너뛴다 — 실행 화면에서
버튼만 누르는 팀원에겐 "왜 다 건너뛰지?" 가 된다(10/15 200.5 에서 실제로 그랬다).

만드는 방법은 사람이 쓰던 것과 같다: **지금 쓰이는 정책을 사본으로 뜨고 이름을 바꾼다**(값이 같은 데서
출발해야 다른 축이 그대로 유지된다). 이 동작 자체는 `-m policycrud` 가 검증한다.

★ 만든 정책은 **지우지 않는다**(다음 실행에서 다시 쓴다). 그래서 쓰기(--submit)일 때만 만든다.
"""
from __future__ import annotations

from typing import Any

from ..core.logging_setup import get_logger

log = get_logger("flow.policy_setup")


def ensure_policy(value_page: Any, *, name: str, source_name: str, allow_write: bool = False) -> dict[str, Any]:
    """`name` 정책이 없으면 `source_name` 의 사본으로 만든다. {'existed'|'created'|'renamed'|'dryrun', ...}

    서버는 사본에 '- 사본' 을 붙인다 → 같은 호출에서 이름까지 정리한다(10/12 변경 정책에서 두 번 돌려야 했던 문제).
    이미 '<이름>- 사본' 만 남아 있으면 이름만 고친다.
    """
    value_page.open()
    policies = value_page.list_policies()
    names = [p["name"] for p in policies]
    out: dict[str, Any] = {"name": name, "source": source_name, "policies": len(names)}
    # ★ 12/10 점검: '이미 있음'·'이름만 고침'은 ok 를 안 넣어, ok 만 보는 호출(grade_visibility 등)이 '못 만듦'으로 멈췄다
    #   (팀원 서버에 Autotest_level_allow 가 이미 있으면 등급 문서 준비가 실패) → 세 결과 모두 ok 를 넣는다
    if name in names:
        out["result"] = "existed"
        out["ok"] = True
        return out
    leftover = next((p for p in policies if p["name"] in (f"{name}- 사본", f"{name} - 사본")), None)
    if leftover is not None:
        out["result"] = "renamed"
        out["rename"] = value_page.rename_policy(policy_id=leftover["id"], new_name=name, allow_write=allow_write)
        value_page.open()
        out["ok"] = name in [p["name"] for p in value_page.list_policies()]
        return out
    if source_name not in names:
        out["result"] = "no_source"
        out["error"] = f"원본 '{source_name}' 이(가) 목록에 없습니다: {names}"
        return out
    if not allow_write:
        out["result"] = "dryrun"
        out["ok"] = False
        return out
    created = value_page.create_from_copy(source_name=source_name, new_name=name, allow_write=True)
    out["created"] = created
    out["result"] = "created"
    if created.get("id") and created.get("name") != name:
        value_page.open()
        out["rename"] = value_page.rename_policy(policy_id=created["id"], new_name=name, allow_write=True)
    value_page.open()
    out["ok"] = name in [p["name"] for p in value_page.list_policies()]
    log.info("전용 정책 만듦: %r (원본 %r) ok=%s", name, source_name, out["ok"])
    return out


#: 통합정책 관리 화면에서 '문서 반출 정책' 칸(select name) — admin_console_inventory li_00259 실측
EXPORT_SLOT = "doc_export_policy"


def ensure_automation_policies(admin: Any, settings: Any, *, current_total: str, export_fallback: str = "",
                               link: bool = False) -> dict[str, Any]:
    """반출 전용 정책(test_data.policy_name, 200.7 'Autotest')과 자동화 통합정책(test_data.deploy.total_policy,
    200.7 'Autotest_matrix')이 **이 서버에 없으면 만든다**(11/13 사용자 — 둘만 '최초 1회 수동 세팅'으로 남아 있었다).
    ① 통합정책: 신청자에게 **지금 걸린 통합정책**(current_total)의 사본 → 이름 정리
    ② 반출 정책: 그 통합정책의 '문서 반출 정책' 칸에 묶인 정책의 사본 → 이름 정리
    ③ 둘 중 하나라도 새로 만들었으면, 자동화 통합정책의 '문서 반출 정책' 칸을 반출 전용 정책으로 → 저장 → 다시 읽어 확인
       (반출 매트릭스가 바꾸는 정책이 신청자에게 실제로 닿게 — 안 그러면 결과가 조용히 틀린다)
    배포(신청자에게 걸기)는 여기서 하지 않는다 — conftest applicant_deployment 가 정책 묶어 두기로 걸고 파일 끝에 되돌린다.
    [새 서버 준비](12/22): current_total = 사람이 고른 원본 · export_fallback = 칸이 비었을 때 복사할 반출 정책 ·
    link = 이미 둘 다 있어도 칸이 안 이어졌으면 잇는다(만들다 끊긴 경우).
    쓰기라 --submit 일 때만 부른다. 못 만들면 PreconditionNotMet(이유)."""
    from ..core.errors import PreconditionNotMet
    from ..web.pages.total_policy_mgmt_page import TotalPolicyMgmtPage

    total_name = str(settings.get("test_data.deploy.total_policy") or "").strip()
    export_name = str(settings.get("test_data.policy_name") or "").strip()
    out: dict[str, Any] = {"total": total_name, "export": export_name, "current_total": current_total}
    if not (total_name and export_name):
        raise PreconditionNotMet("test_data.policy_name · test_data.deploy.total_policy 를 채우세요.")
    created = False

    mgmt = TotalPolicyMgmtPage(admin.page, settings)
    mgmt.open()
    if total_name not in [p["name"] for p in mgmt.list_policies()]:
        source = (current_total or "").replace(" - 정책 상속", "").strip()
        if not source or source == total_name:
            raise PreconditionNotMet(f"자동화 통합정책 '{total_name}' 이 없고, 사본을 뜰 원본(신청자에게 걸린 통합정책)도 못 읽음({current_total!r})")
        made = ensure_policy(mgmt, name=total_name, source_name=source, allow_write=True)
        out["total_made"] = made
        if made.get("result") == "no_source" or (made.get("result") == "created" and not made.get("ok")):
            raise PreconditionNotMet(f"자동화 통합정책 '{total_name}' 을 만들지 못했습니다: {made.get('error') or made}")
        created = True

    def total_id() -> str:
        mgmt.open()
        pol = next((p for p in mgmt.list_policies() if p["name"] == total_name), None)
        if pol is None:
            raise PreconditionNotMet(f"통합정책 관리 화면에 '{total_name}' 이 없음(방금 만든 뒤에도)")
        return pol["id"]

    ep = admin.policy   # 반출 정책 값 화면(ExportPolicyPage)
    ep.open()
    if export_name not in [p["name"] for p in ep.list_policies()]:
        mgmt.read(policy_id=total_id())
        source = mgmt.shown(EXPORT_SLOT)
        if not source or "사용안" in source.replace(" ", ""):
            source = export_fallback or source
        out["export_source"] = source
        if not source or "사용안" in source.replace(" ", ""):
            raise PreconditionNotMet(f"반출 전용 정책 '{export_name}' 이 없고, 통합정책 '{total_name}' 의 '문서 반출 정책' 칸이 비어 "
                                     f"사본을 뜰 원본이 없음({source!r})")
        made = ensure_policy(ep, name=export_name, source_name=source, allow_write=True)
        out["export_made"] = made
        if made.get("result") == "no_source" or (made.get("result") == "created" and not made.get("ok")):
            raise PreconditionNotMet(f"반출 전용 정책 '{export_name}' 을 만들지 못했습니다: {made.get('error') or made}")
        created = True

    if created or link:
        pid = total_id()
        mgmt.read(policy_id=pid)
        if mgmt.shown(EXPORT_SLOT) != export_name:
            out["slot_set"] = mgmt.choose(EXPORT_SLOT, export_name, allow_write=True)
            out["slot_saved"] = mgmt.apply(allow_write=True)
            mgmt.open()
            mgmt.read(policy_id=pid)
        out["slot_now"] = mgmt.shown(EXPORT_SLOT)
        if out["slot_now"] != export_name:
            raise PreconditionNotMet(f"통합정책 '{total_name}' 의 '문서 반출 정책' 칸에 '{export_name}' 이 안 들어감({out['slot_now']!r})")
    out["created"] = created
    log.info("자동화 정책 준비: %s", out)
    return out
