"""외부DRM 반출 신청 플로우 (v2 마법사).

v1(문서반출, `ExportRequestFlow`) 은 단일 화면이지만, 외부DRM 반출은 **v2 WPF 마법사**다
(docs/dialog_versions.md, 2026-09-17 실측). 스텝 구성이 정책에 따라 달라진다:

    대상/기한 → 인증방식(정책 auth_type) → 이메일/OTP/편집허용 → 결재확인(선/후결재) → 신청

그래서 이 플로우는 **스텝 번호를 하드코딩하지 않는다.** 각 패널에서 *있는 필드만* 채우고
(이메일·편집허용·결재방법·사유), 신청(SendBtn) 버튼이 보일 때까지 '다음(N)' 을 눌러 전진한다.
정책이 오프라인 인증이거나 선/후결재가 다르면 패널 구성이 바뀌지만, "가능한 것만 채운다" 라
같은 코드로 흡수된다(capability-driven).

안전(CLAUDE.md): SendBtn(신청) 만 되돌릴 수 없다. spec.submit=True 일 때만 누른다. 기본 드라이런.

Page Object(`ExportRequestDialogV2`) = 화면 하나의 primitive, 이 Flow = 화면을 가로지르는 시나리오.
"""
from __future__ import annotations

import time
from pathlib import Path
from dataclasses import dataclass, field
from typing import Any

from ..core.errors import PreconditionNotMet
from ..core.logging_setup import get_logger
from ..reporting.recorder import TestRecorder
from ..windows.app import CloudocApp
from ..windows.pages.export_request_dialog_v2 import ExportRequestDialogV2
from ..windows.pages.export_request_dialog_v2 import AID as _V2_AID

#: 신청 창(v2)임을 가리는 버튼 — 팝업 후보에서 신청 창을 빼는 데 쓴다(10/15)
AID_NEXT = _V2_AID["next"]
AID_ADD_FILE = _V2_AID["add_file"]

log = get_logger("flow.external_drm")

#: 컨텍스트 메뉴 액션 키(로케이터 YAML: context_menu.actions.export_request_external_drm)
ACTION_EXTERNAL_DRM = "export_request_external_drm"
MENU_EXTERNAL_DRM = "외부DRM 반출 신청"

#: 마법사가 아무리 깊어도 이 횟수 안에 SendBtn 이 나와야 한다(무한 루프 방지).
_MAX_PANELS = 6


@dataclass
class ExternalDrmInput:
    target_file: str
    #: 받는 사람(협력사) 이메일. **스텝3의 진행 게이트** — 미입력이면 다음이 안 먹는다(실측).
    #: 전용 테스트 환경용 더미만 쓴다(실제 인물 금지).
    recipient_email: str = ""
    #: 협력사 편집 허용 여부(스텝3). None 이면 기본값 유지.
    edit_allow: bool | None = None
    #: 결재방법(최종 스텝). 'previous'(선결재) | 'after'(후결재) | '' (기본 유지).
    approve_method: str = ""
    #: True 면 approve_method 를 실제로 고르지 못했을 때 제출하지 않는다(정책이 그 방법을 안 줌 →
    #: 다른 방법으로 신청이 들어가면 결재 시점 측정이 조용히 틀린다). 기본 False(예전 동작).
    require_approve_method: bool = False
    #: 승인권자(최종 스텝의 ApproverIDCb 콤보). 비우면 목록 첫 번째. 자가승인이면 본인 이름.
    #: (실측 2026-09-18: v2 마법사에도 승인권자 선택 콤보가 있다. 이전 '자동'은 오류였다.)
    approver: str = ""
    #: 신청 사유. 비우면 창이 자동으로 채운 문구를 그대로 둔다.
    reason: str = ""
    #: True 면 SendBtn(신청)까지 누른다. 기본 False(드라이런).
    submit: bool = False
    menu_action: str = ACTION_EXTERNAL_DRM
    menu_label: str = MENU_EXTERNAL_DRM


@dataclass
class ExternalDrmOutcome:
    target_file: str
    menu_items: list[dict[str, Any]] = field(default_factory=list)
    dialog_title: str = ""
    #: 창 진입 시 읽은 상태 표시(판정 아님, 기록용)
    security_level: str = ""
    file_count_text: str = ""
    #: 전진하며 지나친 패널들의 서명(사람이 읽는 한 줄) — 스텝 구성이 정책마다 다르므로 기록
    panels_seen: list[str] = field(default_factory=list)
    email_set: bool = False
    edit_allow_set: bool = False
    approve_method_set: bool = False
    #: 결재방법 라디오 상태(고르기 전 = 정책이 허용한 방법). {'선결재': {...}|None, '후결재': …}
    approve_method_state: dict[str, Any] = field(default_factory=dict)
    #: 승인권자 콤보에서 읽은 목록(기록용) / 실제 선택된 값
    approvers: list[str] = field(default_factory=list)
    selected_approver: str = ""
    approver_set: bool = False
    #: 지정한 승인권자(spec.approver)를 콤보에서 못 찾음 = 그 사람이 승인권자가 아님.
    #: self 모드에서 True 면 '자가승인 정책 꺼짐/미적용' 신호(호출자가 fail 판정).
    approver_missing: bool = False
    reason_set: bool = False
    reached_final: bool = False
    submitted: bool = False
    #: 제출 후 창이 보여준 상태 문구('반출 신청 완료!' / '오류 발생' 등). 판정 근거.
    submit_status: str = ""
    #: 정책상 막혀 마법사 자체가 안 뜬 경우(팝업만).
    blocked: bool = False
    blocked_message: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "target_file": self.target_file,
            "menu_items": self.menu_items,
            "dialog_title": self.dialog_title,
            "security_level": self.security_level,
            "file_count_text": self.file_count_text,
            "panels_seen": self.panels_seen,
            "email_set": self.email_set,
            "edit_allow_set": self.edit_allow_set,
            "approve_method_set": self.approve_method_set,
            "approve_method_state": self.approve_method_state,
            "approvers": self.approvers,
            "selected_approver": self.selected_approver,
            "approver_set": self.approver_set,
            "approver_missing": self.approver_missing,
            "reason_set": self.reason_set,
            "reached_final": self.reached_final,
            "submitted": self.submitted,
            "submit_status": self.submit_status,
            "blocked": self.blocked,
            "blocked_message": self.blocked_message,
        }


