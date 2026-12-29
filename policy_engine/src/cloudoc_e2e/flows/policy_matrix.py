"""정책 기반 매트릭스 조각 — approve_type × 암호 유무 → 신청 결과.

목적(CLAUDE.md 현 단계)
----------------------
"하나를 완벽히 자동화" 가 아니라 **"무엇을 자동화할 수 있고 무엇을 못 하는지 가르는 것"**.
정책 값을 통제(PolicyGuard)한 상태에서 반출 신청을 돌려, 정책이 신청 결과를
실제로 바꾸는지 **측정**한다. 기대결과는 가설이고, 근거는 첫 실측이다.

한 셀 = (approve_type, 암호유무) 하나. run_cell 이 셀 하나를 이렇게 처리한다.

    1. 대상 정책(Autotest)의 approve_type 을 PolicyGuard 로 맞춘다(끝나면 원복).
    2. approve_type 변경이 에이전트에 전파되도록 잠깐 기다린다(settle_seconds).
    3. 새 문서로 반출 신청을 채우고(암호는 유무에 따라) 제출한다.
    4. 제출 결과(submitted/blocked/open)와 팝업 문구를 **기록**한다.

자기 검증
--------
approve_type=block 으로 바꿨을 때 신청이 실제로 막히면(blocked), 그것만으로
① 신청자가 이 정책의 지배를 받는다(배포 성립) ② block 정책이 동작한다 가
동시에 증명된다. 안 막히면 배포 누락이거나 제품 결함이다 — 시끄럽게 남긴다.

암호 유무는 왜 대조하나
--------------------
"비밀번호 필수" 는 반출 정책 화면(export_policy_settings)에 없다 — 우리가 제어
못 하는 다른 화면이다(실측 2026-09-16). 그래서 그 상태를 **설정하지 않고**,
같은 approve_type 에서 암호 有/無 결과를 대조해 그 상태를 *역으로 측정*한다.
    有=접수, 無=거절  -> 비밀번호 필수 ON
    有=접수, 無=접수  -> 비밀번호 필수 OFF

안전
----
- 정책 변경(apply)·원복은 allow_write=True 일 때만(전용 VM 명시 opt-in). 기본 드라이런.
- 제출은 submit=True 일 때만. 기본 드라이런(신청 직전까지만).
- 대상 정책은 policy_name 하나로 고정. 기본/실사용 정책은 거부(오타 사고 방지).
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any

from ..core.errors import ElementNotFoundError, ElementStateError, PreconditionNotMet
from ..core.logging_setup import get_logger
from ..reporting.recorder import TestRecorder
from ..windows.app import CloudocApp
from .export_request_flow import ExportRequestFlow, ExportRequestInput
from .policy_guard import PolicyGuard

log = get_logger("flow.policy_matrix")

#: 실수로 넣어도 거부하는 정책(기본·실사용). 전용 정책만 허용한다.
#: verify_policy_write.py 와 같은 방어. 공유 가변 상태를 오타로 건드리는 사고를 막는다.
FORBIDDEN_POLICIES = ("00000.기본정책", "기본정책")

#: 암호 축 라벨(리포트·파라미터 id 용)
PW_PRESENT = "pw"
PW_ABSENT = "nopw"


@dataclass
class MatrixCellSpec:
    """매트릭스 한 셀의 입력."""

    approve_type: str            # previous / after / all / block
    with_password: bool          # 열람 암호를 넣는가
    policy_name: str             # 대상 정책 이름(전용 정책만)
    target_file: str             # 이 셀에서 쓸 문서(셀마다 새 문서 권장)
    approver: str = ""           # 승인권자 이름(비우면 목록 첫 번째)
    request_title: str = ""      # 제목 = 상관 ID 템플릿(E2E-{id})
    reason: str = ""
    view_password: str = ""      # with_password=True 일 때 넣을 실제 값
    submit: bool = False         # 실제 제출 여부(--submit)
    allow_write: bool = False    # 정책 실제 변경 여부(전용 VM)
    settle_seconds: float = 5.0  # 정책 적용 후 전파 대기


@dataclass
class MatrixCellOutcome:
    """매트릭스 한 셀의 결과(판정이 아니라 사실 기록)."""

    approve_type: str
    with_password: bool
    policy_name: str
    #: PolicyGuard 가 실제로 바꾼 것(원복 대상). 비어 있으면 이미 목표값이었거나 드라이런.
    applied_changes: list[dict[str, Any]] = field(default_factory=list)
    #: 정책이 실제로 목표 approve_type 로 맞춰졌는지(읽어서 확인)
    policy_confirmed: bool = False
    policy_read: dict[str, Any] = field(default_factory=dict)
    #: 신청 결과: submitted / blocked / open / None(드라이런으로 제출 안 함)
    status: str | None = None
    message: str | None = None
    correlation_id: str = ""
    submitted: bool = False
    request: dict[str, Any] = field(default_factory=dict)
    note: str = ""
    #: 정책 원복 결과(PolicyGuard 재확인). {needed, ok, mismatch/error}
    restore: dict[str, Any] = field(default_factory=dict)
    #: ★ 12/14 진단: '금지'인데 접수됐을 때 — 정책 새로고침 뒤 같은 문서로 신청 창만 다시 열어 봄(제출 안 함)
    block_probe: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "approve_type": self.approve_type,
            "with_password": self.with_password,
            "policy_name": self.policy_name,
            "applied_changes": self.applied_changes,
            "policy_confirmed": self.policy_confirmed,
            "policy_read": self.policy_read,
            "status": self.status,
            "message": self.message,
            "correlation_id": self.correlation_id,
            "submitted": self.submitted,
            "note": self.note,
            "restore": self.restore,
            "block_probe": self.block_probe,
            "request": self.request,
        }


class PolicyMatrixFlow:
    """정책을 통제한 상태에서 반출 신청 한 건을 돌려 결과를 측정하는 조각.

        flow = PolicyMatrixFlow(cloudoc, admin.policy, recorder)
        outcome = flow.run_cell(spec)

    admin.policy 는 web 세션의 관리자 역할 ExportPolicyPage.
    cloudoc 는 Windows 에이전트 앱. 둘은 독립(web vs windows)이라 정책은 웹에서
    바꾸고 신청은 에이전트에서 한다.
    """

    def __init__(
        self,
        cloudoc: CloudocApp,
        policy_page: Any,
        recorder: TestRecorder | None = None,
    ):
        self.cloudoc = cloudoc
        self.policy_page = policy_page
        self.recorder = recorder

    def run_cell(self, spec: MatrixCellSpec) -> MatrixCellOutcome:
        self._guard_policy_name(spec.policy_name)
        outcome = MatrixCellOutcome(
            approve_type=spec.approve_type,
            with_password=spec.with_password,
            policy_name=spec.policy_name,
        )

        # ★ 12/14 진단: '금지' 칸은 저장 전 'PC 정책 갱신 시각'(li_00084)을 적어 둔다 — 안 막혔을 때 그 사이 에이전트가
        #   정책을 받아 갔는지 가르려고(기록만, 판정·대기에는 안 씀)
        if spec.allow_write and spec.approve_type == "block":
            outcome.block_probe["fetch_before_save"] = self._pc_fetched_at()
        guard = PolicyGuard(self.policy_page, policy_name=spec.policy_name).require(
            allow_write=spec.allow_write, approve_type=spec.approve_type
        )
        with guard:
            outcome.applied_changes = guard.changes
            saved_at = time.monotonic()   # 정책을 목표로 저장한 직후(진단에서 몇 초 지났나)

            # 정책이 실제로 목표값으로 맞춰졌는지 읽어 확인한다(측정→확인).
            # 드라이런(allow_write=False)이면 안 바뀌었을 수 있으니 사실만 기록한다.
            try:
                current = self.policy_page.read(name=spec.policy_name)
                outcome.policy_read = dict(current)
                outcome.policy_confirmed = current.get("approve_type") == spec.approve_type
            except Exception as exc:  # 읽기 실패는 판정하지 않고 기록만
                outcome.note = f"정책 재확인 실패: {exc}"

            if spec.allow_write and not outcome.policy_confirmed:
                # 바꾸겠다고 했는데 안 맞으면, 이후 신청 결과는 이 정책 근거가 아니다.
                # 조용히 틀리지 않게 분명히 남긴다(제품/전파 문제를 사람이 판단).
                outcome.note = (
                    f"정책이 목표({spec.approve_type})로 확인되지 않음 "
                    f"(현재 approve_type={outcome.policy_read.get('approve_type')!r}). "
                    "이후 신청 결과는 이 정책의 근거로 볼 수 없음."
                )
                log.warning(outcome.note)

            # 정책 변경을 에이전트에 전파: 트레이 '정책 새로고침'으로 확정 + (폴백) 짧은 대기.
            # (예전엔 blind sleep 만 — 환경 따라 부족/과다. sync_policy 가 새로고침+폴백을 함)
            # ★ 값이 안 바뀌었어도 한다(10/8): 앞 케이스가 원복만 하고 새로고침을 안 했으면 에이전트는 그 전 값을 들고 있다.
            if spec.allow_write:
                refreshed = self.cloudoc.sync_policy(settle_seconds=spec.settle_seconds)
                outcome.note = (outcome.note + f" [정책새로고침={'OK' if refreshed else '폴백대기'}]").strip()

            # 반복 문제 대응(실측 2026-09-16): 한 세션에서 두 번째 신청부터
            # "요청하신 파일 또는 폴더가 존재하지 않습니다" 로 거절됐다(첫 신청은 성공,
            # 단독 실행도 성공 → 앞선 신청이 남긴 상태 문제). 앞 신청이 지운 문서를
            # 셸 선택이 아직 가리키는 것으로 보고, 신청 직전 탐색기를 새로 고쳐
            # 셸 선택을 파일 실체와 맞춘다. 이후 select_file 가 재선택한다.
            self._preflight(spec)

            # 반출 신청을 채우고(암호 유무에 따라) 제출한다.
            req_spec = ExportRequestInput(
                target_file=spec.target_file,
                approver=spec.approver,
                request_title=spec.request_title,
                reason=spec.reason,
                view_password=spec.view_password if spec.with_password else "",
                submit=spec.submit,
            )
            try:
                req = ExportRequestFlow(self.cloudoc, self.recorder).run(req_spec)
                outcome.request = req.to_dict()
                outcome.correlation_id = req.correlation_id
                outcome.submitted = req.submitted
                if req.blocked:
                    # 창이 안 뜨고 정책 팝업으로 막힘(예: block "[일반] 문서는 반출이 금지
                    # 됩니다"). ExportRequestFlow 가 문구를 읽고 팝업을 닫아 준다.
                    outcome.status = "blocked"
                    outcome.message = req.blocked_message
                    outcome.note = f"반출 신청 창이 안 열리고 팝업으로 막힘: {req.blocked_message}"
                    self._capture(spec, "dialog_not_opened.png", "반출 신청 창 미개방(정책 팝업)")
                    log.warning(outcome.note)
                else:
                    outcome.status = req.submit_result.get("status") if spec.submit else None
                    outcome.message = req.submit_result.get("message")
            except (ElementStateError, ElementNotFoundError) as exc:
                # block 은 위에서 blocked 로 처리된다. 여기 오는 건 예상 못한 창 미개방.
                # 크래시·연쇄를 막고 화면을 남긴다.
                self._capture(spec, "dialog_not_opened.png", "반출 신청 창 미개방")
                dialog = self.cloudoc.export_request_dialog_if_open()
                if dialog is not None:
                    try:
                        for _ in range(5):
                            if not dialog.dismiss_alert():
                                break
                        dialog.cancel()
                    except Exception as exc:
                        log.warning("앞 셀 알림창 닫기 실패: %s", exc)
                outcome.status = "dialog_not_opened"
                outcome.note = f"반출 신청 창 미개방: {type(exc).__name__}: {exc}"
                log.warning(outcome.note)

            # ★ 12/14 진단: '금지'로 바꿨는데 접수된 경우(오늘 3번 중 2번 — 둘 다 파일 첫 케이스, 사본을 막 건 직후).
            #   정책이 늦게 닿은 것인지 가르려고, 정책을 '금지'로 둔 채 새로고침을 한 번 더 하고 **같은 문서로 신청 창만 다시 연다**
            #   (제출 안 함 — 열리면 취소). 그때 막히면 '늦게 닿음', 또 열리면 제품 쪽을 의심할 근거. 판정은 바꾸지 않고 기록만.
            if spec.allow_write and spec.approve_type == "block" and outcome.status == "submitted":
                outcome.block_probe.update(self._probe_block_again(spec, saved_at,
                                                                   outcome.block_probe.get("fetch_before_save")))

        # 원복 결과(PolicyGuard __exit__ 후)를 결과에 남긴다 — '원복 됐나?'를 눈으로 확인.
        outcome.restore = guard.restore
        if outcome.restore and outcome.restore.get("ok") is False:
            log.error("셀 원복 실패(%s): %s", spec.approve_type, outcome.restore)

        if self.recorder is not None:
            # run.json 에 매트릭스 셀로 남긴다(대시보드에서 한눈에 대조하도록).
            self.recorder.record("matrix_cell", outcome.to_dict())
        return outcome

    # --- 내부 --------------------------------------------------------------
    def _pc_fetched_at(self) -> str | None:
        """관리자 'PC 정책 갱신 이력'의 신청자 갱신 시각(서버 시계, 읽기만). 못 읽으면 None — 진단이라 멈추지 않는다."""
        from ..web.pages.pc_policy_history_page import PcPolicyHistoryPage
        login = str(self.policy_page.settings.get("test_data.deploy.login") or "")
        if not login:
            return None
        try:
            return PcPolicyHistoryPage(self.policy_page.page, self.policy_page.settings).fetched_at(login)
        except Exception as exc:   # noqa: BLE001
            log.warning("PC 정책 갱신 시각 못 읽음(진단만): %s", exc)
            return None
        finally:
            try:
                self.policy_page.open()   # 다음 정책 읽기·원복이 정책 화면에서 이어지게
            except Exception:   # noqa: BLE001
                pass

    def _probe_block_again(self, spec: MatrixCellSpec, saved_at: float, before: str | None = None) -> dict[str, Any]:
        """'금지'인데 접수된 뒤 — 그 사이 에이전트가 정책을 받아 갔나(갱신 시각) → 새로고침 한 번 더 → 같은 문서로
        신청 창만 열어 막히나 본다(제출 안 함)."""
        probe: dict[str, Any] = {"after_save_s": None}
        probe["fetch_at_failure"] = at_fail = self._pc_fetched_at()
        probe["fetched_since_save"] = (at_fail != before) if (at_fail and before) else None
        try:
            probe["refreshed"] = bool(self.cloudoc.sync_policy(settle_seconds=spec.settle_seconds))
            probe["fetch_after_refresh"] = self._pc_fetched_at()
            self._preflight(spec)
            probe["after_save_s"] = round(time.monotonic() - saved_at, 1)
            req = ExportRequestFlow(self.cloudoc, None).run(ExportRequestInput(
                target_file=spec.target_file, approver=spec.approver, request_title=spec.request_title,
                reason=spec.reason, view_password=spec.view_password if spec.with_password else "", submit=False))
            probe["blocked"] = bool(req.blocked)
            probe["message"] = req.blocked_message
            fetched = probe["fetched_since_save"]
            if fetched is False:
                probe["verdict"] = ("저장 뒤 에이전트가 정책을 안 받아 감(갱신 시각 그대로) — 새로고침 문제 · 다시 열면 "
                                    + ("막힘" if req.blocked else "또 열림"))
            elif req.blocked:
                probe["verdict"] = ("받아 갔는데 처음엔 안 막힘 → 다시 열면 막힘 — 적용이 늦음" if fetched
                                    else "두 번째엔 막힘 — 늦게 닿은 것으로 보임(받아 간 시각은 못 읽음)")
            else:
                probe["verdict"] = ("받아 갔는데 다시 열어도 안 막힘 — 정책이 안 먹음(제품 쪽 의심)" if fetched
                                    else "두 번째도 창이 열림 — 정책이 안 먹음(받아 간 시각은 못 읽음)")
        except Exception as exc:   # noqa: BLE001 — 진단은 본 판정을 막지 않는다
            probe["error"] = f"{type(exc).__name__}: {exc}"[:300]
        finally:
            dialog = self.cloudoc.export_request_dialog_if_open()
            if dialog is not None:   # 열린 신청 창은 제출하지 않고 닫는다
                try:
                    dialog.cancel()
                    probe["dialog_closed"] = self.cloudoc.export_request_dialog_if_open() is None
                except Exception as exc:   # noqa: BLE001
                    probe["close_error"] = f"{type(exc).__name__}: {exc}"[:200]
        log.warning("금지인데 접수됨 — 다시 열어 본 결과: %s", probe)
        if self.recorder is not None:
            self.recorder.record("block_probe", probe)
        return probe

    def _capture(self, spec: MatrixCellSpec, filename: str, note: str) -> None:
        """현재 화면을 증적으로 남긴다(실패해도 무시)."""
        if self.recorder is None:
            return
        try:
            path = self.recorder.artifact_path(filename)
            if self.cloudoc.window.capture(str(path)):
                self.recorder.attach(path, kind="screenshot", note=note)
        except Exception as exc:
            log.debug("화면 캡처 실패(%s): %s", filename, exc)

    def _preflight(self, spec: MatrixCellSpec) -> None:
        """신청 직전 상태를 진단으로 남기고, 탐색기를 새로 고쳐 셸 선택을 정리한다.

        새로고침이 이 문제의 원인인지 첫 실측으로 가른다. 원인이 아니면 preflight
        스크린샷/덤프가 실제로 뭐가 남아 있었는지 보여 준다(측정→확인→수정).
        """
        # 진단: 신청 직전 데스크톱 창 목록(앞 셀이 뭘 남겼는지)
        if self.recorder is not None:
            try:
                dump = self.cloudoc.driver.dump_desktop_windows()
                self.recorder.attach_text("preflight_windows.txt", dump, kind="preflight")
            except Exception as exc:  # 진단 실패는 무시
                log.debug("preflight 창 덤프 실패: %s", exc)
            self._capture(spec, "preflight.png", "신청 직전 화면")

        # 앞 셀이 남긴 반출 신청 창/팝업을 먼저 치운다(teardown 이 놓쳤을 때의 방어선).
        # 정책 위반 팝업이 모달로 남아 있으면 이 셀의 신청까지 연쇄로 막힌다.
        try:
            leftover = self.cloudoc.export_request_dialog_if_open()
            if leftover is not None:
                for _ in range(5):
                    if not leftover.dismiss_alert():
                        break
                leftover.cancel()
                log.info("앞 셀이 남긴 반출 신청 창/팝업을 정리했습니다.")
        except Exception as exc:
            log.warning("앞 셀 잔여 창 정리 실패: %s", exc)

        # 탐색기 새로고침 + 목록 재조회 대기(셸 선택을 파일 실체와 맞춘다)
        try:
            explorer = self.cloudoc.explorer
            explorer.refresh()   # 목록이 다시 그려질 때까지 기다린다(고정 settle 뺌, 10/14)
        except Exception as exc:  # 새로고침 실패는 치명적이지 않다
            log.warning("preflight 탐색기 새로고침 실패: %s", exc)

    @staticmethod
    def _guard_policy_name(name: str) -> None:
        if not name:
            raise PreconditionNotMet(
                "매트릭스 대상 정책 이름이 비어 있습니다. test_data.policy_name 을 채우세요."
            )
        if any(f in name for f in FORBIDDEN_POLICIES):
            raise PreconditionNotMet(
                f"'{name}' 는 기본/실사용 정책입니다. 매트릭스는 전용 정책만 허용합니다."
            )
