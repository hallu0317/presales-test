"""관리자 콘솔 — 문서링크 정책 **값(설정)** 화면(li_90089). 다른 정책 값 화면과 같은 틀(AdminPolicyValuePage).

실측(2026-10-28, test_secure_doclink_probe policy_page·policy_endpoints):
  값 불러오기 = doclink_policy_item_list.jsp {DomainID, PolicyID} · 저장 = apply_policy() → doclink_policy_item_apply.jsp ·
  사본 = copy_modal → doclink_policy_copy.jsp {PolicyID, PolicyName} → 'success\\r\\n<id>\\t<name>' ·
  이름 변경 = mod_modal → doclink_policy_rename.jsp · 삭제 = del_modal → doclink_policy_delete.jsp('apply exists' = 걸려 있어 못 지움).
다른 화면과 다른 점 — 값 응답이 **받는 사람 유형마다 한 묶음**인 목록이다:
  [{ReceiverType: employee, UseReceiverType, LoginAuth, OTPAuth, PasswordAuth, ApproveType, SLvApproveType, PrivacyApproveType,
    ExpireType, ExpireDay, DefaultExpireDay, MaxDownloadLimit, …}, {affiliate …}, {partners …}]
  화면 칸 이름은 유형이 앞에 붙는다(employee_agent_login_type …). → 값 읽기를 유형별로 펼치고, 글자 칸·유형 체크 칸 쓰기를 더한다.
안전: 쓰기는 allow_write=True 일 때만 · 정책은 공유 가변 상태 — 테스트는 자기 계정 전용 사본(E2E_문서링크_<아이디>)에만 쓴다.
"""
from __future__ import annotations

from typing import Any

from .admin_policy_value_page import AdminPolicyValuePage

RECEIVERS = ("employee", "affiliate", "partners")
_RADIO = ("require", "option")
_APPROVE = ("pre", "post", "all", "block")
_SEC = ("all_pre", "all_post", "all_all", "all_block", "custom")

#: 값 응답 키 → 화면 칸 이름 꼬리(앞에 '<유형>_')
_KEYS = {"LoginAuth": "agent_login_type", "OTPAuth": "email_otp_auth_type", "PasswordAuth": "pwd_auth_type",
         "ApproveType": "approve_type", "SLvApproveType": "security_approve_type", "PrivacyApproveType": "privacy_approve_type",
         "ExpireType": "download_expiration_date", "ExpireDay": "download_expiration_date_term",
         "DefaultExpireDay": "download_expiration_default_date_term",
         # '승인 사용' 체크 칸(값 'yes'/'no') — 10/28 값 응답 실측(UseApprove). 11/16 문서링크 정책 맞추기(flows/doclink_policy_pin)가 읽고 쓴다
         "UseApprove": "approve_use",
         # '보안 등급별 세부 설정'(security_approve_type=custom)의 등급별 값 — '01,pre;02,block;…' · 안 쓰면 'no'(12/10 200.5 측정:
         #   창 [확인]이 숨은 칸 <Employee|Affiliate|Partners>SLvApproveTypeCustom 에 이 글자를 넣고 저장(apply_policy)이 그대로 보낸다)
         "SLvApproveTypeCustom": "security_approve_custom"}

#: 숨은 칸 이름 앞(유형 → 화면 이름)
_HIDDEN_PREFIX = {"employee": "Employee", "affiliate": "Affiliate", "partners": "Partners"}


def _fields() -> dict[str, tuple[str, ...]]:
    out: dict[str, tuple[str, ...]] = {}
    for t in RECEIVERS:
        out.update({f"{t}_agent_login_type": _RADIO, f"{t}_email_otp_auth_type": _RADIO, f"{t}_pwd_auth_type": _RADIO,
                    f"{t}_approve_type": _APPROVE, f"{t}_security_approve_type": _SEC, f"{t}_privacy_approve_type": _APPROVE,
                    f"{t}_download_expiration_date": ("fix", "max", "free"), f"{t}_download_max_cnt": ("limit", "0")})
    return out