#: 외부DRM 신청이 막힐 때 뜨는 안내(10/14 200.5 실측): "다음과 같은 이유로 외부DRM 반출 신청을 진행할 수 없습니다. /
#  외부 DRM 정책상 해당 문서를 반출할 수 없는 사용자(또는 부서)입니다. / 관리자에게 문의하여 필요한 권한을 요청하세요."
#  같은 계정·같은 방식의 새 파일로도 9개 중 4개는 정상이었다 → 계정 권한이라 단정하지 않는다. 막힌 그 테스트만 N/T(이유=창 문구).
#  모양이 두 가지: 신청 창이 아예 안 열림 / 신청 창은 열리는데 파일이 '총 0개'(팝업이 위에 뜸).
DENIED_MARKERS = ("반출할 수 없는 사용자", "사용자(또는 부서)")

#: 막힘 팝업으로 보면 안 되는 에이전트의 다른 창(10/15: 열려 있던 '알림 관리'를 팝업으로 보고 닫은 뒤
#: '막힘'으로 기록해, 제출된 적도 없는데 신청 실패로 판정했다). 이 창들은 #32770 이라 모양만으로는 안 갈린다.
OTHER_AGENT_WINDOWS = ("알림 관리", "정책 보기", "프로그램 정보", "로그인", "서버 접속")


#: 받는 사람 칸이 다 비었을 때 쓰는 테스트용 주소(받는 사람 없음 — 메일은 상관없음, 11/24 사용자)
FALLBACK_RECIPIENT = "e2e-test@example.com"


def drm_recipient(settings: Any) -> str:
    """외부DRM 마법사 받는 사람(협력사) 이메일 — 설정 test_data.drm_export.recipient_email → 다른 메일 칸 → 테스트용 주소(건너뛰지 않음).

    ★ 11/24: 외부DRM 반출신청 정책이 v2 로 바뀌며 '등록된 도메인으로 사용 제한'이 생겼고, 신청자 정책(00000.외부 DRM 기본정책)은
      켜짐·등록 도메인 mcloudoc.com(11/24 관찰 — scripts/read_drm_policy.py). 예전 기본값 drmtest@example.com 은 OTP 단계에서
      '필수 입력 항목입니다'로 막혀 외부DRM 테스트가 11/19 저녁부터 모두 최종 단계에 못 갔다 → 더미 기본값을 뺐다."""
    # ★ 11/24 사용자: '메일은 상관없어 어떻게 써도' · 비었다고 건너뛰지 말 것 → 비면 다른 메일 칸(링크메일 받는 사람·문서링크 OTP),
    #   그것도 없으면 테스트용 주소. 그 도메인이 정책에서 막히면 전제 맞추기(_drm_policy)가 계정 전용 사본에서 제한을 끈다.
    for key in ("test_data.drm_export.recipient_email", "test_data.link_share.recipient", "test_data.doclink.otp_email"):
        value = str(settings.get(key) or "").strip()
        if "@" in value:
            return value
    return FALLBACK_RECIPIENT


def denied_message(msg: str) -> bool:
    return any(m in (msg or "") for m in DENIED_MARKERS)


#: 에이전트가 앞 작업이 안 끝나 새 신청을 거절할 때의 문구(11/13 172438 — 19:08 트레이 종료 거절 '진행 중인 작업 - 외부DRM 문서 반출',
#: 19:19~19:28 외부DRM 신청 9번이 모두 이 문구로 막혀 DRM 정책 매트릭스가 fail 로 찍혔다). 정책 막힘이 아니라 **앞 작업이 남은 환경**.
BUSY_MARKERS = ("진행 중인 작업",)
#: 외부DRM·반출 관련 창으로 볼 제목 글자(숨은 창 찍기용)
SNAPSHOT_HINTS = ("반출", "DRM", "진행 중", "작업 종료")


def busy_message(msg: str) -> bool:
    return any(m in (msg or "") for m in BUSY_MARKERS)


