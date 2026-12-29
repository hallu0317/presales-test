"""보안 문서링크 마법사 — 보안등급 문서의 '문서링크 복사(N)' 창(WPF). 칸 ID 는 로케이터 YAML(secure_doclink)에만.

실측(2026-10-28, test_secure_doclink_probe): 옛 문서링크 창(#32770, 라디오)과 다르다.
  쪽: 받는 사람 유형 → 파일 목록 → 인증 방식(에이전트 로그인 필수) → 결재(승인권자·결재방법·신청사유, [복사(O)]=SendBtn).
  유효기한·횟수는 창 아래 요약('2026년 11월 02일 까지' · '9999회 제한') 옆 설정 아이콘 → '다운로드 설정' 칸 → [완료].
  창 안에 다른 쪽·칸 요소가 숨은 채 늘 들어 있다 → 글자·단추는 **보이는 것만** 본다.
마우스·좌표 없음. [복사](send)만 되돌릴 수 없다 — 호출자가 --submit 일 때만 부른다.
"""
from __future__ import annotations

import re
from typing import Any

from ...core.errors import TimeoutExpiredError
from ...core.logging_setup import get_logger
from ...core.waits import wait_until
from ..settle import wait_window_gone

log = get_logger("page.secure_doclink")

COUNT_SUMMARY_RE = re.compile(r"(\d[\d,]*)회 제한|제한 없음")
BUSY_TEXTS = ("생성 중", "LOADING", "처리중")
#: [복사] 뒤 창 안에 새로 뜨는 입력 검사 글자(10/28 '필수 입력 항목입니다.')
INVALID_RE = re.compile(r"필수 입력|입력해 ?주|선택해 ?주|할 수 없")


def _visible_tops() -> list[int]:
    import win32gui
    out: list[int] = []
    win32gui.EnumWindows(lambda h, _: (out.append(h) if win32gui.IsWindowVisible(h) and win32gui.GetClassName(h) == "#32770" else None) or True, None)
    return out


def _win32_texts(h: int) -> list[str]:
    import win32gui
    out = [win32gui.GetWindowText(h)]
    try:
        win32gui.EnumChildWindows(h, lambda c, _: out.append(win32gui.GetWindowText(c)) or True, None)
    except Exception:
        pass
    return [t.strip() for t in out if t and t.strip()][:8]


def _click_ok(h: int) -> str:
    """안내 대화상자(#32770)의 '확인' 단추를 BM_CLICK(마우스 아님) → 닫혔나."""
    import win32con
    import win32gui
    btns: list[int] = []
    win32gui.EnumChildWindows(h, lambda c, _: (btns.append(c) if win32gui.GetClassName(c) == "Button"
                                               and win32gui.GetWindowText(c).replace("&", "").startswith("확인") else None) or True, None)
    if btns:
        win32gui.PostMessage(btns[0], win32con.BM_CLICK, 0, 0)
    else:
        win32gui.PostMessage(h, win32con.WM_CLOSE, 0, 0)
    try:
        wait_until(lambda: (not win32gui.IsWindow(h) or not win32gui.IsWindowVisible(h)) or None, timeout=5.0, poll=0.1,
                   description="안내 창 닫힘")
        return "닫힘"
    except TimeoutExpiredError:
        return "안 닫힘"


#: 문서링크 막힘 안내 창 제목에 드는 말(10/28 실측: '문서링크 복사' · '오류')
NOTICE_TITLES = ("문서링크", "오류")   # '알림'은 넣지 않는다 — ClouDoc '알림 관리' 창과 겹침


