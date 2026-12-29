"""관리자 콘솔 — 통합정책 적용(배포) 화면. AdminApplyPage 의 얇은 서브클래스.

통합정책 하나가 반출·disklock·인쇄·클립보드 등 20여 모듈을 묶어 사용자/부서에 적용된다.
**모든 모듈 정책 배포의 관문.** 공통 로직은 AdminApplyPage 에 있고, 여기선 URL 과 POST
엔드포인트만 지정한다(실측: 적용 화면들은 이 둘만 다르다).
"""
from __future__ import annotations

from ..nav import goto as nav_goto
from .admin_apply_page import ADMIN_HOME, INHERITED_SUFFIX, AdminApplyError, AdminApplyPage

#: 하위호환 별칭(기존 임포트 유지)
TotalPolicyDeployError = AdminApplyError


class TotalPolicyPage(AdminApplyPage):
    apply_path = "/adminsvc/mgmt_total_policy/total_policy_apply.jsp?adminCode=li_00260"
    apply_post = "/adminsvc/mgmt_total_policy/total_policy_apply_policy.jsp"
    #: 통합정책 **구성**(어느 모듈 정책을 묶었나) 화면 — 적용 화면과 다르다
    mgmt_path = "/adminsvc/mgmt_total_policy/total_policy_policy_management.jsp?adminCode=li_00259"

    def module_policy_of(self, *, login: str, dept: str, select_name: str) -> dict:
        """사용자에게 걸린 통합정책이 그 모듈에 **어느 정책**을 묶었는지 읽는다(읽기만, 10/14).

        예: select_name='external_drm_policy' → 외부DRM 반출신청 정책 이름.
        모듈 정책은 사용자에 직접 걸지 않고 통합정책으로 걸린다(사용자 확인) → 이름을 설정에 박지 않고 여기서 읽는다."""
        out: dict = {"login": login, "select": select_name}
        self.open()
        if not self.is_accessible():
            out["error"] = "통합정책 적용 화면 접근 불가(admin 세션?)"
            return out
        self.expand_dept(dept, login)
        label = self.current_policy_name(login) or ""
        out["total_policy_label"] = label
        want = label.replace(INHERITED_SUFFIX, "").strip()   # '이름 - 정책 상속' → 이름
        out["total_policy"] = want
        if not want:
            out["error"] = f"사용자 '{login}' 의 통합정책을 못 읽음"
            return out
        base = str(self.settings.get("web.base_url") or "").rstrip("/")
        nav_goto(self.page, base + self.mgmt_path, wait_until="domcontentloaded", referer=base + ADMIN_HOME)
        frame = next((f for f in self.page.frames if _has_select(f, select_name)), None)
        if frame is None:
            out["error"] = f"통합정책 구성 화면에 '{select_name}' 선택칸이 없음"
            return out
        node = frame.evaluate(
            r"""(want) => {
                const li = [...document.querySelectorAll('[data-policy-name]')]
                    .find(x => (x.getAttribute('data-policy-name') || '') === want);
                return li ? li.id : '';
            }""", want)
        if not node:
            out["error"] = f"통합정책 '{want}' 을 구성 화면 목록에서 못 찾음"
            return out
        # ★ 선택지(option)는 처음부터 다 있다 → 'options 가 생겼나'로 기다리면 **AJAX 로 값이 채워지기 전**에 읽어
        #   기본값 '정책 사용안함' 을 돌려준다(10/14 실제로 그렇게 틀렸다). 값이 바뀌고 멈출 때까지 기다린다.
        read_all = r"""() => [...document.querySelectorAll('select[name]')].map(s => s.name + '=' + s.value).join('|')"""
        before = frame.evaluate(read_all)
        try:
            with self.page.expect_response(lambda r: ".jsp" in r.url and "total_policy" in r.url, timeout=10000):
                frame.locator(f'[id="{node}"]').first.evaluate("e => e.click()")   # DOM click(마우스·좌표 금지)
        except Exception as exc:
            self.log.warning("통합정책 값 AJAX 응답을 못 봤습니다(그래도 값 변화로 기다립니다): %s", exc)
        import time as _time

        end, last, stable = _time.monotonic() + 10.0, None, 0
        while _time.monotonic() < end:
            cur = frame.evaluate(read_all)
            if cur != before and cur == last:
                stable += 1
                if stable >= 1:
                    break
            last = cur
            _time.sleep(0.3)
        else:
            self.log.warning("통합정책 '%s' 의 모듈 값이 10초 안에 안 채워졌습니다 — 읽은 값이 기본값일 수 있습니다.", want)
        out["policy"] = frame.evaluate(
            r"""(n) => { const s = document.querySelector(`select[name="${n}"]`);
                 const o = s && s.options[s.selectedIndex]; return o ? (o.textContent || '').trim() : null; }""",
            select_name)
        return out


def _has_select(frame, name: str) -> bool:
    try:
        return bool(frame.evaluate("(n) => document.querySelectorAll(`select[name=\"${n}\"]`).length > 0", name))
    except Exception:
        return False