#: 구버전 외부DRM 신청 창(12/03 200.5 DESKTOP-MBCGO6M): 제목 '외부DRM 문서 반출' · Win32 대화상자(#32770) · PlusDrive.exe.
#: 리뉴얼(v2)은 제목 '외부DRM 반출 신청' · WPF 창(docs/dialog_versions.md 09/17 실측)이라 클래스로 갈린다.
OLD_WINDOW_TITLE = "외부DRM 문서 반출"
OLD_WINDOW_CLASS = "#32770"
OLD_WINDOW_REASON = ("이 PC 의 외부DRM 신청 창이 구버전('외부DRM 문서 반출')이라 자동화 못 함 — "
                     "테스트는 리뉴얼 창('외부DRM 반출 신청')만 다룸. 리뉴얼 에이전트가 깔린 PC 에서 돌리세요")


class OldDrmWindow(PreconditionNotMet):
    """구버전 외부DRM 창이 떴다 — 이 PC 에선 외부DRM 신청을 못 다룬다(환경). 다음 칸을 시도하지 말 것(창이 쌓인다)."""


def old_windows(snap: list[dict], before: set[int] | None = None) -> list[dict]:
    """찍은 창 목록에서 구버전 외부DRM 창(보이는 것)만. before 가 있으면 그때 없던 창만."""
    return [w for w in snap or []
            if w.get("title") == OLD_WINDOW_TITLE and w.get("class") == OLD_WINDOW_CLASS and w.get("visible")
            and (before is None or w.get("hwnd") not in before)]


def close_windows(wins: list[dict], timeout: float = 10.0) -> list[dict]:
    """제목줄 닫기(WM_CLOSE = X — 신청 안 함)로 닫고 닫혔는지 핸들로 확인한다. 창마다 {hwnd, closed}."""
    import win32con
    import win32gui

    from ..core.waits import wait_until

    out = []
    for w in wins:
        h = w.get("hwnd")
        try:
            win32gui.PostMessage(h, win32con.WM_CLOSE, 0, 0)
        except Exception as exc:   # noqa: BLE001
            log.warning("구버전 외부DRM 창 닫기 실패(%s): %s", h, exc)
        try:
            gone = bool(wait_until(lambda: not win32gui.IsWindow(h), timeout=timeout, poll=0.3,
                                   description="구버전 외부DRM 창 닫힘"))
        except Exception:   # noqa: BLE001 - 시간 초과
            gone = False
        out.append({"hwnd": h, "closed": gone})
    return out


def drm_windows_snapshot() -> list[dict]:
    """외부DRM·반출 관련 최상위 창을 **숨은 창까지** win32 로 찍는다(UIA 안 씀 — 묶이지 않게). 진단용 기록.
    ★ 11/13 172438: 17:57 외부DRM 신청 9번이 '신청 창이 안 열림(안내 문구 없음)'(창도 팝업도 안 보임)이었고, 그 뒤 에이전트가
      '외부DRM 문서 반출이 진행 중'이라며 신청·종료를 거절했다 — 안 보이는 창으로 남았는지, 늦게 열렸는지 알 근거가 없었다."""
    import ctypes
    from ctypes import wintypes

    import win32gui
    import win32process

    def exe(pid: int) -> str:
        h = ctypes.windll.kernel32.OpenProcess(0x1000, False, pid)   # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return ""
        try:
            buf = ctypes.create_unicode_buffer(1024)
            size = wintypes.DWORD(1024)
            if ctypes.windll.kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
                return Path(buf.value).name
            return ""
        finally:
            ctypes.windll.kernel32.CloseHandle(h)

    hits: list[dict] = []

    def cb(h, _):
        try:
            t = win32gui.GetWindowText(h) or ""
            if t and any(k in t for k in SNAPSHOT_HINTS):
                pid = win32process.GetWindowThreadProcessId(h)[1]
                hits.append({"hwnd": h, "title": t[:60], "class": win32gui.GetClassName(h)[:40],
                             "visible": bool(win32gui.IsWindowVisible(h)), "pid": pid, "exe": exe(pid)})
        except Exception:
            pass
        return True
    try:
        win32gui.EnumWindows(cb, None)
    except Exception as exc:
        return [{"error": f"{type(exc).__name__}: {exc}"[:120]}]
    return hits[:20]


