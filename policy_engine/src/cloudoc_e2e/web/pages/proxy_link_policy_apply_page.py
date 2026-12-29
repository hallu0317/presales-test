"""관리자 콘솔 — 대외용 링크메일/웹링크 정책 '적용' 화면 (li_90092) — **읽기만**(신청자에게 걸린 정책 이름).

문서링크 정책 적용(li_90090, DoclinkPolicyApplyPage)과 같은 모양(조직도 + selectPolicy 라디오 'id,이름')으로 보고
AdminApplyPage 를 그대로 쓴다(11/03 — 링크 결재 시점 테스트가 정책 결재 방법을 실행 때 읽으려고).
적용 POST = proxy_weblink_policy_apply_policy.jsp {applyPolicy: JSON(selectPolicyArr)} — 12/10 200.5 화면의 ApplyPolicy() 본문에서 읽음
(문서링크 적용과 같은 모양). 등급별 세부 설정 테스트가 계정 전용 사본을 걸고 되돌릴 때 쓴다.
"""
from __future__ import annotations

from .admin_apply_page import AdminApplyPage


class ProxyLinkPolicyApplyPage(AdminApplyPage):
    """대외용 링크메일/웹링크 정책 적용(li_90092)."""

    apply_path = "/adminsvc/mgmt_link/proxy_weblink_policy_apply.jsp?adminCode=li_90092"
    apply_post = "/adminsvc/mgmt_link/proxy_weblink_policy_apply_policy.jsp"
