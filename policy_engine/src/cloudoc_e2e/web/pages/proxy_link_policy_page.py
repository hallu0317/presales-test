"""관리자 콘솔 — 대외용 링크메일/웹링크 정책 **값(설정)** 화면(li_90091). 문서링크 정책 값 화면(li_90089)과 같은 틀.

12/10 200.5 측정(scripts/probe_link_grade_custom.py — 저장 안 함):
  값 불러오기 = proxy_weblink_policy_item_list.jsp · 응답 모양·칸 이름·숨은 칸(<유형>SLvApproveTypeCustom)·저장 함수(apply_policy)가
  문서링크와 **같다**(받는 사람 유형마다 한 묶음, 'employee||…' 글자로 보냄). 그래서 DoclinkPolicyPage 를 그대로 쓴다.
  저장·사본 주소는 아직 못 쟀다 → 사본은 화면에서 찾고(_discover_copy_ajax), 저장은 '이 화면 주소의 POST 중 값 불러오기가 아닌 것'을
  응답으로 본다(실제 주소는 로그에 남긴다 — 처음 저장할 때 확인).
안전: 쓰기는 allow_write=True 일 때만 · 테스트는 자기 계정 전용 사본에만 쓴다.
"""
from __future__ import annotations

from typing import Any

from .doclink_policy_page import DoclinkPolicyPage


class ProxyLinkPolicyPage(DoclinkPolicyPage):
    """대외용 링크메일/웹링크 정책 값 화면(li_90091)."""

    value_path = "/adminsvc/mgmt_link/proxy_weblink_policy.jsp?adminCode=li_90091"
    item_list_ajax = "proxy_weblink_policy_item_list.jsp"
    save_ajax = ""          # 미측정 — _is_save_response 로 고른다
    copy_ajax = ""          # 미측정 — 화면에서 찾는다(_discover_copy_ajax)
    rename_ajax = "proxy_weblink_policy_rename"

    def _is_save_response(self, r: Any) -> bool:
        url = r.url.split("?")[0].rsplit("/", 1)[-1]
        return (r.request.method == "POST" and url.startswith("proxy_weblink_policy")
                and not any(w in url for w in ("item_list", "copy", "rename", "del", "modal", "apply_policy")))