def doclink_notices(owner: Any, locators, *, exclude: Any = None) -> list[dict[str, Any]]:
    """마법사 말고 떠 있는 WPF 안내 창(제목에 NOTICE_TITLES, [확인] 단추가 있음) — 글자를 읽고 [확인](invoke)으로 닫는다.
    ★ 10/28 151248: 보안등급 결재 '금지'면 파일 쪽에서 [다음] 뒤 '다음과 같은 이유로 문서링크 복사를 진행할 수 없습니다.
      · 문서링크 정책상 해당 문서를 반출할 수 없는 사용자(또는 부서)입니다.' 안내가 떴다 — #32770 이 아니라 WPF 창이라
      visible_dialogs 로는 안 잡혔다. 최상위 + owner(탐색기) 밑 + exclude(마법사) 안 창까지 본다. 마법사가 아예 안 뜬 때도 쓴다."""
    from pywinauto import Desktop
    wins = []
    for src in (lambda: Desktop(backend="uia").windows(),
                lambda: owner.descendants(control_type="Window") if owner is not None else [],
                lambda: exclude.descendants(control_type="Window") if exclude is not None else []):
        try:
            wins += list(src())
        except Exception:
            continue
    out, seen = [], set()
    for w in wins:
        try:
            h = int(w.handle or 0) or id(w)
            if h in seen or (exclude is not None and exclude.handle and w.handle == exclude.handle):
                continue
            seen.add(h)
            title = w.window_text() or ""
            # ★ 160851: 링크 공통 정책 용량·개수 막힘은 제목이 '오류'인 창('보안 정책에 의해 파일은 최대 1개까지 첨부할 수 있습니다.')
            if not w.is_visible() or not any(k in title for k in NOTICE_TITLES):
                continue
            from ..uia_driver import BROWSER_CLASSES
            if (w.element_info.class_name or "") in BROWSER_CLASSES:   # 11/03 — 실행 화면 탭(제목에 테스트 이름)의 웹 [확인]을 누르면 안 됨
                continue
            ok = next((b for b in w.descendants(control_type="Button")
                       if (b.window_text() or "").replace("_", "").strip().startswith("확인")), None)
            if ok is None or SecureDoclinkWizard.matches(w, locators):
                continue
            texts = [(t.window_text() or "").strip() for t in w.descendants(control_type="Text") if (t.window_text() or "").strip()]
            ok.invoke()
            gone = wait_window_gone(w, 5.0, description="문서링크 안내 닫힘")
            out.append({"title": title, "texts": texts[:8], "closed": gone})
        except Exception:
            continue
    return out


#: 밖에서 쓰는 이름 — 막힘 안내 대화상자(#32770)를 찾고 읽고 [확인](테스트가 창을 열기 전후로 비교할 때)
visible_dialogs = _visible_tops
dialog_texts = _win32_texts
press_ok = _click_ok


def _prop(e: Any, name: str) -> str:
    """UIA 요소 속성(CurrentHelpText·CurrentItemStatus 등) — 못 읽으면 ''."""
    try:
        return str(getattr(e.element_info.element, name) or "")
    except Exception:
        return ""


def _safe(fn) -> Any:
    try:
        return fn()
    except Exception:
        return None


def _aid(locators, key: str) -> str:
    return str(locators.get(f"secure_doclink.{key}").candidates[0].automation_id or "")


