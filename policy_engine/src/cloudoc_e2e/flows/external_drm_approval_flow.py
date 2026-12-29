"""외부DRM 반출 전구간 조립 flow: 신청(에이전트) → 승인(웹) → 다운로드(웹) → 반출물 검증.

`export_approval_flow.py`(문서반출)의 외부DRM 판. run_drm_e2e.py 스크립트의 조립을 재사용 가능한
flow 로 옮겨 pytest 에서 쓴다.

승인 모드 두 갈래(web-approval-detail-page / drm-export-e2e 메모리):
- self : 신청자 본인이 승인권자(자가승인, docAction=allow 전제). 승인 세션 = 신청자 세션.
- other: 다른 승인권자가 승인. 승인 세션 = 그 승인권자 세션.
**다운로드(링크복사)는 항상 신청자 세션** — 승인자와 다를 수 있다(타인승인).

세션은 호출자가 RoleSession 으로 넣는다(conftest 픽스처). 페이지오브젝트는 approve_session.drm_approval /
applicant_session.drm_request_list 로 얻는다.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from ..core.ids import extract_correlation_id
from ..core.logging_setup import get_logger
from ..drm_artifact import verify_drm_artifact
from ..reporting.recorder import TestRecorder
from ..windows.app import CloudocApp
from .external_drm_flow import ExternalDrmExportFlow, ExternalDrmInput

log = get_logger("flow.drm_approval")


@dataclass
class ExternalDrmApprovalInput:
    request: ExternalDrmInput
    #: 'self' | 'other'. self=본인 승인, other=타인 승인.
    mode: str = "self"
    #: 결재 동작: "approve"(승인) 또는 "reject"(반려). 반려면 알림·다운로드·검증 스킵.
    action: str = "approve"
    approve_reason: str = "E2E 승인"
    #: 반출물 다운로드 저장 폴더(검증용). 비우면 다운로드/검증 생략.
    download_dir: str = ""
    #: 승인 후 신청자 에이전트에 승인 알림이 뜨는지 검증(트레이 알림 관리).
    verify_notification: bool = True
    #: >0 이면 **승인 전에** 이 시간(초) 동안 신청자 신청목록에 다운로드 링크가 생기는지 본다(결재 시점 측정).
    #: 링크가 있으면 download_dir/pre 에 실제로 받아 본다. 반려면 반려 뒤에도 같은 확인(링크·실제 다운로드).
    pre_approval_check: float = 0.0


@dataclass
class ExternalDrmApprovalOutcome:
    request: dict[str, Any] | None = None
    submitted: bool = False
    submit_status: str = ""
    approver_missing: bool = False
    approve_result: dict[str, Any] = field(default_factory=dict)
    approved: bool = False
    rejected: bool = False
    logged: bool = False
    log_status: str = ""
    applicant_logged: bool = False
    applicant_log_status: str = ""
    notified: bool = False
    notification: dict[str, Any] | None = None
    downloaded: bool = False
    download_path: str = ""
    artifact: dict[str, Any] = field(default_factory=dict)
    #: 승인 전 확인(pre_approval_check>0). {row, has_download, downloaded, artifact} / None = 확인 안 함.
    before_approval: dict[str, Any] | None = None
    #: 반려 뒤 확인(pre_approval_check>0 인 반려). 같은 형식.
    after_reject: dict[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "request": self.request, "submitted": self.submitted, "submit_status": self.submit_status,
            "approver_missing": self.approver_missing, "approve_result": self.approve_result,
            "approved": self.approved, "rejected": self.rejected,
            "logged": self.logged, "log_status": self.log_status,
            "applicant_logged": self.applicant_logged, "applicant_log_status": self.applicant_log_status,
            "notified": self.notified, "notification": self.notification,
            "downloaded": self.downloaded,
            "download_path": self.download_path, "artifact": self.artifact,
            "before_approval": self.before_approval, "after_reject": self.after_reject,
        }


class ExternalDrmApprovalFlow:
    """외부DRM 신청→승인→다운로드→검증 조립."""

    def __init__(self, cloudoc: CloudocApp, approve_session: Any, applicant_session: Any,
                 recorder: TestRecorder | None = None, admin_session: Any = None):
        self.cloudoc = cloudoc
        self.approve = approve_session       # RoleSession (승인자)
        self.applicant = applicant_session   # RoleSession (신청자, 다운로드)
        self.recorder = recorder
        self.admin_session = admin_session   # 있으면 5단계 로그 확인(DRM 신청 처리 이력 li_00211)

    def run(self, spec: ExternalDrmApprovalInput) -> ExternalDrmApprovalOutcome:
        out = ExternalDrmApprovalOutcome()

        # 1. 신청 (에이전트 v2 마법사). 신청 시각 = 알림을 이 이후 것만 보는 기준.
        self._requested_at = datetime.now()
        req = ExternalDrmExportFlow(self.cloudoc, self.recorder).run(spec.request)
        out.request = req.to_dict()
        out.submitted = req.submitted
        out.submit_status = req.submit_status
        out.approver_missing = req.approver_missing

        if spec.request.approver and req.approver_missing:
            log.warning("지정 승인권자가 콤보에 없음(자가승인 꺼짐/미적용?) — 승인 단계 생략.")
            return out
        if not spec.request.submit:
            return out
        if not (req.submit_status and "완료" in req.submit_status):
            log.warning("신청 완료 신호 없음 — 이후 단계 생략.")
            return out

        title = spec.request.target_file  # 제목=파일명(=상관 ID 담김)

        # 1.5 승인 전 다운로드 가능 여부(옵트인) — 결재방법이 받을 수 있는 시점을 바꾸는지.
        if spec.pre_approval_check > 0:
            with self._step("승인 전 다운로드 확인") as step:
                out.before_approval = self._download_state(title, spec, watch=spec.pre_approval_check, tag="pre")
                step.data.update(out.before_approval)

        # 2. 결재 (웹, approve_session = self:본인 / other:타인). action 으로 승인/반려 분기.
        with self._step("외부DRM 웹 결재") as step:
            approval = self.approve.drm_approval
            approval.open()
            if not approval.is_authenticated():
                raise _SessionExpired("승인자 웹 세션 만료 — save_login 으로 다시 저장하세요.")
            if spec.action == "reject":
                res = approval.reject(title, reason=spec.approve_reason,
                                      request_reason=spec.request.reason or "")
                out.approve_result = res
                out.rejected = res.get("status") == "rejected"
                step.data["reject_result"] = res
                self._verify_log(out, title, expect="반려")  # 5단계
                if spec.pre_approval_check > 0:
                    with self._step("반려 뒤 다운로드 확인") as rstep:
                        out.after_reject = self._download_state(
                            title, spec, watch=spec.pre_approval_check, tag="after_reject")
                        rstep.data.update(out.after_reject)
                return out   # 반려는 알림·다운로드·검증 없음
            res = approval.approve(title, reason=spec.approve_reason,
                                   request_reason=spec.request.reason or "")
            out.approve_result = res
            out.approved = res.get("status") == "approved"
            step.data["approve_result"] = res

        if not out.approved:
            return out

        # 5. 로그 확인 (관리자 DRM 이력 li_00211 에 '승인'으로 남았나). admin_session 있을 때만.
        self._verify_log(out, title, expect="승인")

        # 3. 승인 알림 검증 (신청자 에이전트, 트레이 → 알림 관리). DRM 도 승인 완료 시 알림이 온다.
        if spec.verify_notification:
            with self._step("외부DRM 승인 알림 검증") as step:
                note = self._check_notification(title)
                out.notification = note.to_dict() if note else None
                out.notified = note is not None
                step.data["notified"] = out.notified

        if not spec.download_dir:
            return out

        # 4. 다운로드 (웹, 항상 신청자 세션) + 5. 반출물 검증
        with self._step("반출물 다운로드+검증") as step:
            req_list = self.applicant.drm_request_list
            req_list.open()
            row = req_list.find(title)
            if not row or not row.has_download:
                step.data["note"] = "신청목록에서 승인건/링크 못 찾음"
                return out
            dest = req_list.download_artifact(row, spec.download_dir)
            if not dest:
                step.data["note"] = "다운로드 실패"
                return out
            out.downloaded = True
            out.download_path = str(dest)
            marker = extract_correlation_id(title) or ""
            chk = verify_drm_artifact(str(dest), original_marker=marker or None)
            out.artifact = chk.to_dict()
            step.data["download"] = str(dest)
            step.data["artifact"] = out.artifact

        return out

    def _download_state(self, title: str, spec: ExternalDrmApprovalInput, *, watch: float, tag: str) -> dict:
        """신청자 신청목록에서 이 건의 상태·다운로드 링크를 watch 초 동안 본다. 링크가 생기면 멈추고
        download_dir/<tag> 에 실제로 받아 검증까지(링크만 있고 못 받는 경우를 가르려고). 신청 안 바꿈."""
        from pathlib import Path
        req_list = self.applicant.drm_request_list
        end = time.monotonic() + watch
        row = None
        while True:
            req_list.open()
            row = req_list.find(title, timeout=5)
            if (row and row.has_download) or time.monotonic() >= end:
                break
            time.sleep(3)
        state: dict[str, Any] = {"row": row.to_dict() if row else None,
                                 "has_download": bool(row and row.has_download),
                                 "downloaded": False}
        if row and row.has_download and spec.download_dir:
            dest_dir = Path(spec.download_dir) / tag
            dest_dir.mkdir(parents=True, exist_ok=True)
            dest = req_list.download_artifact(row, str(dest_dir))
            state["downloaded"] = bool(dest)
            if dest:
                marker = extract_correlation_id(title) or ""
                state["artifact"] = verify_drm_artifact(str(dest), original_marker=marker or None).to_dict()
        return state

    def _check_notification(self, correlation_id: str):
        """신청자 에이전트 트레이 → 알림 관리에서 승인 알림을 찾는다(새로고침 먼저, 폴링 캡)."""
        from ..windows.pages.notification_center import NotificationCenterPage
        from ..windows.pages.tray import TrayPage

        driver = self.cloudoc.driver
        settings = self.cloudoc.settings
        page = NotificationCenterPage.find_open(driver, settings)
        if page is None:
            TrayPage(driver, settings).open_notification_center()
            # 고정 1초 대신 창이 뜰 때까지(10/14)
            page = NotificationCenterPage.require_open(driver, settings, wait=driver.timeouts.default)
        return page.await_approval(correlation_id, since=getattr(self, "_requested_at", None))

    def _verify_log(self, out: "ExternalDrmApprovalOutcome", title: str, *, expect: str) -> None:
        """5단계 다관점: 관리자 DRM 이력(li_00211, 권위) + 신청자 DRM 신청목록(신청자 관점)."""
        if not title:
            return
        # (1) 관리자 이력(권위).
        if self.admin_session is not None:
            from ..web.pages.admin_history_page import DrmHistoryPage
            with self._step("로그 확인(관리자 DRM 이력)") as step:
                hist = DrmHistoryPage(self.admin_session.page, self.admin_session.settings)
                hist.open()
                if not hist.is_accessible():
                    step.data["log_error"] = "DRM 이력 화면 접근 불가(admin 세션?)"
                else:
                    status = hist.status_of(title, like_value=title)
                    out.log_status = status or ""
                    out.logged = status is not None and expect in status
                    step.data["log_status"] = status
                    step.data["logged"] = out.logged
        # (2) 신청자 DRM 신청목록(신청자 관점). row.approved/rejected 는 '완료/반려' 기준(정규화됨).
        if self.applicant is not None:
            with self._step("로그 확인(신청자 DRM 신청목록)") as step:
                req = self.applicant.drm_request_list
                req.open()
                row = req.find(title, timeout=12.0)
                if row is None:
                    step.data["log_error"] = "신청목록에서 건 못 찾음"
                else:
                    out.applicant_log_status = row.status
                    out.applicant_logged = row.rejected if expect == "반려" else row.approved
                    step.data["applicant_log_status"] = row.status
                    step.data["applicant_logged"] = out.applicant_logged

    def _step(self, name: str):
        if self.recorder is not None:
            return self.recorder.step(name)
        return _NullStep(name)


class _SessionExpired(RuntimeError):
    pass


class _NullStep:
    def __init__(self, name: str):
        self.name = name
        self.data: dict[str, Any] = {}

    def __enter__(self):
        log.info("[step] %s", self.name)
        return self

    def __exit__(self, *a):
        return False
