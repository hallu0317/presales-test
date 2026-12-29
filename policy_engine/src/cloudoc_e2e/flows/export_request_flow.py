"""반출 신청 플로우.

여러 화면에 걸친 하나의 업무 시나리오를 묶는다. 테스트가 직접 호출해도 되고,
나중에 관리자 웹(Playwright)에서 정책을 바꾼 뒤 이 플로우를 재실행하는 식으로
조합할 수도 있다.

Page Object = 화면 하나, Flow = 화면을 가로지르는 시나리오.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from ..core.errors import ElementStateError, PreconditionNotMet
from ..core.ids import apply_correlation_id, extract_correlation_id
from ..core.logging_setup import get_logger
from ..reporting.recorder import TestRecorder
from ..windows.app import CloudocApp
from ..windows.settle import toggle_to
from ..windows.pages.export_request_dialog import (
    Approver,
    ExportRequestDialog,
    SubmitStatus,
)

log = get_logger("flow.export")

#: 논리 액션 키. 실제 Name/AutomationId 는 config/locators/*.yaml 의
#: context_menu.actions.export_request 에만 있다.
ACTION_EXPORT_REQUEST = "export_request"
#: 로그/리포트에 쓰는 사람이 읽는 이름(매칭에는 쓰이지 않는다)
MENU_EXPORT_REQUEST = "반출 신청"


@dataclass
class ExportRequestInput:
    target_file: str
    #: 비우면 목록의 첫 번째 승인권자를 고른다(인원 구성에 의존하지 않기 위한 기본값).
    approver: str = ""
    #: approver 가 이 환경의 목록에 없을 때 차례로 볼 다른 사람(11/12 — 승인권자 목록은 자가승인 정책 등으로 바뀐다.
    #: 설정에 박은 한 사람이 없다고 skip 하지 않는다). 다 없으면 예전처럼 PreconditionNotMet.
    approver_fallbacks: tuple[str, ...] = ()
    reason: str = ""
    #: 제목(S). 필수 입력일 수 있어 값이 주어지면 채운다.
    #: `{id}` 가 들어 있으면 실행 시각 기반 고유값으로 치환되어 **상관 ID** 가 된다.
    #: 결재 단계가 이 문자열로 웹에서 신청 건을 찾는다(core.ids 참고).
    request_title: str = ""
    #: 열람 암호(W). 정책에 따라 없으면 신청이 거절된다. 값이 있을 때만 채운다.
    view_password: str = ""
    #: 컨텍스트 메뉴 액션 키(로케이터 YAML 에 정의)
    menu_action: str = ACTION_EXPORT_REQUEST
    #: 리포트 표기용 이름
    menu_label: str = MENU_EXPORT_REQUEST
    #: True 면 '신청' 버튼까지 누른다. 기본은 False(드라이런).
    submit: bool = False
    #: 신청 전에 켜 둘 '반출 가능한 디스크' 체크(로케이터 export_dialog.options 키 — disk_export 등). 비면 손대지 않는다.
    #: 11/02 보안디스크 휴지통 TC: 반출 디스크(E)를 켜야 승인 뒤 알림 [내려받기]로 E: '반출 보안디스크'에 저장(사용자 확인)
    disks: tuple[str, ...] = ()


@dataclass
class ExportRequestOutcome:
    target_file: str
    #: 이 신청 건을 웹 결재 화면에서 다시 찾기 위한 키(= 실제로 입력된 제목).
    #: 제목을 넣지 않았으면 빈 문자열이고, 그 경우 결재 자동화는 불가능하다.
    correlation_id: str = ""
    #: 실제로 입력된 제목 원문
    request_title: str = ""
    menu_items: list[dict[str, Any]] = field(default_factory=list)
    dialog_title: str = ""
    export_columns: list[str] = field(default_factory=list)
    export_items: list[str] = field(default_factory=list)
    #: 보안등급 / 개인정보 등 컬럼까지 포함한 행 정보
    export_rows: list[dict[str, Any]] = field(default_factory=list)
    approvers: list[dict[str, Any]] = field(default_factory=list)
    selected_approver: dict[str, Any] | None = None
    title_set: bool = False
    reason_set: bool = False
    view_password_set: bool = False
    submitted: bool = False
    submit_result: dict[str, Any] = field(default_factory=dict)
    #: 반출 신청 창이 안 뜨고 정책 팝업으로 막힌 경우(예: approve_type=block
    #: "[일반] 문서는 반출이 금지 됩니다"). 이때 창은 안 열리고 blocked=True 로 끝난다.
    blocked: bool = False
    blocked_message: str = ""
    #: 반출 가능한 디스크 체크 {키: (전, 후)} — spec.disks 를 줬을 때만
    disks: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "target_file": self.target_file,
            "correlation_id": self.correlation_id,
            "request_title": self.request_title,
            "menu_items": self.menu_items,
            "dialog_title": self.dialog_title,
            "export_columns": self.export_columns,
            "export_items": self.export_items,
            "export_rows": self.export_rows,
            "approvers": self.approvers,
            "selected_approver": self.selected_approver,
            "title_set": self.title_set,
            "reason_set": self.reason_set,
            "view_password_set": self.view_password_set,
            "submitted": self.submitted,
            "submit_result": self.submit_result,
            "blocked": self.blocked,
            "blocked_message": self.blocked_message,
            "disks": self.disks,
        }


DISK_KEYS = ("disk_export", "disk_removable", "disk_fixed", "disk_network", "disk_cdrom")


def _check_disks(dialog: Any, want: tuple[str, ...]) -> dict[str, Any]:
    """반출 가능한 디스크 체크박스 — want 키는 켜고, 모든 칸의 (전, 후) 토글 상태를 돌려준다(1=켜짐, None=없음)."""
    out: dict[str, Any] = {}
    for key in DISK_KEYS + tuple(k for k in want if k not in DISK_KEYS):
        el = dialog.button(key)
        before = el.toggle_state() if el is not None else None
        if el is not None and key in want and before != 1 and el.is_enabled():
            toggle_to(el.raw, True)
        out[key] = (before, el.toggle_state() if el is not None else None)
    return out


class ExportRequestFlow:
    """테스트 파일 선택 → 우클릭 → 반출 신청 → 승인권자 선택 → 신청."""

    def __init__(self, cloudoc: CloudocApp, recorder: TestRecorder | None = None):
        self.cloudoc = cloudoc
        self.recorder = recorder
        self.dialog: ExportRequestDialog | None = None

    def run(self, spec: ExportRequestInput) -> ExportRequestOutcome:
        outcome = ExportRequestOutcome(target_file=spec.target_file)
        explorer = self.cloudoc.explorer

        with self._step("테스트 파일 선택") as step:
            explorer.select_file(spec.target_file)
            step.data["file"] = spec.target_file

        with self._step("컨텍스트 메뉴 열기") as step:
            menu = explorer.open_context_menu()
            outcome.menu_items = [item.to_dict() for item in menu.items()]
            step.data["menu_items"] = outcome.menu_items

        with self._step(f"'{spec.menu_label}' 메뉴 실행") as step:
            executed = menu.click_action(spec.menu_action)
            step.data["menu_action"] = spec.menu_action
            step.data["menu_item"] = executed.to_dict()

        with self._step("반출 신청 창 확인") as step:
            dialog = self.cloudoc.export_request_dialog()
            try:
                outcome.dialog_title = dialog.assert_opened()
            except ElementStateError as exc:
                # 정책상 신청이 안 되는 경우(예: approve_type=block →
                # "[일반] 문서는 반출이 금지 됩니다"). 본 창이 안 뜨고 팝업만 있다.
                # 문구를 남기고 팝업을 닫은 뒤 submitted=False(blocked)로 끝낸다.
                # 안 닫으면 다음 테스트까지 팝업이 연쇄로 막는다.
                msg = None
                try:
                    msg = dialog.read_alert()
                    for _ in range(5):
                        if not dialog.dismiss_alert():
                            break
                except Exception as exc:
                    log.warning("반출 신청 알림창 읽기/닫기 실패: %s", exc)
                outcome.blocked = True
                outcome.blocked_message = msg or ""
                step.data["blocked"] = True
                step.data["blocked_message"] = msg
                log.warning("반출 신청 창이 안 열리고 정책 팝업으로 막힘: %s (%s)", msg, exc)
                return outcome
            # 반출 목록(DataGrid)은 창이 올바로 떴는지 확인하는 보조 근거로만 읽는다.
            outcome.export_columns = dialog.get_export_columns()
            rows = dialog.get_export_rows()
            outcome.export_rows = [r.to_dict() for r in rows]
            outcome.export_items = [r.name for r in rows]
            step.data["dialog_title"] = outcome.dialog_title
            step.data["export_columns"] = outcome.export_columns
            step.data["export_rows"] = outcome.export_rows
            self.dialog = dialog

        with self._step("승인권자 리스트 읽기") as step:
            approvers: list[Approver] = dialog.get_approvers()
            outcome.approvers = [a.to_dict() for a in approvers]
            # count 는 기록만 한다. 환경마다 달라지므로 판정 근거로 쓰지 않는다.
            step.data["approvers"] = outcome.approvers
            step.data["count"] = len(approvers)
            if not approvers:
                raise PreconditionNotMet(
                    "이 환경의 승인권자 목록이 비어 있어 선택 단계를 진행할 수 없습니다."
                )

        want = spec.approver
        if want and spec.approver_fallbacks:
            from ..approver_check import in_list
            displays = [a.display for a in approvers]
            if not in_list(want, displays):
                alt = next((c for c in spec.approver_fallbacks if c and in_list(c, displays)), "")
                if alt:
                    log.warning("설정한 승인권자 %r 이(가) 목록 %s 에 없어 %r 로 고릅니다.", want, displays, alt)
                    want = alt
        label = f"승인권자 '{want}' 선택" if want else "승인권자 선택(목록 첫 번째)"
        with self._step(label) as step:
            selected = dialog.select_approver(want or None)
            outcome.selected_approver = selected.to_dict()
            step.data["requested"] = spec.approver or "<미지정>"
            if want != spec.approver:
                step.data["fallback"] = want
            step.data["selected"] = outcome.selected_approver

        if spec.request_title:
            # 제목은 그냥 입력값이 아니라 **이 신청 건의 식별자**다.
            # 웹 결재 단계가 이 문자열로 목록에서 자기 건을 찾는다.
            #
            # ★ 대상 문서를 우리가 만들었으면 파일명에 이미 상관 ID 가 박혀 있다
            #   (e2e-<id>.txt). 그 ID 를 제목에도 그대로 써서 **한 신청 = 하나의 ID**
            #   로 통일한다. 안 그러면 파일명(02)과 제목(03)이 어긋나서,
            #   제목으로 승인한 건과 파일명으로 찾을 반출물이 대조되지 않는다(실측 2026-09-15).
            #   반출물 폴더에는 원본 "파일" 이 들어가므로 파일명 ID 가 검증의 근거다.
            file_id = extract_correlation_id(spec.target_file)
            title, correlation_id = apply_correlation_id(spec.request_title, file_id)
            if file_id:
                log.info("대상 파일의 상관 ID 를 제목에 재사용: %s", file_id)
            with self._step("제목 입력 (상관 ID)") as step:
                outcome.title_set = dialog.set_request_title(title)
                outcome.request_title = title
                outcome.correlation_id = correlation_id if outcome.title_set else ""
                step.data["title"] = title
                step.data["correlation_id"] = outcome.correlation_id
                step.data["title_set"] = outcome.title_set
                if not outcome.title_set:
                    # 입력란이 없으면 결재 단계에서 이 건을 특정할 수 없다.
                    # 실패시키지는 않되(제목이 필수가 아닌 정책도 있다) 분명히 남긴다.
                    log.warning("제목 입력란이 없어 상관 ID 를 남기지 못했습니다. 결재 자동화 불가.")
            if outcome.title_set:
                log.info("상관 ID: %s", outcome.correlation_id)

        if spec.view_password:
            with self._step("열람 암호 입력") as step:
                outcome.view_password_set = dialog.set_view_password(spec.view_password)
                step.data["view_password_set"] = outcome.view_password_set

        if spec.reason:
            with self._step("반출 사유 입력") as step:
                outcome.reason_set = dialog.set_reason(spec.reason)
                step.data["reason_set"] = outcome.reason_set
                step.data["reason"] = spec.reason

        if spec.disks:
            with self._step("반출 디스크 선택") as step:
                outcome.disks = _check_disks(dialog, spec.disks)
                step.data["disks"] = outcome.disks
                missing = [k for k in spec.disks if (outcome.disks.get(k) or (None, None))[1] != 1]
                if missing:
                    raise ElementStateError(f"반출 가능한 디스크 체크를 켜지 못했습니다: {missing} · 상태 {outcome.disks}")

        if not spec.submit:
            if self.recorder:
                self.recorder.skip_step("반출 신청 제출", reason="submit=False (드라이런)")
            log.info("submit=False 이므로 제출하지 않고 종료합니다.")
            return outcome

        with self._step("반출 신청 제출") as step:
            outcome.submit_result = dialog.submit()
            # '버튼을 눌렀다' 가 아니라 '접수됐다' 일 때만 True.
            # 정책 위반이면 경고 팝업이 뜨고 신청은 되지 않는다.
            outcome.submitted = outcome.submit_result.get("status") == SubmitStatus.SUBMITTED
            step.data.update(outcome.submit_result)

        return outcome

    # --- 내부 --------------------------------------------------------------
    def _step(self, name: str):
        if self.recorder is not None:
            return self.recorder.step(name)
        return _NullStep(name)


class _NullStep:
    """recorder 없이 플로우만 쓸 때의 무동작 컨텍스트."""

    def __init__(self, name: str):
        self.name = name
        self.data: dict[str, Any] = {}

    def __enter__(self) -> "_NullStep":
        log.info("[step] %s", self.name)
        return self

    def __exit__(self, *exc_info: Any) -> bool:
        return False
