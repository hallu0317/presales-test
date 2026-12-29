"""반출 신청 → 승인 → 검증 전 구간 흐름.

실제 테스트 흐름 5단계를 **재사용 가능한 조각들을 조립**해 하나로 엮는다.
각 조각은 독립적으로 쓸 수 있고(다른 시나리오에서 순서만 바꿔 재조합), 이 흐름은
"타인 승인 반출" 한 가지 조립일 뿐이다.

    조각(재사용)                        이 흐름에서의 역할
    ExportRequestFlow      (windows)   1. 에이전트에서 반출 신청 (상관 ID)
    ExportApprovalPage     (web)       2. 승인권자 웹에서 결재
    TrayPage + NotificationCenterPage  3. 신청자 에이전트 알림 검증
    export_artifacts       (fs)        4. 반출물 검증(DOC_EXPORT, 상관 ID)

핵심 제약(실측 2026-09-15)
------------------------
- 웹 세션은 브라우저를 닫으면 죽는다. 그래서 승인권자 컨텍스트를 **열어 둔 채**
  이 흐름 안에서 신청·승인·검증을 오간다(WebSession 을 흐름 밖에서 만들어 주입).
- 신청자와 승인권자는 다른 계정. 쿠키 충돌 때문에
  역할별 격리 컨텍스트가 필요하다(WebSession 이 역할별 context 제공).
- 되돌릴 수 없는 실제 동작(신청 제출·승인)은 submit=True 일 때만.

이 흐름은 화면 라이브러리를 직접 import 하지 않는다 — 조각(Page Object/모듈)만 쓴다.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from datetime import datetime
from typing import Callable, Any

from ..core.ids import extract_correlation_id
from ..core.logging_setup import get_logger
from ..export_artifacts import wait_for_export_artifact
from ..reporting.recorder import TestRecorder
from ..windows.app import CloudocApp
from ..windows.pages.notification_center import NotificationCenterPage
from ..windows.pages.tray import TrayPage
from .export_request_flow import ExportRequestFlow, ExportRequestInput, ExportRequestOutcome

log = get_logger("flow.export_approval")


@dataclass
class ExportApprovalInput:
    """전 구간 흐름 입력."""

    #: 반출 신청 사양(대상 파일·승인권자·제목 등). submit 은 여기서 가져온다.
    request: ExportRequestInput
    #: 승인권자 역할 이름(WebSession.role 키). 예: "approver"
    approver_role: str = "approver"
    #: 결재 동작: "approve"(승인) · "reject"(반려, 알림·반출물 검증은 건너뜀) · "none"(결재하지 않고 신청·승인 전 확인까지만 —
    #: 호출한 쪽이 상세 화면을 따로 본다. 10/21 후결재 반출은 상세에 [반려]가 없어 '반려 불가'를 판정할 때 씀)
    action: str = "approve"
    #: 승인 사유
    approve_reason: str = "E2E 자동화 승인"
    #: 문서함(반출물 검증에 쓸 볼륨 이름/경로). 비우면 request 의 문서함을 쓴다.
    document_store: str = ""
    #: 각 검증 단계를 켤지. 신청만 확인하고 싶으면 끈다.
    verify_approval_notification: bool = True
    verify_export_artifact: bool = True
    #: 반출물 대기 시간(승인 후 생성 시간차). 실측: 승인 직후엔 아직 없다가
    #: 잠시 뒤 DOC_EXPORT 에 생긴다(가상 드라이브 반영 지연 포함). 넉넉히 준다.
    artifact_timeout: float = 90.0
    #: >0 이면 **승인 전에** 이 시간(초) 동안 반출물을 찾아본다 — 선결재/후결재가 반출 시점을 바꾸는지
    #: (후결재 = 신청 즉시 반출?) 확인용. 반려(action=reject)면 반려 뒤 반출물도 본다 — 승인 전에 이미
    #: 있었으면 남았는지, 없었으면 반려 뒤 같은 시간 동안 **안 생기는지**.
    pre_approval_check: float = 0.0


@dataclass
class ExportApprovalOutcome:
    request: ExportRequestOutcome | None = None
    correlation_id: str = ""
    approve_result: dict[str, Any] = field(default_factory=dict)
    approval_notification: dict[str, Any] | None = None
    export_artifact: dict[str, Any] | None = None
    submitted: bool = False
    approved: bool = False
    rejected: bool = False
    logged: bool = False            # 관리자 이력에 기대 상태로 남았는가(5단계, 권위)
    log_status: str = ""            # 관리자 이력에서 읽은 결재 상태
    applicant_logged: bool = False  # 신청자 신청 내역에 기대 상태로 남았는가(신청자 관점)
    applicant_log_status: str = ""  # 신청자 신청 내역에서 읽은 상태
    notified: bool = False
    exported: bool = False
    #: 승인 전 확인(pre_approval_check>0 일 때만). None = 확인 안 함.
    exported_before_approval: bool | None = None
    pre_approval_artifact: dict[str, Any] | None = None
    #: 반려 뒤 반출물이 있나(승인 전 확인을 켠 반려에서만). None = 확인 안 함.
    artifact_after_reject: bool | None = None
    #: (11/12) 신청 창이 고른 승인권자로 결재할 웹 로그인이 없어 결재를 안 함 — 그 이유. '' = 해당 없음
    no_approval: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "correlation_id": self.correlation_id,
            "submitted": self.submitted,
            "approved": self.approved,
            "rejected": self.rejected,
            "logged": self.logged,
            "log_status": self.log_status,
            "applicant_logged": self.applicant_logged,
            "applicant_log_status": self.applicant_log_status,
            "notified": self.notified,
            "exported": self.exported,
            "exported_before_approval": self.exported_before_approval,
            "pre_approval_artifact": self.pre_approval_artifact,
            "artifact_after_reject": self.artifact_after_reject,
            "no_approval": self.no_approval,
            "request": self.request.to_dict() if self.request else None,
            "approve_result": self.approve_result,
            "approval_notification": self.approval_notification,
            "export_artifact": self.export_artifact,
        }


class ExportApprovalFlow:
    """신청(에이전트) → 승인(웹) → 알림·반출물 검증.

    조각을 주입받아 조립한다:
        cloudoc    : CloudocApp (에이전트) — 신청·트레이·알림
        approver   : WebSession.RoleSession — 승인권자 웹 결재함
    """

    def __init__(
        self,
        cloudoc: CloudocApp,
        approver_session: Any,
        recorder: TestRecorder | None = None,
        admin_session: Any = None,
        applicant_session: Any = None,
        session_for: Callable[[str], Any] | None = None,
    ):
        self.cloudoc = cloudoc
        self.approver = approver_session
        #: (11/12) 신청 창이 **실제로 고른** 승인권자(표시 문자열) → 그 사람의 웹 세션(없으면 None).
        #: 설정한 승인권자가 목록에 없어 다른 사람을 고른 경우(ExportRequestInput.approver_fallbacks) 결재 로그인을 맞춘다.
        self.session_for = session_for
        self.recorder = recorder
        #: 관리자 세션(WebSession.RoleSession). 있으면 5단계 로그 확인(신청 처리 이력) 수행.
        self.admin_session = admin_session
        #: 신청자 웹 세션. 있으면 신청자 관점 로그 확인(신청 내역) 수행.
        self.applicant_session = applicant_session

    def run(self, spec: ExportApprovalInput) -> ExportApprovalOutcome:
        outcome = ExportApprovalOutcome()

        # 1. 신청 (에이전트). ExportRequestFlow 재사용. 신청 시각 = 알림을 이 이후 것만 보는 기준.
        self._requested_at = datetime.now()
        request_outcome = ExportRequestFlow(self.cloudoc, self.recorder).run(spec.request)
        outcome.request = request_outcome
        outcome.correlation_id = request_outcome.correlation_id
        outcome.submitted = request_outcome.submitted

        if not spec.request.submit:
            log.info("submit=False: 승인·검증 단계를 건너뜁니다(드라이런).")
            return outcome

        if not outcome.submitted:
            log.warning("신청이 접수되지 않아(status!=submitted) 이후 단계를 건너뜁니다.")
            return outcome

        cid = outcome.correlation_id
        if not cid:
            log.warning("상관 ID 가 없어 승인 단계를 진행할 수 없습니다(제목 입력 실패).")
            return outcome

        # 1.5 승인 전 반출물 확인(옵트인) — 결재방식이 반출 시점을 바꾸는지.
        if spec.pre_approval_check > 0:
            with self._step("승인 전 반출물 확인") as step:
                self._attach_export_diagnostics()
                pre = wait_for_export_artifact(
                    spec.document_store or self._request_store(), correlation_id=cid,
                    timeout=spec.pre_approval_check,
                )
                outcome.exported_before_approval = pre is not None
                outcome.pre_approval_artifact = pre.to_dict() if pre else None
                step.data["exported_before_approval"] = outcome.exported_before_approval
                step.data["artifact"] = outcome.pre_approval_artifact

        if spec.action == "none":
            return outcome

        if self.session_for is not None:
            picked = str((request_outcome.selected_approver or {}).get("display") or "")
            sess = self.session_for(picked)
            if sess is None:
                outcome.no_approval = f"고른 승인권자 {picked!r} 로 결재할 웹 로그인이 없음 — 신청 1건은 결재 대기로 남음"
                log.warning(outcome.no_approval)
                return outcome
            self.approver = sess

        # 2. 결재 (웹, 승인권자). ExportApprovalPage 재사용. action 으로 승인/반려 분기.
        with self._step("승인권자 웹 결재") as step:
            approval = self.approver.approval
            approval.open()
            if not approval.is_authenticated():
                raise _SessionExpired(
                    f"승인권자('{spec.approver_role}') 웹 세션이 만료됐습니다. "
                    "save_login 으로 다시 저장하세요(사용자 웹은 세션 쿠키라 금방 죽습니다)."
                )
            if spec.action == "reject":
                result = approval.reject(cid, reason=spec.approve_reason,
                                         request_reason=spec.request.reason or "")
                outcome.approve_result = result
                outcome.rejected = result.get("status") == "rejected"
                step.data["reject_result"] = result
                # 5. 로그 확인(관리자 이력에 '반려'로 남았나) 후 종료(반려는 알림·반출물 없음).
                self._verify_log(outcome, spec, expect="반려")
                if spec.pre_approval_check > 0:
                    self._check_after_reject(outcome, spec)
                return outcome
            result = approval.approve(cid, reason=spec.approve_reason,
                                      request_reason=spec.request.reason or "")
            outcome.approve_result = result
            outcome.approved = result.get("status") == "approved"
            step.data["approve_result"] = result

        # 5. 로그 확인 (관리자 신청 처리 이력에 '승인'으로 남았나). admin_session 있을 때만.
        self._verify_log(outcome, spec, expect="승인")

        # 3. 승인 알림 검증 (신청자 에이전트). 트레이 → 알림 관리.
        if spec.verify_approval_notification:
            with self._step("승인 알림 검증") as step:
                note = self._check_notification(cid)
                outcome.approval_notification = note.to_dict() if note else None
                outcome.notified = note is not None
                step.data["notified"] = outcome.notified
                step.data["window_state"] = getattr(self, "_notification_window_state", None)

        # 4. 반출물 검증 (파일시스템).
        if spec.verify_export_artifact:
            with self._step("반출물 검증") as step:
                store = spec.document_store or self._request_store()
                self._attach_export_diagnostics()
                artifact = wait_for_export_artifact(
                    store, correlation_id=cid, timeout=spec.artifact_timeout
                )
                outcome.export_artifact = artifact.to_dict() if artifact else None
                outcome.exported = artifact is not None
                step.data["exported"] = outcome.exported
                if artifact:
                    step.data["artifact"] = artifact.to_dict()

        return outcome

    # --- 조각 호출 ---------------------------------------------------------
    def _attach_export_diagnostics(self) -> None:
        """반출물을 못 찾으면 서브프로세스 진단을 결과 파일로 남긴다."""
        if self.recorder is not None:
            import cloudoc_e2e.export_artifacts as _ea
            _ea.diagnostics_sink = lambda fn, content: self.recorder.attach_text(
                fn, content, kind="export_debug"
            )

    def _check_after_reject(self, outcome: ExportApprovalOutcome, spec: ExportApprovalInput) -> None:
        """반려 뒤 반출물. 승인 전에 이미 나갔으면(후결재) 남았나, 아니면(선결재) 반려 뒤에도 안 생기나."""
        with self._step("반려 뒤 반출물 확인") as step:
            if outcome.exported_before_approval:
                # 회수가 있다면 시간이 걸릴 수 있어 10초 동안 지켜본다 — 고정 10초 쉬기 대신 사라지면 바로 끝(10/14)
                store = spec.document_store or self._request_store()
                end = time.monotonic() + 10.0
                while time.monotonic() < end and wait_for_export_artifact(
                        store, correlation_id=outcome.correlation_id, timeout=0.5) is not None:
                    time.sleep(1.0)
                timeout = 1.0
            else:
                # 승인 때처럼 결재 직후 생길 수 있으니 승인 전 확인과 같은 시간 동안 지켜본다.
                timeout = spec.pre_approval_check
            step.data["was_exported_before"] = bool(outcome.exported_before_approval)
            still = wait_for_export_artifact(
                spec.document_store or self._request_store(), correlation_id=outcome.correlation_id,
                timeout=timeout,
            )
            outcome.artifact_after_reject = still is not None
            step.data["artifact_after_reject"] = outcome.artifact_after_reject
            step.data["artifact"] = still.to_dict() if still else None

    def _verify_log(self, outcome: ExportApprovalOutcome, spec: ExportApprovalInput, *, expect: str) -> None:
        """5단계: 결재된 건이 기대 상태(승인/반려)로 로그에 남았는지 다관점 확인.

        관리자 이력(admin_session, 권위) + 신청자 신청 내역(applicant_session, 신청자 관점).
        각 세션이 주입됐을 때만 그 관점을 검사한다."""
        cid = outcome.correlation_id
        if not cid:
            return
        # (1) 관리자 이력(권위) — 파일명으로 좁혀 제목=상관ID 행의 결재 상태.
        if self.admin_session is not None:
            from ..web.pages.admin_history_page import ExportHistoryPage
            with self._step("로그 확인(관리자 이력)") as step:
                hist = ExportHistoryPage(self.admin_session.page, self.admin_session.settings)
                hist.open()
                if not hist.is_accessible():
                    step.data["log_error"] = "이력 화면 접근 불가(admin 세션?)"
                else:
                    status = hist.status_of(cid, like_value=spec.request.target_file)
                    outcome.log_status = status or ""
                    outcome.logged = status is not None and expect in status
                    step.data["log_status"] = status
                    step.data["logged"] = outcome.logged
        # (2) 신청자 신청 내역 — 신청자 본인 화면에도 기대 상태로 보이는가.
        if self.applicant_session is not None:
            from ..web.pages.export_request_list_page import ExportRequestListPage
            with self._step("로그 확인(신청자 신청 내역)") as step:
                req = ExportRequestListPage(self.applicant_session.page, self.applicant_session.settings)
                req.open()
                if not req.is_authenticated():
                    step.data["log_error"] = "신청 내역 접근 불가(신청자 세션?)"
                else:
                    status = req.status_of(cid)
                    outcome.applicant_log_status = status or ""
                    outcome.applicant_logged = status is not None and expect in status
                    step.data["applicant_log_status"] = status
                    step.data["applicant_logged"] = outcome.applicant_logged

    def _check_notification(self, correlation_id: str) -> Any:
        """트레이 → 알림 관리 창을 열고 승인 알림을 찾는다.

        창이 이미 열려 있으면 그걸 쓰고, 없으면 트레이로 연다.
        """
        driver = self.cloudoc.driver
        settings = self.cloudoc.settings
        page = NotificationCenterPage.find_open(driver, settings)
        if page is None:
            TrayPage(driver, settings).open_notification_center()
            # 고정 1초 대신 창이 뜰 때까지(10/14)
            page = NotificationCenterPage.require_open(driver, settings, wait=driver.timeouts.default)
        self._notification_window_state = dict(page.window_state)   # 10/12: 최소화+비활성 창 기록
        # 새로고침 먼저 → 폴링(캡). 빈 목록에서 무한정 대기하지 않는다. 신청 이후 알림만 본다.
        return page.await_approval(correlation_id, since=getattr(self, "_requested_at", None))

    def _request_store(self) -> str:
        """반출 신청에 쓴 문서함(볼륨 이름/경로)."""
        return str(self.cloudoc.settings.get("windows.app.explorer_path") or "")

    def _step(self, name: str):
        if self.recorder is not None:
            return self.recorder.step(name)
        return _NullStep(name)


class _SessionExpired(RuntimeError):
    """승인권자 웹 세션 만료. 제품 결함이 아니라 세션 준비 문제."""


class _NullStep:
    def __init__(self, name: str):
        self.name = name
        self.data: dict[str, Any] = {}

    def __enter__(self) -> "_NullStep":
        log.info("[step] %s", self.name)
        return self

    def __exit__(self, *exc: Any) -> bool:
        return False


# correlation id 를 신청 사양에서 미리 알 수 없을 때(파일 생성 후 결정)를 위해
# 흐름은 request_outcome.correlation_id 를 신뢰한다. 외부에서 미리 계산할 때 참고.
def correlation_id_of(spec: ExportRequestInput) -> str | None:
    return extract_correlation_id(spec.target_file)