class DoclinkPolicyPage(AdminPolicyValuePage):
    """문서링크 정책 값 화면(li_90089)."""

    value_path = "/adminsvc/mgmt_link/doclink_policy.jsp?adminCode=li_90089"
    frame_field = "employee_approve_type"
    item_list_ajax = "doclink_policy_item_list.jsp"
    save_ajax = "doclink_policy_item_apply.jsp"
    copy_ajax = "doclink_policy_copy.jsp"
    rename_ajax = "doclink_policy_rename"
    fields = _fields()

    def _normalize_datapack(self, data: Any) -> dict[str, Any]:
        """유형별 묶음 목록 → {'<유형>_<칸>': 값, …, 'receivers': [켠 유형]} — 화면 칸 이름과 같은 키로."""
        rows = data if isinstance(data, list) else (data.get("list") if isinstance(data, dict) else None) or []
        out: dict[str, Any] = {"receivers": []}
        for r in rows:
            t = str(r.get("ReceiverType") or "")
            if t not in RECEIVERS:
                continue
            if str(r.get("UseReceiverType")) == "yes":
                out["receivers"].append(t)
            for k, tail in _KEYS.items():
                if r.get(k) not in (None, ""):
                    out[f"{t}_{tail}"] = str(r[k])
            lim = int(r.get("MaxDownloadLimit") or 0)
            out[f"{t}_download_max_cnt"] = "limit" if lim > 0 else "0"
            if lim > 0:
                out[f"{t}_download_max_cnt_limit"] = str(lim)
        out["equalValue"] = list(out["receivers"])   # 화면 칸 이름(유형 체크 칸 name=equalValue)과 같은 키로도
        return out

    def set_values(self, values: dict[str, Any], *, allow_write: bool = False) -> dict[str, Any]:
        """화면 칸을 한꺼번에 바꾼다(저장은 apply). values = {'<칸>': 값} — 라디오는 그 값을 고르고, 글자 칸은 값을 넣고,
        'receivers' = 켤 유형 목록(유형 체크 칸 #employee·#affiliate·#partners). 바뀐 뒤 칸 값을 돌려준다."""
        if not allow_write:
            self.log.warning("[드라이런] 문서링크 정책 칸 %s (allow_write=False)", values)
            return {"dryrun": True}
        frame = self._policy_frame() or self.page
        # 등급별 세부 값(숨은 칸)은 'custom' 라디오를 고른 **뒤에** 넣는다 — 순서대로 돌므로 맨 뒤로
        values = {**{k: v for k, v in values.items() if not k.endswith("_security_approve_custom")},
                  **{k: v for k, v in values.items() if k.endswith("_security_approve_custom")}}
        res = frame.evaluate(r"""([values, hiddenPrefix]) => {
            const out = {};
            const fire = e => ['input', 'change', 'keyup', 'blur'].forEach(t => e.dispatchEvent(new Event(t, {bubbles: true})));
            if (values.receivers) {
                for (const t of ['employee', 'affiliate', 'partners']) {
                    const cb = document.getElementById(t);
                    if (cb && cb.checked !== values.receivers.includes(t)) cb.click();
                    if (cb) out['receiver_' + t] = cb.checked;
                }
            }
            for (const [name, value] of Object.entries(values)) {
                if (name === 'receivers') continue;
                if (name.endsWith('_security_approve_custom')) {   // 12/10: 등급별 세부 값 = 창 [확인]이 넣는 숨은 칸에 같은 글자
                    const t = name.split('_')[0];
                    const h = document.querySelector(`input[name="${hiddenPrefix[t]}SLvApproveTypeCustom"]`);
                    if (h) { h.value = String(value); out[name] = h.value; } else { out[name] = '(칸 없음)'; }
                    continue;
                }
                const radio = document.querySelector(`input[type=radio][name="${name}"][value="${value}"]`);
                if (radio) {
                    // ★ 12/03 200.5 123630 측정: '승인 사용'(<유형>_approve_use)이 꺼져 있으면 결재 방식 라디오가 전부 비활성 —
                    //   결재 방식을 정하려면 그 칸을 먼저 켠다(테스트가 그 칸을 직접 정했으면 건드리지 않음)
                    const pre = name.split('_')[0], useName = `${pre}_approve_use`;
                    const use = /_approve_type$/.test(name) && radio.disabled && !(useName in values)
                        ? document.querySelector(`input[type=checkbox][name="${useName}"]`) : null;
                    if (use && !use.checked) { use.click(); out[useName + '(자동)'] = use.checked ? 'yes' : 'no'; }
                    if (!radio.checked) radio.click();
                    if (radio.checked) { out[name] = value; continue; }
                    // ★ 12/03 200.5: all_pre 칸이 있는데 눌러도 안 골라짐 — 왜인지 추측 말고 남긴다(비활성·선택지·지금 골라진 값)
                    const all = [...document.querySelectorAll(`input[type=radio][name="${name}"]`)];
                    out[name] = '(안 골라짐: ' + JSON.stringify({disabled: radio.disabled,
                        shown: !!(radio.offsetParent), options: all.map(r => r.value + (r.disabled ? '(비활성)' : '')),
                        checked: (all.find(r => r.checked) || {}).value || ''}) + ')';
                    continue;
                }
                // 체크 칸(예 '<유형>_approve_use' 승인 사용) — 값 'yes' 면 켜고 그 밖은 끈다(11/16). 저장 뒤 다시 읽어 맞았나는 부르는 쪽이 본다
                const check = document.querySelector(`input[type=checkbox][name="${name}"]`);
                if (check) {
                    const on = ['yes', 'on', 'true', '1'].includes(String(value).toLowerCase());
                    if (check.checked !== on) check.click();
                    out[name] = check.checked ? 'yes' : 'no'; continue;
                }
                const box = document.querySelector(`input[name="${name}"]:not([type=radio]):not([type=checkbox]):not([type=hidden])`);
                if (box) { box.disabled = false; box.value = String(value); fire(box); out[name] = box.value; continue; }
                out[name] = '(칸 없음)';
            }
            // 12/04: 유효기간 '일' 칸 상태를 남긴다(저장이 '유효기간에 값을 입력' 으로 막힐 때 어느 칸이 비었나 보려고)
            out._days = {};
            document.querySelectorAll('input[name$="_download_expiration_date_term"], input[name$="_download_expiration_default_date_term"]')
                .forEach(e => { out._days[e.name] = {value: e.value, disabled: e.disabled}; });
            return out;
        }""", [values, _HIDDEN_PREFIX])
        self.log.info("%s 칸 바꿈(저장 전): %s", type(self).__name__, res)
        return res

    def level_codes(self) -> list[str]:
        """이 서버의 보안등급 코드 목록(숨은 칸 levelCodeList — 12/10 200.5: '01,…,09,12', 12 = 10등급). **저장 안 함**.
        ★ 12/10 104008: 화면을 막 열면 levelCodeList 가 비어 있다(세부 설정 창을 열어야 채워짐 — 측정 때도 창을 연 뒤에 보였다) →
          비었으면 내부직원 칸 '세부 설정'을 고르고 [편집]을 눌러 창을 띄워 읽고, [취소] 뒤 화면을 다시 열어 바꾼 것을 버린다."""
        from ...core.waits import wait_until
        frame = self._policy_frame() or self.page
        read = "() => (document.querySelector('input[name=levelCodeList]') || {}).value || ''"
        raw = frame.evaluate(read)
        if not raw:
            frame.evaluate("""() => { const r = document.querySelector('input[name=employee_security_approve_type][value=custom]');
                                      const use = document.querySelector('input[type=checkbox][name=employee_approve_use]');
                                      if (r && r.disabled && use && !use.checked) use.click();   // 승인 사용이 꺼져 있으면 라디오가 비활성
                                      if (r && !r.disabled) r.click();
                                      const b = document.getElementById('employee_custom_approve_type'); if (b) b.click(); }""")
            try:
                raw = wait_until(lambda: frame.evaluate(read) or None, timeout=8.0, poll=0.3, description="세부 설정 창의 등급 목록")
            except Exception as exc:
                self.log.warning("등급 목록(levelCodeList)을 못 읽음: %s", exc)
                raw = ""
            frame.evaluate("() => { const b = document.getElementById('modal_cancel'); if (b) b.click(); }")
            self.open()   # 고른 라디오를 버린다(저장 안 했으니 서버 값 그대로)
        return [c.strip() for c in str(raw).split(",") if c.strip()]
