"""외부DRM 반출 신청(신버전 v2 마법사) 페이지 오브젝트.

★ 마우스(click_input) 금지 — 버튼은 invoke(), 라디오·목록 항목은 select() 로 누른다(UIA 패턴).
  처음(2026-09-17)엔 click_input 으로 짜서 커서가 움직였고, 같은 부품을 쓴 변경 신청 창 테스트에서
  커서가 다음 케이스의 우클릭 메뉴를 닫아 버리는 문제가 났다(2026-10-06). tests/test_no_mouse_input.py 가 막는다.

v2 는 별도 WPF 창(제목 '외부DRM 반출 신청')이라 기존 UiaDriver(#32770 대상) 대신 pywinauto 를
직접 쓴다. 요소는 automation_id 로 찾는다(실측 2026-09-17, docs/dialog_versions.md).

스텝(마법사): 1 대상/기한 → 2 인증방식(정책 auth_type) → 3 이메일/OTP/편집허용 → 4 결재확인 → 신청.
이 클래스는 **primitive**(스텝 네비 + 필드 입력/읽기)만 제공하고, 순서 조립은 flow 가 한다.

안전: submit()(신청, SendBtn)만 되돌릴 수 없다 — allow_submit=True 일 때만 실제로 누른다.
"""
from __future__ import annotations

import time
from typing import Any

from ...core.logging_setup import get_logger
from ...person import same_person, split_person
from ..settle import expanded_items, ui_signature, wait_page_changed, wait_selected, window_gone
from ..ui_ids import ui_id

log = get_logger("page.export_v2")

TITLE_HINTS = ("반출 신청", "DRM")

# 실측 automation_id
#: 키 이름 그대로 config/locators/cloudoc_windows.yaml 의 export_wizard_ids 에(11/02 — 값은 YAML 에만)
AID = {k: ui_id(f"export_wizard_ids.{k}") for k in ("add_file", "add_folder", "next", "back", "cancel", "send", "email", "reason", "sec_level", "otp", "edit_allow", "file_count", "approver")}