class ExternalDrmExportFlow:
    """파일 선택 → 우클릭 → 외부DRM 반출 신청 → v2 마법사 전진(필드 채움) → (옵트인) 신청."""

    def __init__(self, cloudoc: CloudocApp, recorder: TestRecorder | None = None):
        self.cloudoc = cloudoc
        self.recorder = recorder
        self.dialog: ExportRequestDialogV2 | None = None

    def _file_age(self, name: str) -> float | None:
        """테스트가 만든 파일이면 만든 뒤 지난 초(conftest target_file 기록의 경로). 모르면 None."""
        try:
            path = ((self.recorder.result.data.get("target_file") or {}) if self.recorder else {}).get("path")
            if path and Path(path).name == name and Path(path).exists():
                return round(time.time() - Path(path).stat().st_ctime, 1)
        except Exception as exc:
            log.debug("파일 생성 시각 읽기 실패: %s", exc)
        return None

    def _open_wizard(self, spec: ExternalDrmInput, outcome: ExternalDrmOutcome, tag: str) -> tuple[Any, str]:
        """파일 선택 → 우클릭 → 외부DRM 메뉴 → 신청 창. 반환 (창, 막힌 이유). 막혔으면 창은 None(팝업·빈 창은 닫음)."""
        explorer = self.cloudoc.explorer
        with self._step(f"테스트 파일 선택{tag}") as step:
            explorer.select_file(spec.target_file)
            step.data["file"] = spec.target_file

        with self._step(f"컨텍스트 메뉴 열기{tag}") as step:
            menu = explorer.open_context_menu()
            outcome.menu_items = [item.to_dict() for item in menu.items()]
            step.data["menu_items"] = outcome.menu_items
            if not any("DRM" in (n or "") for n in menu.item_names()):
                raise PreconditionNotMet(
                    "이 대상에 '외부DRM 반출 신청' 메뉴가 없습니다(정책/파일종류). "
                    "외부DRM 이 허용된 파일로 시도하세요."
                )

        # 구버전 창은 '메뉴 뒤 새로 뜬 것'만 본다(앞서 사람이 열어 둔 창은 건드리지 않음)
        before_old = {w.get("hwnd") for w in old_windows(drm_windows_snapshot())}
        with self._step(f"'{spec.menu_label}' 메뉴 실행{tag}") as step:
            # v2 는 별도 프로세스 WPF 창이라 메뉴가 '닫혔는지' 로 성공을 보지 않는다.
            menu.click_action(spec.menu_action, wait_closed=False)
            step.data["menu_action"] = spec.menu_action

        with self._step(f"외부DRM 반출 신청 창(v2) 확인{tag}") as step:
            # 신청 창과 막힘 팝업 중 **먼저 뜨는 쪽**을 본다(팝업이면 바로 닫는다)
            dialog, blocked_msg = self._wait_wizard_or_block(timeout=12.0)
            if dialog is None:
                # 신청 창이 안 뜸 → 안내 팝업으로 막힘. 문구를 남긴다(팝업은 닫음).
                msg = blocked_msg or self._read_block_popup() or "신청 창이 안 열림(안내 문구 없음)"
                no_popup = not blocked_msg and msg.startswith("신청 창이 안 열림")
                snap = drm_windows_snapshot()
                step.data["windows_at_block"] = snap
                log.info("외부DRM 막힘 순간 관련 창(숨은 창 포함): %s", snap or "없음")
                # ★ 12/03 200.5 DESKTOP-MBCGO6M: 구버전 창('외부DRM 문서 반출' #32770)이 떴는데 리뉴얼 창만 알아 못 보고 안 닫아
                #   칸마다 창이 쌓였다(다음 신청은 '이미 창이 있다'). → 닫고(X, 신청 안 함) '구버전이라 못 함'으로 멈춘다
                old = old_windows(snap, before_old)
                if old:
                    closed = close_windows(old)
                    step.data.update({"old_version_window": old, "old_window_closed": closed})
                    log.warning("구버전 외부DRM 창이 떠서 닫음(%s) — %s", closed, OLD_WINDOW_REASON)
                    left = [c["hwnd"] for c in closed if not c["closed"]]
                    raise OldDrmWindow(OLD_WINDOW_REASON + (f" · 안 닫힌 창 {left} — 손으로 닫아 주세요" if left else ""))
                # 팝업을 닫으면 그 **뒤에 신청 창이 남아 있을 수 있다**(10/15 사용자 목격 — 빈 창).
                # ★ 10/20 실측(200.7): '백업 대상 보안디스크가 존재하지 않습니다' 팝업이 신청 창보다 **먼저** 뜨고,
                #   신청 창은 그 뒤 3초가 넘어서 **파일이 든 채로** 열렸다 → 3초만 보고 '막힘'으로 끝내 창이 남았고,
                #   막힌 것도 아니었다. 그래서 남은 창을 더 오래(8초) 보고, 파일이 들어 있으면 그 팝업은 **막힘이 아니라
                #   다른 안내**로 기록하고 창을 그대로 쓴다. 빈 창(총 0개)이면 예전처럼 막힘 + 취소.
                # ★ 11/13 172438: 팝업도 창도 없이 끝난 신청(17:57 ×9) 뒤 에이전트가 '외부DRM 문서 반출 진행 중'으로 남았다 —
                #   창이 늦게 열려 아무도 안 닫은 것으로 본다(가정 — 아래 '늦게 열림' 줄이 나오면 확인). 팝업이 없을 때만 더 오래 본다.
                t_late = time.monotonic()
                leftover = ExportRequestDialogV2.find_open(timeout=30.0 if no_popup else 8.0)
                if leftover is not None and no_popup:
                    late = round(time.monotonic() - t_late + 12.0, 1)
                    log.warning("외부DRM 신청 창이 늦게 열림(메뉴 뒤 약 %s초) — 그 창을 씁니다.", late)
                    step.data["late_open_s"] = late
                elif no_popup:
                    snap2 = drm_windows_snapshot()
                    step.data["windows_after_wait"] = snap2
                    log.warning("외부DRM 신청 창이 끝내 안 보임(팝업도 없음) — 42초 뒤 관련 창: %s", snap2 or "없음")
                if leftover is not None:
                    left_count = leftover.file_count_text() or ""
                    for _ in range(6):   # 파일이 늦게 붙을 수 있다 — 아래 본 경로와 같이 3초까지 지켜본다
                        if left_count and not left_count.replace(" ", "").startswith("총0"):
                            break
                        time.sleep(0.5)
                        left_count = leftover.file_count_text() or ""
                    if left_count and not left_count.replace(" ", "").startswith("총0"):
                        log.info("안내 팝업(%s) 뒤에 신청 창이 파일과 함께 열렸습니다 — 막힘이 아니라 안내로 기록합니다.", msg)
                        step.data.update({"notice_before_wizard": msg, "file_count_text": left_count})
                        outcome.file_count_text = left_count
                        self.dialog = leftover
                        outcome.dialog_title = leftover.title()
                        outcome.security_level = leftover.security_level() or ""
                        step.data["dialog_title"] = outcome.dialog_title
                        return leftover, ""
                    step.data["leftover_cancelled"] = leftover.cancel()
                step.data.update({"blocked": True, "blocked_message": msg, "shape": "창 안 열림"})
                return None, msg
            count = dialog.file_count_text() or ""
            # 빈 신청 창(총 0개) — 위에 안내 팝업이 같이 뜬다(10/14). 파일이 늦게 붙을 수 있어 3초 지켜본다.
            for _ in range(6):
                if count and not count.replace(" ", "").startswith("총0"):
                    break
                time.sleep(0.5)
                count = dialog.file_count_text() or ""
            if count.replace(" ", "").startswith("총0"):
                msg = self._read_block_popup(exclude=dialog.win) or "신청 창에 파일이 0개로 열림(안내 문구 없음)"
                try:   # 취소(C) — 닫혔는지까지 확인한다(안 닫히면 다음 신청이 이 창에 걸린다)
                    if not dialog.cancel():
                        log.warning("빈 외부DRM 창이 안 닫혔습니다 — 다음 신청이 막힐 수 있습니다.")
                except Exception as exc:
                    log.warning("빈 외부DRM 창 취소 실패(창이 남을 수 있음): %s", exc)
                step.data.update({"blocked": True, "blocked_message": msg, "shape": "빈 신청 창(총 0개)",
                                  "file_count_text": count})
                return None, msg
            self.dialog = dialog
            outcome.dialog_title = dialog.title()
            outcome.security_level = dialog.security_level() or ""
            outcome.file_count_text = count
            step.data["dialog_title"] = outcome.dialog_title
            step.data["security_level"] = outcome.security_level
            step.data["file_count_text"] = outcome.file_count_text
            return dialog, ""

    @staticmethod
    def _settle_after_block() -> None:
        """다시 신청하기 전 — 막힘 팝업과 우클릭 메뉴가 화면에서 사라질 때까지(고정 대기 아님)."""
        from pywinauto import Desktop

        from ..windows.settle import wait_menus_closed
        wait_menus_closed(Desktop(backend="uia"))

    def run(self, spec: ExternalDrmInput) -> ExternalDrmOutcome:
        outcome = ExternalDrmOutcome(target_file=spec.target_file)
        dialog, msg = self._open_wizard(spec, outcome, "")
        if dialog is None:
            # 막힘은 **제품 동작**이다 — 정책(반출신청 정책의 개인정보문서/보안등급문서 칸)이 금지면 이렇게 막는다
            # (10/15 실측으로 원인 확인). 그래서 건너뛰지 않고 blocked 로 **기록하고 끝낸다** — 기대와 맞는지는
            # 호출자가 판단한다. 10/14 의 '한 번 더 해 보기'(타이밍 가설)는 원인이 밝혀져 뺐다.
            if busy_message(msg):
                # 앞 작업이 남은 환경 — 정책 막힘이 아니다(11/13 172438: DRM 정책 매트릭스 5개가 이것으로 fail 로 찍혔다)
                snap = drm_windows_snapshot()
                log.warning("외부DRM 신청이 '진행 중인 작업'으로 거절됨 — 앞 작업이 남은 환경. 관련 창: %s", snap or "없음")
                if self.recorder:
                    self.recorder.record("drm_busy", {"file": spec.target_file, "message": msg, "windows": snap})
                raise PreconditionNotMet(
                    "에이전트에 앞 외부DRM 작업이 남아 새 신청이 거절됨('현재 진행 중인 작업이 있습니다') — 정책 판정 불가. "
                    "앞 테스트가 남긴 외부DRM 창·작업을 정리한 뒤 다시"
                    + (f" · 남은 창 {[w.get('title') for w in snap]}" if snap else " · 보이는 관련 창 없음"))
            outcome.blocked = True
            outcome.blocked_message = msg
            log.info("외부DRM 신청이 막힘: %s", msg)
            if self.recorder:
                self.recorder.record("drm_blocked", {"file": spec.target_file, "message": msg,
                                                     "policy_denied": denied_message(msg)})
            return outcome

        # --- 마법사 전진: SendBtn 이 나올 때까지, 각 패널에서 가능한 필드만 채운다 ----
        try:
            self._drive_wizard(dialog, spec, outcome)
        except BaseException:
            self._cancel_left(dialog, "마법사 진행 중 오류")
            raise

        if not outcome.reached_final:
            log.warning("최종(결재확인) 스텝에 도달하지 못했습니다. 이메일 게이트/정책 확인 필요.")
            # ★ 11/24: 전엔 여기서 창을 닫지 않고 돌아갔다 — 11/23 전체 실행(174012) 승인권자 유형 매트릭스가 9칸 모두 OTP 단계에서
            #   멈춘 외부DRM 창 9개를 남겼고, 그 뒤 반출 신청이 모두 '현재 진행 중인 작업이 있습니다'로 막혀 실패 22·건너뜀 24 로 번졌다
            self._cancel_left(dialog, "최종 스텝 못 감")
            return outcome

        # 지정한 승인권자가 콤보에 없으면(=그 사람이 승인권자 아님) 제출하지 않는다.
        # self 모드면 '자가승인 정책 꺼짐/미적용' 이라 잘못된 신청을 만들면 안 된다. 취소하고 표시.
        if outcome.approver_missing:
            log.warning("지정 승인권자 %r 가 콤보에 없음(승인권자 목록: %s) — 제출 안 함.",
                        spec.approver, outcome.approvers)
            dialog.cancel()
            return outcome

        if spec.require_approve_method and spec.approve_method and not outcome.approve_method_set:
            log.warning("결재방법 %r 를 고르지 못함(라디오 %s) — 제출 안 함.",
                        spec.approve_method, outcome.approve_method_state)
            dialog.cancel()
            return outcome

        if not spec.submit:
            if self.recorder:
                self.recorder.skip_step("외부DRM 반출 신청 제출", reason="submit=False (드라이런)")
            log.info("submit=False 이므로 신청하지 않고 종료합니다(취소).")
            dialog.cancel()
            return outcome

        with self._step("외부DRM 반출 신청 제출(SendBtn)") as step:
            outcome.submitted = dialog.submit(allow_submit=True)
            # '눌렀다' 가 아니라 창이 보여준 상태 문구로 판정한다(성공/오류).
            status = self._wait_submit_status(dialog)
            outcome.submit_status = status or ""
            step.data["submitted"] = outcome.submitted
            step.data["submit_status"] = outcome.submit_status

        # 완료창을 닫는다(안 닫으면 다음 실행 때 남아 방해). 판정과 무관하니 실패해도 넘어간다.
        try:
            dialog.close_completion()
        except Exception as exc:
            log.warning("완료창 닫기 실패(무시): %s", exc)

        return outcome

    def _cancel_left(self, dialog: Any, why: str) -> bool:
        """신청하지 않고 끝나는 마법사를 닫는다(닫혔는지까지 — ExportRequestDialogV2.cancel). 결과를 기록한다."""
        try:
            closed = bool(dialog.cancel())
        except Exception as exc:   # noqa: BLE001 - 닫기 실패는 기록하고 흐름은 이어 간다(남은 창은 테스트 뒷정리가 한 번 더 본다)
            log.warning("외부DRM 마법사 닫기 실패(%s): %s", why, exc)
            closed = False
        if not closed:
            log.warning("외부DRM 마법사가 안 닫혔습니다(%s) — 다음 반출 신청이 '진행 중인 작업'으로 막힐 수 있음", why)
        if self.recorder:
            self.recorder.record("drm_wizard_cancel", {"why": why, "closed": closed})
        return closed

    # --- 마법사 전진 -------------------------------------------------------
    def _drive_wizard(
        self, dialog: ExportRequestDialogV2, spec: ExternalDrmInput, outcome: ExternalDrmOutcome
    ) -> None:
        for i in range(_MAX_PANELS):
            sig = dialog.panel_signature()
            outcome.panels_seen.append(sig)
            log.info("[마법사 패널 %d] %s", i + 1, sig)

            # 스텝3(온라인 인증 상세): 이메일 = 진행 게이트. 편집허용도 여기.
            if dialog.has_email_field():
                if spec.recipient_email and not outcome.email_set:
                    with self._step("받는사람 이메일 입력") as step:
                        outcome.email_set = dialog.set_email(spec.recipient_email)
                        step.data["email"] = spec.recipient_email
                        step.data["email_set"] = outcome.email_set
                    if not outcome.email_set:
                        log.warning("이메일 입력 실패 — 게이트에서 정체될 수 있습니다.")
                elif not spec.recipient_email:
                    # 이메일 없이는 '다음' 이 안 먹는다(실측). 명시적으로 남기고 멈춘다.
                    raise PreconditionNotMet(
                        "온라인 인증 스텝에 도달했으나 recipient_email 이 비어 있습니다. "
                        "이메일이 진행 게이트라 더 전진할 수 없습니다(전용 환경 더미 이메일 필요)."
                    )
                if spec.edit_allow is not None and not outcome.edit_allow_set:
                    with self._step("협력사 편집 허용 설정") as step:
                        outcome.edit_allow_set = dialog.set_edit_allow(spec.edit_allow)
                        step.data["edit_allow"] = spec.edit_allow
                        step.data["edit_allow_set"] = outcome.edit_allow_set

            # 최종(결재확인): 승인권자 + 결재방법 + 사유. 여기서 멈춘다(제출은 run() 이 옵트인으로).
            if dialog.has_approve_method() or dialog.has_send():
                # 승인권자 선택(ApproverIDCb). 실측 2026-09-18: v2 마법사에도 승인권자 콤보가 있다.
                if dialog.has_approver_combo() and not outcome.approver_set:
                    with self._step("승인권자 선택") as step:
                        outcome.approvers = dialog.approvers()
                        # 지정한 승인권자가 콤보에 있나(부분일치=ID 포함). self 모드 자가승인 꺼짐 감지.
                        if spec.approver and not any(spec.approver in a for a in outcome.approvers):
                            outcome.approver_missing = True
                        sel = dialog.select_approver(spec.approver or None)
                        outcome.selected_approver = sel or ""
                        outcome.approver_set = bool(sel)
                        step.data["approvers"] = outcome.approvers
                        step.data["requested"] = spec.approver or "<첫 번째>"
                        step.data["selected"] = outcome.selected_approver
                        step.data["approver_missing"] = outcome.approver_missing
                if spec.approve_method and not outcome.approve_method_set:
                    with self._step("결재방법 선택(선/후결재)") as step:
                        outcome.approve_method_state = dialog.approve_method_state()
                        step.data["method_state_before"] = outcome.approve_method_state
                        outcome.approve_method_set = dialog.set_approve_method(spec.approve_method)
                        step.data["approve_method"] = spec.approve_method
                        step.data["approve_method_set"] = outcome.approve_method_set
                if spec.reason and not outcome.reason_set:
                    with self._step("신청 사유 입력") as step:
                        outcome.reason_set = dialog.set_reason(spec.reason)
                        step.data["reason_set"] = outcome.reason_set
                outcome.reached_final = True
                return

            # 아직 최종이 아니면 '다음' 으로 전진. 안 먹으면(게이트) 중단.
            if not dialog.next():
                log.warning("'다음(N)' 이 비활성/무동작 — 패널 %d(%s) 에서 정체.", i + 1, sig)
                return
            # next() 가 패널이 바뀌고 멈출 때까지 기다린다(고정 0.6초 뺌, 10/14)

        log.warning("패널 %d 개를 지나도 최종 스텝에 도달하지 못했습니다.", _MAX_PANELS)

    # --- 보조 -------------------------------------------------------------
    def _wait_submit_status(self, dialog: ExportRequestDialogV2, timeout: float = 15.0) -> str | None:
        """제출 후 '반출 신청 완료!'/'오류 발생' 이 뜰 때까지 폴링. '반출 신청 중...' 은 중간 상태."""
        end = time.monotonic() + timeout
        last = None
        while time.monotonic() < end:
            s = dialog.submit_status()
            if s:
                last = s
                if "중" not in s:  # 완료/오류 등 종결 문구면 확정
                    return s
            if not dialog.is_alive():
                return last
            time.sleep(0.5)
        return last

    def probe_available(self, target_file: str) -> dict[str, Any]:
        """외부DRM 신청 창이 (파일이 들어간 채로) 열리나만 본다(승인 권한 점검용) — 열리면 바로 취소. 신청·입력 안 함.
        한 번만 본다(같은 계정도 파일·때에 따라 갈려서 참고용, 10/14). 반환 {opened, denied, message}."""
        dialog, msg = self._open_wizard(ExternalDrmInput(target_file=target_file, recipient_email=""),
                                        ExternalDrmOutcome(target_file=target_file), "")
        if dialog is None:
            return {"opened": False, "denied": denied_message(msg), "message": msg}
        closed = False
        try:
            closed = dialog.cancel()   # 닫혔는지까지 본다(버튼 → 제목줄 → ESC)
        except Exception as exc:
            log.warning("확인용으로 연 외부DRM 창 취소 실패(창이 남을 수 있음): %s", exc)
        if not closed:
            log.warning("확인용으로 연 외부DRM 창이 안 닫혔습니다 — 화면에 남아 있을 수 있습니다.")
        return {"opened": True, "denied": False, "message": "", "closed": closed}

    def _find_block_popup(self, exclude: Any = None) -> tuple[Any, str]:
        """지금 떠 있는 막힘 안내 팝업 (창, 문구). 없으면 (None, ""). **닫지 않는다.**"""
        try:
            from pywinauto import Desktop

            desk = Desktop(backend="uia")
            for w in desk.windows():
                try:
                    cls = w.element_info.class_name or ""
                    title = w.window_text() or ""
                except Exception:
                    continue
                if cls != "#32770" and "반출" not in title and "DRM" not in title:
                    continue
                from ..windows.uia_driver import BROWSER_CLASSES
                if cls in BROWSER_CLASSES:   # 11/03 — 실행 화면 탭 제목에 '반출'이 들어갈 수 있다(웹 페이지 [확인]을 누르면 안 됨)
                    continue
                try:   # 뒤에 남은 신청 창 자신(빈 창)은 팝업이 아니다
                    if exclude is not None and w.handle == exclude.handle:
                        continue
                except Exception as exc:
                    log.debug("막힘 팝업 후보 창 비교 실패: %s", exc)
                # ★ 신청 창 자체를 팝업으로 보면 안 된다 — 제목에 '반출'·'DRM' 이 들어가 후보에 걸린다.
                #   10/15: 신청 창이 아직 v2 로 인식되기 전(버튼이 늦게 뜸)에 팝업으로 잡아 **닫아 버렸다**
                #   → 선결재인데 '막힘'으로 기록됨. 마법사 버튼이 있으면 팝업이 아니다.
                probe = ExportRequestDialogV2(w)
                if probe._by_id(AID_NEXT) or probe._by_id(AID_ADD_FILE):
                    continue
                if any(k in title for k in OTHER_AGENT_WINDOWS):
                    continue   # 에이전트의 다른 창(알림 관리 등)은 막힘 팝업이 아니다
                if not self._has_confirm_button(w):
                    continue   # 막힘 안내는 [확인] 하나짜리 창이다 — 버튼이 없으면 다른 창
                try:   # 입력칸이 있으면 안내 팝업이 아니라 신청 **창**이다(10/20 — 앞서 연 반출 신청 창이 닫히는 중에
                    #   '반출' 제목 + [확인] 버튼으로 팝업 후보에 걸려, 칸 이름(제목·승인권자·열람 암호…)을 안내로 기록했다)
                    if any(True for _ in w.descendants(control_type="Edit")) or                             any(True for _ in w.descendants(control_type="ComboBox")):
                        continue
                except Exception as exc:
                    log.debug("막힘 팝업 후보 입력칸 확인 실패: %s", exc)
                texts = []
                try:
                    for t in w.descendants(control_type="Text"):
                        txt = (t.window_text() or "").strip()
                        if txt:
                            texts.append(txt)
                except Exception as exc:
                    log.debug("막힘 팝업 글자 읽기 실패: %s", exc)
                if texts:
                    return w, " / ".join(texts[:6])
        except Exception as exc:
            log.warning("차단 팝업 찾기 실패: %s", exc)
        return None, ""

    @staticmethod
    def _has_confirm_button(win: Any) -> bool:
        """[확인]·[예]·[닫기] 버튼이 있나 — 막힘 안내 창을 다른 창과 가르는 기준(10/15)."""
        try:
            return any((b.window_text() or "").strip().startswith(("확인", "예", "닫기", "OK"))
                       for b in win.descendants(control_type="Button"))
        except Exception as exc:
            log.debug("팝업 버튼 확인 실패: %s", exc)
            return False

    def _wait_wizard_or_block(self, timeout: float = 12.0) -> tuple[Any, str]:
        """신청 창과 막힘 팝업을 **같이** 기다린다 — 먼저 뜨는 쪽을 돌려준다(10/15).

        전엔 신청 창만 12초 기다린 뒤에야 팝업을 봤다 → 팝업은 바로 떴는데 확인을 누르기까지 12초가 걸렸다
        (사용자 지적). 이제 0.3초마다 둘 다 보고, 팝업이 보이면 바로 닫는다."""
        end = time.monotonic() + timeout
        while True:
            dialog = ExportRequestDialogV2.find_open(timeout=0.3)
            if dialog is not None:
                return dialog, ""
            win, msg = self._find_block_popup()
            if win is not None:
                log.info("외부DRM 막힘 팝업을 바로 감지했습니다(%.1fs).", timeout - max(0.0, end - time.monotonic()))
                self._close_popup(win)
                return None, msg
            if time.monotonic() >= end:
                return None, ""

    def _read_block_popup(self, exclude: Any = None) -> str:
        """막힘 팝업 문구를 읽고 **닫는다**. 없으면 "".

        차단 문구를 단정하지 않는다(매뉴얼은 가설) — 보이는 글자를 그대로 남기고 판단은 사람에게 넘긴다.
        """
        win, msg = self._find_block_popup(exclude)
        if win is None:
            return ""
        self._close_popup(win)   # 안 닫으면 다음 신청이 이 창에 막힌다(10/15 사용자 목격)
        return msg

    #: 막힘 팝업에서 눌러도 되는 버튼(긍정/닫기). 취소·아니오는 누르지 않는다
    CLOSE_BUTTONS = ("확인", "예", "닫기", "OK")

    def _close_popup(self, win: Any) -> str:
        """막힘 안내 팝업을 닫는다 — **버튼(확인)을 invoke**, 안 되면 ESC. 닫혔는지 핸들로 확인한다(10/15).

        전엔 ESC 만 보냈는데 이 팝업은 WPF 라 ESC 로 안 닫혔다 → 창이 남아 다음 신청이 연달아 막혔다
        (사용자 목격). 마우스는 쓰지 않는다(invoke)."""
        from ..windows.settle import wait_window_gone

        how = ""
        try:
            for b in win.descendants(control_type="Button"):
                name = (b.window_text() or "").strip()
                if any(name.startswith(k) for k in self.CLOSE_BUTTONS):
                    b.invoke()
                    how = f"버튼 {name!r}"
                    break
        except Exception as exc:
            log.warning("막힘 팝업 버튼 찾기 실패: %s", exc)
        if not how:
            try:   # 키는 마지막 수단 — 먼저 제목줄 닫기(WindowPattern)
                win.iface_window.Close()
                how = "제목줄 닫기"
            except Exception as exc:
                log.warning("막힘 팝업 제목줄 닫기 실패 — ESC 로 시도합니다: %s", exc)
                try:
                    win.type_keys("{ESC}")
                    how = "ESC(마지막 수단)"
                except Exception as exc2:
                    log.warning("막힘 팝업 닫기(ESC) 실패: %s", exc2)
                    return "실패"
        if wait_window_gone(win, 5.0, description="막힘 팝업 닫힘"):
            log.info("막힘 팝업 닫음(%s).", how)
            return how
        log.warning("막힘 팝업이 안 닫혔습니다(시도: %s) — 다음 신청이 이 창에 막힐 수 있습니다.", how)
        return f"{how}(안 닫힘)"

    # --- recorder 래핑 -----------------------------------------------------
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