class SecureDoclinkWizard:
    def __init__(self, win: Any, locators):
        self.win, self._loc = win, locators

    @classmethod
    def matches(cls, win: Any, locators) -> bool:
        """이 창이 마법사인가 — 설정 아이콘(DownloadSettingBtn)이 있으면."""
        return cls(win, locators)._by("setting", "Button", visible=False) is not None

    @classmethod
    def find_open(cls, owner: Any, locators, *, timeout: float = 10.0) -> "SecureDoclinkWizard | None":
        """보이는 '문서링크' 제목 창 중 마법사(설정 아이콘 있음) — 최상위 + owner(탐색기) 밑.
        ★ 10/28 10:01: LinkShareDialog 의 창 찾기(#32770)는 이 WPF 창을 못 보고 남아 있던 다른 링크 창을 잡았다 → 따로 찾는다."""
        from pywinauto import Desktop

        def find():
            wins = []
            try:
                wins += list(Desktop(backend="uia").windows())
            except Exception:
                pass
            try:
                wins += list(owner.descendants(control_type="Window"))
            except Exception:
                pass
            for w in wins:
                try:
                    if w.is_visible() and "문서링크" in (w.window_text() or "") and cls.matches(w, locators):
                        return cls(w, locators)
                except Exception:
                    continue
            return None
        try:
            return wait_until(find, timeout=timeout, poll=0.3, description="보안 문서링크 마법사 창")
        except TimeoutExpiredError:
            return None

    def blocking_notices(self, owner: Any = None) -> list[dict[str, Any]]:
        """이 마법사 말고 떠 있는 문서링크 WPF 안내 창 — doclink_notices 참고."""
        return doclink_notices(owner, self._loc, exclude=self.win)

    def _by(self, key: str, ctype: str, *, visible: bool = True) -> Any:
        aid = _aid(self._loc, key)
        for e in self.win.descendants(control_type=ctype):
            try:
                if str(e.element_info.automation_id or "") == aid and (not visible or e.is_visible()):
                    return e
            except Exception:
                continue
        return None

    def texts(self) -> list[str]:
        out = []
        for e in self.win.descendants(control_type="Text"):
            try:
                if e.is_visible():
                    t = (e.window_text() or "").strip()
                    if t:
                        out.append(t[:100])
            except Exception:
                continue
        return out

    def buttons(self) -> dict[str, bool]:
        out: dict[str, bool] = {}
        for b in self.win.descendants(control_type="Button"):
            try:
                name = (b.window_text() or "").strip()
                if name and b.is_visible():
                    out[name] = bool(b.is_enabled())
            except Exception:
                continue
        return out

    def summary(self) -> dict[str, str]:
        """창 아래 요약 — {expiry: '…까지', count: '3회 제한'|'제한 없음'}."""
        t = self.texts()
        return {"expiry": next((x for x in t if x.endswith("까지")), ""),
                "count": next((x for x in reversed(t) if COUNT_SUMMARY_RE.fullmatch(x)), "")}

    # --- 다운로드 설정 ------------------------------------------------------
    def set_count(self, n: int) -> dict[str, Any]:
        """설정 아이콘 → 횟수 '제한' 라디오 → 그 안 숫자 칸 n → [완료] → 요약이 'n회 제한'인지 읽어 돌려준다."""
        out: dict[str, Any] = {"want": n}
        btn = self._by("setting", "Button")
        if btn is None:
            out["error"] = "설정 아이콘(DownloadSettingBtn) 없음"
            return out
        btn.invoke()
        try:
            rb = wait_until(lambda: self._by("count_custom", "RadioButton"), timeout=5.0, poll=0.2, description="다운로드 설정 칸")
        except TimeoutExpiredError:
            out["error"] = "다운로드 설정 칸이 안 열림"
            return out
        rb.select()
        box = next(iter(rb.descendants(control_type="Edit")), None)
        if box is None:
            out["error"] = "횟수 숫자 칸 없음"
            return out
        box.set_edit_text(str(n))
        out["typed"] = box.get_value()
        done = self._by("setting_done", "Button")
        if done is None:
            out["error"] = "[완료] 없음"
            return out
        done.invoke()
        want = f"{n:,}회 제한"
        try:
            wait_until(lambda: self.summary()["count"] == want or None, timeout=5.0, poll=0.2, description="요약 횟수 바뀜")
        except TimeoutExpiredError:
            pass
        out["shown"] = self.summary()["count"]
        out["ok"] = out["shown"] == want
        log.info("보안 문서링크 횟수: %s", out)
        return out

    def _open_settings(self) -> bool:
        if self._by("count_custom", "RadioButton") is not None:
            return True
        btn = self._by("setting", "Button")
        if btn is None:
            return False
        btn.invoke()
        try:
            wait_until(lambda: self._by("count_custom", "RadioButton"), timeout=5.0, poll=0.2, description="다운로드 설정 칸")
            return True
        except TimeoutExpiredError:
            return False

    def _date_box(self) -> Any:
        aid = _aid(self._loc, "expiry_date")
        for e in self.win.descendants(control_type="Edit"):
            try:
                if (str(e.element_info.automation_id or "") == aid and e.is_visible()
                        and e.parent().element_info.class_name == "DatePicker"):
                    return e
            except Exception:
                continue
        return None

    def set_expiry_date(self, day) -> dict[str, Any]:
        """유효기한 '직접입력' + 날짜 칸에 day → [완료]. 안내(창 안 글자·새 대화상자)·칸 값·요약을 남긴다.
        이전 날짜를 넣어 '현재 일시 이후로 설정' 안내가 뜨는지 볼 때 쓴다(팀 TC 85행). 안내 창은 [확인]으로 닫는다."""
        out: dict[str, Any] = {"want": day.isoformat(), "messages": []}
        if not self._open_settings():
            out["error"] = "다운로드 설정 칸이 안 열림"
            return out
        combo = next((c for c in self.win.descendants(control_type="ComboBox")
                      if c.is_visible() and str(c.element_info.automation_id or "") != _aid(self._loc, "approver")), None)
        if combo is not None:
            try:
                combo.select("직접입력")
                out["combo"] = combo.selected_text()
            except Exception as exc:
                out["combo_error"] = f"{type(exc).__name__}: {exc}"[:120]
        box = self._date_box()
        if box is None:
            out["error"] = "날짜 칸(DatePicker) 없음"
            return out
        if combo is None and not box.is_enabled():
            # ★ 11/09 153227 대외용 마법사: '직접입력' 콤보가 없고 날짜 칸이 꺼져 있었다 — 횟수 칸처럼 날짜 칸이 **라디오 안**에 있을 수 있어
            #   날짜 칸에서 위로 올라가며 처음 만나는 라디오를 고른다. 없으면 그 둘레 칸을 남긴다(다음에 어디를 누를지)
            out["expiry_radio"] = self._select_enclosing_radio(box)
            if not box.is_enabled():
                out["error"] = f"날짜 칸이 꺼져 있음 — {out['expiry_radio']}"
                out["settings_controls"] = self._settings_controls()
                return out
        out["box_before"] = box.get_value()
        tops0 = set(_visible_tops())
        texts0 = set(self.texts())
        try:
            box.set_edit_text(day.strftime("%Y-%m-%d"))
        except Exception as exc:
            out["type_error"] = f"{type(exc).__name__}: {exc}"[:120]
        done = self._by("setting_done", "Button")
        if done is not None:
            done.invoke()

        def seen():
            new = [h for h in _visible_tops() if h not in tops0]
            msgs = [" ".join(_win32_texts(h)) for h in new]
            inner = [t for t in self.texts() if t not in texts0 and any(k in t for k in ("이후", "이전", "과거", "지난"))]
            return (msgs + inner) or None
        try:
            out["messages"] = wait_until(seen, timeout=4.0, poll=0.2, description="이전 날짜 안내")
        except TimeoutExpiredError:
            pass
        for h in [h for h in _visible_tops() if h not in tops0]:   # 안내 대화상자 — [확인]
            out.setdefault("closed_popups", []).append(_click_ok(h))
        out["box_after"] = box.get_value() if box.is_visible() else "(칸 닫힘)"
        out["summary"] = self.summary()
        try:
            if self._by("count_custom", "RadioButton") is not None:   # 칸이 남아 있으면 접는다(값은 안 넣은 채)
                close = self._by("setting_close", "Button")
                if close is not None:
                    close.invoke()
        except Exception:
            pass
        log.info("보안 문서링크 이전 날짜: %s", out)
        return out

    def _select_enclosing_radio(self, box) -> dict[str, Any]:
        """box 의 조상 중 첫 라디오를 골라 box 가 켜지는지 {radio, selected, box_enabled} — 없으면 {radio: None}."""
        node = box
        for _ in range(6):
            try:
                node = node.parent()
            except Exception:
                node = None
            if node is None:
                break
            if node.element_info.control_type == "RadioButton":
                name = (node.window_text() or "").strip() or str(node.element_info.automation_id or "")
                try:
                    node.select()
                    wait_until(lambda: box.is_enabled() or None, timeout=3.0, poll=0.2, description="날짜 칸 켜짐")
                except Exception:
                    pass
                return {"radio": name[:40], "selected": _safe(node.is_selected), "box_enabled": _safe(box.is_enabled)}
        return {"radio": None}

    def _settings_controls(self) -> list[dict]:
        """다운로드 설정 칸 둘레의 보이는 라디오·콤보·체크·날짜 칸 {종류, 이름, aid, 켜짐, 선택} — 모양 측정용."""
        out = []
        for e in self.win.descendants():
            try:
                info = e.element_info
                if info.control_type in ("RadioButton", "ComboBox", "CheckBox", "Edit") and e.is_visible():
                    out.append({"type": info.control_type, "name": (info.name or "")[:30], "aid": str(info.automation_id or ""),
                                "class": info.class_name, "enabled": _safe(e.is_enabled),
                                "parent": (e.parent().element_info.class_name if e.parent() else "")})
            except Exception:
                continue
        return out[:30]

    # --- 받는 사람 유형 · 인증 · 결재방법(정책대로인지 볼 때, 10/28) -------
    def recipient_types(self) -> list[dict[str, Any]]:
        """1쪽 받는 사람 유형 라디오 [{label, selected, enabled}] — 라디오 이름이 비어 있어 **라디오 안 글자**로 이름을 붙인다."""
        out = []
        for rb in self.win.descendants(control_type="RadioButton"):
            try:
                if not rb.is_visible():
                    continue
                texts = [(t.window_text() or "").strip() for t in rb.descendants(control_type="Text") if (t.window_text() or "").strip()]
                if not texts or (rb.window_text() or "").strip() in ("선결재", "후결재", "제한 없음"):
                    continue
                out.append({"label": texts[0], "texts": texts[:3], "selected": bool(rb.is_selected()), "enabled": bool(rb.is_enabled())})
            except Exception:
                continue
        return out

    def select_recipient(self, label: str) -> bool:
        """받는 사람 유형을 label(예 '계열사직원')로 고른다 → 골라졌는지."""
        for rb in self.win.descendants(control_type="RadioButton"):
            try:
                texts = [(t.window_text() or "").strip() for t in rb.descendants(control_type="Text")]
                if rb.is_visible() and texts and texts[0] == label:
                    if not rb.is_selected():
                        before = self.summary()
                        rb.select()
                        try:
                            wait_until(lambda: self.summary() != before or None, timeout=3.0, poll=0.2, description="유형 바꾼 뒤 요약")
                        except TimeoutExpiredError:
                            pass
                    return bool(rb.is_selected())
            except Exception:
                continue
        return False

    def back_to_start(self, *, limit: int = 6) -> int:
        """[뒤로]를 눌러 1쪽(받는 사람 유형)까지 — 누른 횟수."""
        n = 0
        for _ in range(limit):
            back = self._by("back", "Button")
            if back is None or not back.is_enabled():
                break
            before = self.texts()
            back.invoke()
            n += 1
            try:
                wait_until(lambda: (self.texts() != before) or None, timeout=5.0, poll=0.2, description="앞 쪽")
            except TimeoutExpiredError:
                break
        return n

    def auth_state(self) -> dict[str, dict]:
        """인증 쪽 체크 칸 {agent|otp|pwd: {on, enabled}} — 정책 '필수'는 켜져 있고 못 바꿈, '옵션'은 바꿀 수 있음(으로 보인다)."""
        out = {}
        for key in ("agent", "otp", "pwd"):
            cb = self._by(f"cert_{key}", "CheckBox", visible=False)
            if cb is None:
                out[key] = {"missing": True}
                continue
            try:
                out[key] = {"on": bool(cb.get_toggle_state()), "enabled": bool(cb.is_enabled()), "visible": bool(cb.is_visible())}
            except Exception as exc:
                out[key] = {"error": type(exc).__name__}
        return out

    #: 인증 쪽 방식 제목(10/28 실측 글자) — '필수' 표시는 그 제목과 다음 제목 사이에 나온다
    AUTH_TITLES = {"agent": "문서중앙화 에이전트 로그인", "otp": "이메일 OTP 인증", "pwd": "패스워드 인증"}

    def auth_required_marks(self) -> dict[str, bool | None]:
        """인증 쪽에서 방식마다 '필수' 표시가 붙었나 {agent|otp|pwd: True/False, 제목을 못 찾으면 None}.
        ★ 10/28 사용자: 필수인지는 **정책이 정한다** — 창은 그걸 '필수' 표시로 보여 준다(체크 칸을 끌 수 있느냐로 보지 않는다).
          보이는 글자 순서(제목 → 설명 → '필수')로 제목마다 다음 제목 전까지에 '필수'가 있는지 본다."""
        t = self.texts()
        pos = {k: next((i for i, x in enumerate(t) if x == title), None) for k, title in self.AUTH_TITLES.items()}
        starts = sorted(i for i in pos.values() if i is not None)
        out: dict[str, bool | None] = {}
        for k, i in pos.items():
            if i is None:
                out[k] = None
                continue
            end = next((j for j in starts if j > i), len(t))
            out[k] = "필수" in t[i + 1:end]
        return out

    def set_otp_email(self, email: str) -> dict[str, Any]:
        """인증 쪽 이메일 OTP 받는 사람 주소 칸에 email(외부DRM v2 마법사와 같은 방식 — 값 넣기). 넣은 뒤 칸 값·쪽 글자.
        ★ 10/28 140641 계열사직원: 이메일 OTP 필수라 '받는 사람의 이메일 주소를 입력해주세요.'로 [다음]이 안 넘어갔다."""
        box = self._by("otp_email", "Edit")
        if box is None:
            return {"error": "이메일 칸(autoTextBox) 없음", "texts": self.texts()[:15]}
        try:
            box.set_focus()
            box.set_edit_text(email)
            return {"value": box.get_value(), "ok": box.get_value() == email}
        except Exception as exc:
            return {"error": f"{type(exc).__name__}: {exc}"[:120]}

    def set_password(self, pw: str) -> dict[str, Any]:
        """인증 쪽 '패스워드 인증'을 켜고 암호 칸(mainPwdBox)에 pw — 넣는 방법·실패를 남긴다(11/17 처음 씀).
        ★ 11/17 125735: 이 칸은 PasswordBox 라 set_edit_text 뒤 get_value 가 COMError — 넣기·읽기 중 어디서 났는지 몰랐다 →
          넣기만 하고(ValuePattern → 안 되면 칸에 초점 + 키보드), **읽어 확인하지 않는다**(UIA 가 값을 안 줌). 설정됐는지는
          받는 쪽 다운로드 페이지가 암호를 묻는지로 본다(test_link_limits_effect x-password). pw 는 키보드로도 넣을 수 있게 영문·숫자만."""
        from ..settle import toggle_to
        out: dict[str, Any] = {}
        cb = self._by("cert_pwd", "CheckBox", visible=False)
        if cb is None:
            return {"error": "패스워드 인증 체크 칸 없음", "texts": self.texts()[:15]}
        try:
            out.update(was_on=bool(cb.get_toggle_state()), enabled=bool(cb.is_enabled()))
        except Exception as exc:
            return {"error": f"체크 칸 상태 못 읽음: {type(exc).__name__}"}
        if not out["was_on"]:
            if not out["enabled"]:
                return {**out, "error": "패스워드 인증을 켤 수 없음(정책이 막음)"}
            out["on"] = toggle_to(cb, True)
        try:
            box = wait_until(lambda: self._by("pwd_box", "Edit"), timeout=3.0, poll=0.2, description="암호 칸(mainPwdBox)")
        except TimeoutExpiredError:
            return {**out, "error": "암호 칸(mainPwdBox)이 안 보임", "texts": self.texts()[:15]}
        try:
            box.set_edit_text(pw)
            out["set_by"] = "value_pattern"
        except Exception as exc:
            out["value_error"] = f"{type(exc).__name__}: {exc}"[:120]
        if "set_by" not in out:
            try:
                box.set_focus()
                box.type_keys(pw, with_spaces=False, set_foreground=False)
                out["set_by"] = "keyboard"
            except Exception as exc:
                out["keyboard_error"] = f"{type(exc).__name__}: {exc}"[:120]
        out["ok"] = "set_by" in out
        log.info("마법사 다운로드 암호 넣기: %s", {k: v for k, v in out.items() if k != "texts"})
        return out

    def approve_methods(self) -> dict[str, dict]:
        """결재 쪽 결재방법 라디오 {선결재|후결재: {visible, selected, enabled}}."""
        out = {}
        for rb in self.win.descendants(control_type="RadioButton"):
            try:
                name = (rb.window_text() or "").strip()
                if name in ("선결재", "후결재"):
                    out[name] = {"visible": bool(rb.is_visible()), "selected": bool(rb.is_selected()), "enabled": bool(rb.is_enabled())}
            except Exception:
                continue
        return out

    def ensure_approve_method(self, prefer: str = "선결재") -> dict[str, Any] | None:
        """결재 쪽에 선결재·후결재가 **둘 다** 보이고 아무것도 안 골라졌으면 prefer 를 고른다 → 기록(아무 일 없으면 None).
        ★ 11/13 팀원 실행(125710 test_doclink_plain): 결재 쪽에 둘 다 있고 [결재 신청]·[복사] 단추가 없어 접수를 못 했다 —
        고르기 전엔 마지막 단추가 안 나오는 것으로 보임(라디오 상태는 그때 기록이 없어 이 기록으로 확인). 우리 서버는 선결재 하나뿐이었다."""
        methods = self.approve_methods()
        shown = {k: v for k, v in methods.items() if v.get("visible")}
        if len(shown) < 2 or any(v.get("selected") for v in shown.values()):
            return None
        out: dict[str, Any] = {"before": methods, "picked": prefer}
        for rb in self.win.descendants(control_type="RadioButton"):
            try:
                if (rb.window_text() or "").strip() == prefer and rb.is_visible() and rb.is_enabled():
                    rb.select()
                    break
            except Exception as exc:
                out["error"] = f"{type(exc).__name__}: {exc}"[:120]
        try:
            wait_until(lambda: self._by("send", "Button") is not None or None, timeout=3.0, poll=0.2,
                       description="결재방법 고른 뒤 마지막 단추")
        except TimeoutExpiredError:
            pass
        out["after"] = self.approve_methods()
        out["send_shown"] = self._by("send", "Button") is not None
        log.info("결재방법 둘 다 안 골라져 있어 %r 고름 → 마지막 단추 %s", prefer, "보임" if out["send_shown"] else "여전히 없음")
        return out

    def _wait_page_change(self, before: list[str], timeout: float = 8.0) -> None:
        """[다음] 뒤 쪽이 바뀔 때까지. 안 바뀌면 **왜 멈췄는지**를 담아 RuntimeError(11/19).
        ★ 11/13·11/19 test_doclink_grade: '다음 쪽 대기 시간 초과(8.0s)'만 남아 어느 쪽에서 무엇 때문에 멈췄는지 몰랐다
          (끝난 뒤 창은 닫혀 사진에도 없음) → 그 쪽 글자 · 빨간 입력 검사 글자 · 인증 필수 표시·체크 상태 · 떠 있는 안내 창."""
        try:
            wait_until(lambda: (self.texts() != before) or None, timeout=timeout, poll=0.2, description="다음 쪽")
            return
        except TimeoutExpiredError:
            pass
        why: dict[str, Any] = {"page": before[:25]}
        for key, fn in (("invalid", self.invalid_marks), ("auth_required", self.auth_required_marks),
                        ("auth_state", self.auth_state), ("approve_methods", self.approve_methods),
                        ("notices", lambda: [n.get("texts", n) for n in self.blocking_notices()])):
            try:
                why[key] = fn()
            except Exception as exc:   # noqa: BLE001 - 진단
                why[key] = f"못 읽음 {type(exc).__name__}"
        log.warning("[다음] 뒤 쪽이 안 바뀜 — %s", why)
        raise RuntimeError(f"[다음]을 눌러도 {timeout:.0f}초 안에 쪽이 안 바뀜 — {why}")

    def next_page(self) -> list[str]:
        """[다음] 한 번 → 그 쪽 글자. 없거나 꺼졌으면 RuntimeError."""
        nxt = self._by("next", "Button")
        if nxt is None or not nxt.is_enabled():
            raise RuntimeError(f"[다음]이 없거나 꺼짐 — 지금 쪽 {self.texts()[:12]}")
        before = self.texts()
        nxt.invoke()
        self._wait_page_change(before)
        return self.texts()[:25]

    # --- 쪽 넘기기 · 결재 · 복사 -------------------------------------------
    def to_send_page(self, *, limit: int = 6) -> list[list[str]]:
        """[복사](SendBtn)가 보일 때까지 [다음]. 쪽마다 글자를 남긴다. 복사는 누르지 않는다."""
        pages = []
        for _ in range(limit):
            if self._by("send", "Button") is not None:
                return pages
            picked = self.ensure_approve_method()   # 결재방법 둘 다·안 골라짐(11/13 팀원)
            if picked is not None:
                pages.append([f"결재방법 고름: {picked}"[:200]])
                if picked.get("send_shown"):
                    return pages
            nxt = self._by("next", "Button")
            if nxt is None or not nxt.is_enabled():
                raise RuntimeError(f"[다음]이 없거나 꺼짐 — 지금 쪽 {self.texts()[:12]}")
            before = self.texts()
            nxt.invoke()
            self._wait_page_change(before)
            pages.append(self.texts()[:20])
        raise RuntimeError(f"{limit}쪽을 넘겨도 [복사]가 안 보임")

    #: 링크메일 마법사의 메일 쪽 글자(11/03 085104 실측 — '내부직원에게\r\n보낼 메일을 작성합니다.' · 받는사람 · 제목 · 내용, 모두 필수)
    MAIL_PAGE = "보낼 메일을 작성합니다"

    def is_mail_page(self) -> bool:
        return any(self.MAIL_PAGE in t for t in self.texts())

    def fill_mail(self, recipient: str, title: str, body: str) -> dict[str, Any]:
        """메일 쪽의 보이는 입력 칸에 **위에서부터** 받는사람·제목·내용을 넣는다(칸 이름이 없어 순서로 — 화면 글자 순서와 같다,
        11/03 실측). 넣은 뒤 칸 값과 남은 '입력해주세요' 글자를 돌려준다."""
        edits = []
        for e in self.win.descendants(control_type="Edit"):
            try:
                if e.is_visible():
                    r = e.rectangle()
                    edits.append((r.top, r.left, e))
            except Exception:
                continue
        edits.sort(key=lambda x: (x[0], x[1]))
        out: dict[str, Any] = {"edits": len(edits)}
        for (_, _, e), (key, text) in zip(edits, (("recipient", recipient), ("title", title), ("body", body))):
            try:
                e.set_focus()
                e.set_edit_text(text)
                out[key] = e.get_value()
            except Exception as exc:
                out[key] = f"오류 {type(exc).__name__}"
        out["still_required"] = [t for t in self.texts() if "입력해주세요" in t]
        return out

    def _approver_combo(self) -> Any:
        return self._by("approver", "ComboBox")

    def approver_items(self) -> list[dict]:
        """승인권자 항목 [{text, selected}] — 항목 이름은 모델 클래스명이라 **항목 안 글자**(10/28 실측). 펼쳤다 접는다."""
        combo = self._approver_combo()
        if combo is None:
            return []
        out = []
        try:
            combo.expand()
            for it in combo.descendants(control_type="ListItem"):
                texts = [(t.window_text() or "").strip() for t in it.descendants(control_type="Text") if (t.window_text() or "").strip()]
                try:
                    sel = bool(it.is_selected())
                except Exception:
                    sel = None
                out.append({"text": " ".join(texts), "selected": sel})
        finally:
            try:
                combo.collapse()
            except Exception:
                pass
        return out

    def select_approver(self, index: int) -> dict[str, Any]:
        """index 번째 승인권자를 고른다(SelectionItem) → 고른 뒤 항목을 다시 읽어 그 줄이 선택됐는지."""
        combo = self._approver_combo()
        if combo is None:
            return {"error": "승인권자 콤보 없음"}
        try:
            combo.expand()
            items = list(combo.descendants(control_type="ListItem"))
            items[index].select()
        except Exception as exc:
            return {"error": f"{type(exc).__name__}: {exc}"[:120]}
        finally:
            try:
                combo.collapse()
            except Exception:
                pass
        now = self.approver_items()
        return {"items": now, "ok": 0 <= index < len(now) and bool(now[index].get("selected"))}

    def approver_text(self) -> str:
        combo = self._by("approver", "ComboBox")
        if combo is None:
            return ""
        return " ".join((t.window_text() or "").strip() for t in combo.descendants(control_type="Text")
                        if (t.window_text() or "").strip())[:80]

    def set_reason(self, text: str) -> str:
        box = self._by("reason", "Edit")
        if box is None:
            return ""
        box.set_edit_text(text)
        return box.get_value()

    def send(self, *, timeout: float = 30.0) -> dict[str, Any]:
        """**[복사] — 되돌릴 수 없다**(링크·결재가 생김). 누른 뒤 '생성 중'이 지나 창이 닫히거나 결과 쪽이 될 때까지.
        {status: submitted|blocked|failed|open, texts, buttons}. blocked = 안내 대화상자가 뜨거나(글자를 남기고 [확인]) 창 안에 입력 검사 글자(inline). 결과 쪽 모양은 처음 보는 것 — 글자·단추를 남긴다."""
        btn = self._by("send", "Button")
        if btn is None or not btn.is_enabled():
            return {"status": "open", "error": "[복사]가 없거나 꺼짐", "texts": self.texts()[:20]}
        tops0 = set(_visible_tops())
        invalid0 = set(self.invalid_marks())
        btn.invoke()
        log.info("보안 문서링크 [복사] 누름 — 결과 기다림")

        def settled():
            new = [h for h in _visible_tops() if h not in tops0]   # 막힘 안내 대화상자(승인권자 없음 등)
            if new:
                return {"status": "blocked", "popup": [" ".join(_win32_texts(h)) for h in new], "popup_closed": [_click_ok(h) for h in new]}
            # ★ 10/28 사용자 캡처: 승인권자를 비우고 [복사] → 안내 창이 아니라 **창 안 글자** '필수 입력 항목입니다.'(칸 빨간 테두리)
            #   11:13 실행: 그 글자가 '보이는 글자'(texts) 에 안 잡혔다 → 숨은 것까지 모든 요소 이름·도움말에서 찾는다(invalid_marks)
            inline = [t for t in self.invalid_marks() if t not in invalid0]
            if inline:
                return {"status": "blocked", "inline": inline}
            try:
                if not self.win.is_visible():
                    return {"status": "submitted", "closed": True}
            except Exception:
                return {"status": "submitted", "closed": True}
            t = self.texts()
            if any(b in x for x in t for b in BUSY_TEXTS):
                return None
            retry = self._by("retry", "Button")
            if retry is not None and retry.is_enabled():
                return {"status": "failed"}
            if self._by("send", "Button") is None:   # 결재 쪽을 벗어났다 = 결과 쪽
                return {"status": "submitted", "closed": False}
            return None
        try:
            res = wait_until(settled, timeout=timeout, poll=0.3, description="보안 문서링크 생성 결과")
        except TimeoutExpiredError:
            res = {"status": "open", "error": f"{timeout:.0f}초 안에 결과가 안 나옴"}
        if not res.get("closed"):
            res["texts"], res["buttons"] = self.texts()[:25], self.buttons()
        if res.get("status") == "open":   # 막힘 글자를 못 찾았을 때 — 승인권자 칸 둘레를 남긴다(다음에 어디서 읽을지)
            res["approver_area"] = self._approver_area()
        log.info("보안 문서링크 결과: %s", res)
        return res

    def invalid_marks(self) -> list[str]:
        """입력 검사 글자 — **숨은 것 포함** 모든 요소의 이름·도움말(HelpText)·상태(ItemStatus) 중 INVALID_RE 에 맞는 것."""
        out = []
        for e in self.win.descendants():
            try:
                info = e.element_info
                for v in (info.name, getattr(info, "help_text", ""), _prop(e, "CurrentItemStatus"), _prop(e, "CurrentHelpText")):
                    v = (v or "").strip()
                    if v and INVALID_RE.search(v) and v not in out:
                        out.append(v[:80])
            except Exception:
                continue
        return out

    def _approver_area(self) -> list[dict]:
        """승인권자 콤보와 그 부모 아래 요소(종류·이름·aid·보임·도움말·상태) — 막힘 글자가 어디 있는지 찾으려고."""
        combo = self._approver_combo()
        if combo is None:
            return []
        out = []
        try:
            for e in [combo, *combo.parent().descendants()][:60]:
                info = e.element_info
                out.append({"type": info.control_type, "name": (info.name or "")[:60], "aid": str(info.automation_id or ""),
                            "visible": _safe(e.is_visible), "help": _prop(e, "CurrentHelpText"), "status": _prop(e, "CurrentItemStatus")})
        except Exception as exc:
            out.append({"error": type(exc).__name__})
        return out

    def close(self) -> str:
        """보이는 [확인]·[닫기]·[취소] 순 → 제목줄. 닫혔는지 확인. 쓴 방법('' = 못 닫음)."""
        try:
            if not self.win.is_visible():
                return "이미 닫힘"
        except Exception:
            return "이미 닫힘"
        for want in ("확인", "닫기", "취소"):
            for b in self.win.descendants(control_type="Button"):
                try:
                    name = (b.window_text() or "").strip()
                    if name.startswith(want) and b.is_visible() and b.is_enabled():
                        b.invoke()
                        if wait_window_gone(self.win, 5.0, description="보안 문서링크 창 닫힘"):
                            return f"단추 {name}"
                except Exception:
                    continue
        try:
            self.win.iface_window.Close()
        except Exception:
            pass
        return "제목줄" if wait_window_gone(self.win, 5.0, description="보안 문서링크 창 닫힘") else ""