class ExportRequestDialogV2:
    """외부DRM 반출 신청(v2 마법사) 창 하나에 대한 조작."""

    def __init__(self, win: Any):
        self.win = win

    # --- 진입 --------------------------------------------------------------
    @classmethod
    def find_open(cls, *, timeout: float = 10.0) -> "ExportRequestDialogV2 | None":
        """열려 있는 v2 마법사 창을 찾는다. NextBtn/AddFileBtn 이 있어야 v2 로 인정."""
        from pywinauto import Desktop

        desk = Desktop(backend="uia")
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            for w in desk.windows():
                try:
                    title = w.window_text() or ""
                except Exception:
                    continue
                if not any(h in title for h in TITLE_HINTS):
                    continue
                probe = cls(w)
                if probe._by_id(AID["next"]) or probe._by_id(AID["add_file"]):
                    log.info("v2 마법사 창 감지: %r", title)
                    return probe
            time.sleep(0.4)
        return None

    # --- 요소 찾기 ---------------------------------------------------------
    def _by_id(self, auto_id: str, control_type: str | None = None, *, visible_only: bool = True) -> Any:
        try:
            gen = self.win.descendants(control_type=control_type) if control_type else self.win.descendants()
        except Exception:
            return None
        for d in gen:
            try:
                if (getattr(d.element_info, "automation_id", "") or "") != auto_id:
                    continue
                if visible_only and not d.is_visible():
                    continue
                return d
            except Exception:
                continue
        return None

    def _radio_by_name(self, name: str) -> Any:
        try:
            for r in self.win.descendants(control_type="RadioButton"):
                try:
                    if (r.window_text() or "").strip() == name and r.is_visible():
                        return r
                except Exception:
                    continue
        except Exception as exc:
            log.debug("라디오 '%s' 찾기 실패(창 닫힘?): %s", name, exc)
        return None

    # --- 읽기 --------------------------------------------------------------
    def title(self) -> str:
        try:
            return self.win.window_text() or ""
        except Exception:
            return ""

    def security_level(self) -> str | None:
        el = self._by_id(AID["sec_level"], "Text")
        return (el.window_text() or "").strip() if el else None

    def file_count_text(self) -> str | None:
        el = self._by_id(AID["file_count"], "Text")
        return (el.window_text() or "").strip() if el else None

    def has_next(self) -> bool:
        el = self._by_id(AID["next"], "Button")
        return bool(el and el.is_enabled())

    def has_send(self) -> bool:
        el = self._by_id(AID["send"], "Button")
        return bool(el and el.is_visible())

    def has_email_field(self) -> bool:
        """이메일 입력칸(autoTextBox)이 보이면 True — 지금이 스텝3(온라인 인증 상세)라는 신호."""
        el = self._by_id(AID["email"], "Edit")
        return bool(el and el.is_visible())

    def has_approve_method(self) -> bool:
        """결재방법(선/후결재) 라디오가 보이면 True — 지금이 최종 결재확인 스텝이라는 신호."""
        return bool(self._radio_by_name("선결재") or self._radio_by_name("후결재"))

    def has_approver_combo(self) -> bool:
        el = self._by_id(AID["approver"], "ComboBox")
        return bool(el and el.is_visible())

    @staticmethod
    def _item_label(item: Any) -> str:
        """ListItem 의 표시 이름을 읽는다. WPF 콤보라 window_text 는 모델 repr
        ('npUIExtLib.Models.ApproverInfoModel') 이고, **진짜 이름은 자식 Text 에** 있다
        (예: '김지원(jiwon01) - 품질보증팀'). 실측 2026-09-18."""
        try:
            for t in item.descendants(control_type="Text"):
                tx = (t.window_text() or "").strip()
                if tx:
                    return tx
        except Exception as exc:
            log.debug("항목 표시 이름(자식 Text) 읽기 실패 — window_text 로: %s", exc)
        try:
            return (item.window_text() or "").strip()
        except Exception:
            return ""

    def approvers(self) -> list[str]:
        """승인권자 콤보(ApproverIDCb)의 선택지 표시 이름 목록. 최종 스텝에서만 있다."""
        cb = self._by_id(AID["approver"], "ComboBox")
        if not cb:
            return []
        try:
            cb.expand()
            names = [self._item_label(i) for i in expanded_items(cb)]   # 고정 0.4초 대신(10/14)
            cb.collapse()
            return [n for n in names if n]
        except Exception as exc:
            log.warning("승인권자 목록 읽기 실패: %s", exc)
            return []

    def panel_signature(self) -> str:
        """지금 보이는 패널이 무엇인지 사람이 읽는 한 줄. 판정 아니라 기록용(로그/리포트)."""
        if self.submit_status():
            return f"제출후:{self.submit_status()}"
        if self.has_send() or self.has_approve_method():
            return "결재확인(최종)"
        if self.has_email_field():
            return "온라인 인증 상세(이메일/OTP/편집허용)"
        if self.has_next():
            return "진행중(대상/기한 또는 인증방식)"
        return "불명"

    def submit_status(self) -> str | None:
        """제출 후 상태 문구를 읽는다. '반출 신청 완료!' / '오류 발생' 등.

        SendBtn 을 누른 뒤 성공/실패를 **동작(문구)으로** 판정하기 위한 근거(CLAUDE.md 결과 판정).
        아직 제출 전이면 None.
        """
        markers = ("반출 신청 완료", "오류 발생", "반출 신청 중")
        try:
            for t in self.win.descendants(control_type="Text"):
                try:
                    txt = (t.window_text() or "").strip()
                except Exception:
                    continue
                if any(m in txt for m in markers) and (t.is_visible() if hasattr(t, "is_visible") else True):
                    return txt
        except Exception as exc:
            log.debug("제출 상태 문구 읽기 실패(창 닫힘?): %s", exc)
        return None

    def is_alive(self) -> bool:
        """창이 아직 살아 있는지(닫혔으면 False). '창이 닫혔다'=흐름 종료 판정에 쓴다."""
        try:
            return bool(self.win.is_visible())
        except Exception:
            return False

    # --- 스텝 네비 ---------------------------------------------------------
    def next(self) -> bool:
        el = self._by_id(AID["next"], "Button")
        if not (el and el.is_enabled()):
            log.warning("다음(NextBtn) 이 없거나 비활성.")
            return False
        before = ui_signature(self.win)
        el.invoke()
        wait_page_changed(self.win, before, description="[다음] 뒤 패널")   # 고정 1초 대신 — 패널이 바뀌고 멈출 때까지(10/14)
        return True

    def back(self) -> bool:
        el = self._by_id(AID["back"], "Button")
        if not el:
            return False
        before = ui_signature(self.win)
        el.invoke()
        wait_page_changed(self.win, before, description="[이전] 뒤 패널")
        return True

    def cancel(self) -> bool:
        """'취소(C)' 로 닫는다. **눌렀다가 아니라 닫혔는지로 판정한다**(10/15).

        전엔 invoke 하고 바로 True 였다 → 빈 신청 창이 그대로 남아 다음 신청이 그 창에 걸렸다(사용자 목격).
        키(ESC)는 마지막 수단이다 — 먼저 버튼, 다음 제목줄 닫기(WindowPattern)."""
        el = self._by_id(AID["cancel"], "Button")
        if el:
            try:
                el.invoke()
            except Exception as exc:
                log.warning("취소(CancelBtn) invoke 실패: %s", exc)
            if self._wait_closed(5.0):
                return True
            log.warning("취소를 눌렀는데 마법사가 안 닫혔습니다 — 제목줄 닫기로 시도합니다.")
        if self._close_by_title_bar():
            return True
        try:
            log.warning("버튼·제목줄로 못 닫아 ESC 로 시도합니다(마지막 수단).")
            self.win.type_keys("{ESC}")
        except Exception as exc:
            log.warning("마법사 취소(ESC) 실패: %s", exc)
            return False
        return self._wait_closed(3.0)

    def open_approval_status(self) -> bool:
        """제출 후 완료창의 '승인현황 보기(N)' 를 눌러 승인 화면을 연다(자가승인 진입, 로그인 불필요).

        실측(사용자 확인 2026-09-18): 자가승인은 이 버튼으로 로그인 없이 바로 승인창이 뜬다."""
        try:
            for b in self.win.descendants(control_type="Button"):
                try:
                    if "승인현황" in (b.window_text() or "") and b.is_visible():
                        b.invoke()
                        return True
                except Exception:
                    continue
        except Exception as exc:
            log.warning("'승인현황 보기' 버튼 찾기 실패: %s", exc)
        return False

    def close_completion(self) -> bool:
        """제출 후 완료창(반출 신청 완료!)을 닫는다. 닫혔는지 **창 핸들로 확인**한다.

        완료 화면은 결재방법마다 다르다(실측 2026-10-07, run 20261007-123148 버튼 목록):
          선결재  '승인현황 보기(N)' · '닫기(C)' 가 보임 → '닫기(C)' invoke
          후결재  보이는 버튼이 **'링크 복사' 하나뿐**(제출 즉시 링크가 생기므로). '닫기(C)'·CancelBtn 은 숨김
                  → 누를 닫기 버튼이 없다 → **제목줄 닫기(aid CloseButton, UIA invoke)** 로 닫는다.
        그 밖에 보이는 닫기가 없으면 CancelBtn → ESC, 그래도 남으면 제목줄 닫기. 안 닫으면 다음 실행 때 창이
        쌓인다(10/7 첫 실행: 후결재 완료창 2개가 남음 — 그땐 '눌렀다'만 보고 닫힘을 확인 안 했다)."""
        path = ""
        buttons: list[str] = []
        visible: list[str] = []
        try:
            for b in self.win.descendants(control_type="Button"):
                try:
                    text = (b.window_text() or "").strip()
                    shown = bool(b.is_visible())
                    buttons.append(f"{text!r}/{b.element_info.automation_id!r}/visible={shown}")
                    if shown and text:
                        visible.append(text)
                    if not path and text.startswith("닫기") and shown:
                        b.invoke()
                        path = f"버튼 {text!r}"
                except Exception:
                    continue
        except Exception as exc:
            log.warning("완료창 버튼 읽기 실패: %s", exc)
        if not path and visible == ["링크 복사"]:
            # 후결재 완료 화면 — 닫기 버튼이 원래 없다. 정상 경로라 경고 없이 제목줄로 닫는다.
            closed_by = self._close_by_title_bar()
            if closed_by:
                log.info("완료창 닫음(후결재 완료 화면 — 제목줄 %s).", closed_by)
                return True
            log.warning("후결재 완료창을 제목줄로도 못 닫음. 버튼=%s", buttons)
            return False
        if not path:
            path = "CancelBtn/ESC" if self.cancel() else "실패"
        self._wait_closed(3.0)   # 고정 1초 대신 닫힐 때까지(10/14)
        if self._still_open():
            log.warning("완료창이 안 닫혔습니다(시도: %s). 창=%r 버튼=%s", path, self.title(), buttons)
            closed_by = self._close_by_title_bar()
            if closed_by:
                log.warning("완료창을 제목줄 닫기로 닫음(%s) — 위 경고가 처음 시도가 안 먹은 기록.", closed_by)
                return True
            return False
        log.info("완료창 닫음(%s).", path)
        return True

    def _close_by_title_bar(self) -> str:
        """제목줄 닫기 버튼(aid CloseButton)을 invoke, 안 되면 WindowPattern.Close. 닫혔으면 그 경로, 아니면 ''."""
        for how in ("CloseButton", "WindowPattern"):
            try:
                if how == "CloseButton":
                    btn = self._by_id(ui_id("export_wizard_ids.close_button"), "Button")
                    if not btn:
                        continue
                    btn.invoke()
                else:
                    self.win.iface_window.Close()
                if self._wait_closed(3.0):
                    return how
            except Exception:
                if not self._still_open():
                    return how
        return ""

    def _wait_closed(self, timeout: float) -> bool:
        end = time.monotonic() + timeout
        while self._still_open():
            if time.monotonic() >= end:
                return False
            time.sleep(0.1)
        return True

    def _still_open(self) -> bool:
        """창이 아직 떠 있나 — **창 핸들로 Win32 에 직접** 묻는다(IsWindow·IsWindowVisible).

        ★ 첫 구현(10/7)은 self.win.exists() 를 불렀는데 UIA 래퍼엔 exists() 가 없어 매번 예외 → '닫힘' 으로
          처리됐다. 실제로는 후결재 완료창 2개가 남았는데 로그는 '완료창 닫음' (사용자 목격). 예외를 '닫힘' 으로
          삼키지 않는다 — 핸들을 못 얻으면 '열려 있음' 으로 보고 경고가 남게 한다."""
        try:
            import ctypes
            hwnd = int(getattr(self.win, "handle", None) or self.win.element_info.handle or 0)
        except Exception:
            return True
        if not hwnd:
            return True
        user32 = ctypes.windll.user32
        return bool(user32.IsWindow(hwnd)) and bool(user32.IsWindowVisible(hwnd))

    # --- 필드 입력 ---------------------------------------------------------
    def set_email(self, email: str) -> bool:
        el = self._by_id(AID["email"], "Edit")
        if not el:
            log.warning("이메일 입력칸(autoTextBox) 을 못 찾음(스텝3 아님?).")
            return False
        try:
            el.set_focus()
            try:
                el.set_edit_text(email)
            except Exception:
                el.type_keys(email, with_spaces=True)
            log.info("받는사람 이메일 입력: %s", email)
            return True
        except Exception as exc:
            log.warning("이메일 입력 실패: %s", exc)
            return False

    def set_reason(self, text: str) -> bool:
        el = self._by_id(AID["reason"], "Edit")
        if not el:
            return False
        try:
            el.set_focus()
            el.set_edit_text(text)
            return True
        except Exception:
            return False

    def approve_method_state(self) -> dict[str, dict | None]:
        """결재방법 라디오 상태 {'선결재': {'enabled','selected'} | None, '후결재': …}. 정책 매트릭스·결재 시점 측정용(변경 신청 창도 씀)."""
        out: dict[str, dict | None] = {}
        for name in ("선결재", "후결재"):
            r = self._radio_by_name(name)
            if r is None:
                out[name] = None
                continue
            try:
                out[name] = {"enabled": bool(r.is_enabled()), "selected": bool(r.is_selected())}
            except Exception as exc:
                out[name] = {"error": f"{type(exc).__name__}: {exc}"}
        return out

    def set_approve_method(self, method: str) -> bool:
        """결재방법 선택. method: 'previous'(선결재) | 'after'(후결재)."""
        name = {"previous": "선결재", "after": "후결재"}.get(method)
        if not name:
            raise ValueError(f"모르는 결재방법: {method} (previous/after)")
        r = self._radio_by_name(name)
        if not r:
            log.warning("결재방법 라디오 '%s' 없음(최종 스텝 아님?).", name)
            return False
        try:
            r.select()
            return True
        except Exception:
            return False

    def select_approver(self, name: str | None = None) -> str | None:
        """승인권자 콤보(ApproverIDCb)에서 승인권자를 고른다. 최종 결재확인 스텝.

        WPF 콤보라 항목명이 opaque → **펼쳐서 자식 Text(표시 이름)로 매칭해 클릭**한다.
        name 은 ID/이름의 일부면 된다(예 'jiwon01' → '김지원(jiwon01) - 품질보증팀' 매칭).
        자가승인이면 name 에 본인 ID 를 준다. name 이 없으면 목록 첫 번째.
        Returns: 실제로 선택된 표시 이름, 실패 시 None.
        """
        cb = self._by_id(AID["approver"], "ComboBox")
        if not cb:
            log.warning("승인권자 콤보(ApproverIDCb) 없음(최종 스텝 아님?).")
            return None
        try:
            cb.expand()
            items = expanded_items(cb)   # 고정 0.5초 대신(10/14)
            pick, pick_txt = None, ""
            for it in items:
                label = self._item_label(it)
                # '이름(ID)'·ID·이름으로 — 200.5 목록은 이름만(cloudoc_e2e.person, 10/13). 부분일치 금지('김지원'→'김지원2')
                if name and same_person(name, *split_person(label), label):
                    pick, pick_txt = it, label
                    break
            if pick is None:
                if name:
                    log.warning("승인권자 목록에 '%s' 없음. 목록: %s", name,
                                [self._item_label(i) for i in items])
                if not name and items:          # 기본: 첫 번째
                    pick = items[0]
                    pick_txt = self._item_label(pick)
            if pick is None:
                try:
                    cb.collapse()
                except Exception as exc:
                    log.debug("승인권자 콤보 접기 실패: %s", exc)
                return None
            pick.select()
            wait_selected(pick)
            log.info("승인권자 선택: %r", pick_txt)
            return pick_txt
        except Exception as exc:
            log.warning("승인권자 선택 실패: %s", exc)
            return None

    def set_edit_allow(self, allow: bool) -> bool:
        """협력사 편집 허용(스텝3). allow=True '허용' / False '허용 불가'."""
        r = self._radio_by_name("허용" if allow else "허용 불가")
        if not r:
            return False
        try:
            r.select()
            return True
        except Exception:
            return False

    # --- 제출(옵트인) ------------------------------------------------------
    def submit(self, *, allow_submit: bool = False) -> bool:
        """신청(SendBtn) — **되돌릴 수 없다.** allow_submit=True 일 때만 실제로 누른다."""
        el = self._by_id(AID["send"], "Button")
        if not el:
            log.warning("신청(SendBtn) 버튼이 없음(최종 스텝 아님?).")
            return False
        if not allow_submit:
            log.warning("[드라이런] 신청 안 함(allow_submit=False).")
            return False
        el.invoke()
        log.info("외부DRM 반출 신청(SendBtn) 클릭.")   # 결과는 호출자가 상태 문구로 기다린다(고정 1.5초 뺌, 10/14)
        return True
