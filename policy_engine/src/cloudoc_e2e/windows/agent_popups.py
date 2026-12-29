"""ClouDoc 에이전트 안내 팝업([확인] 하나뿐인 #32770 창)을 **win32 만으로** 찾고 닫는다 (11/18).

★ 11/17 165222 전체 실행: 문서링크 테스트가 실패한 순간 에이전트 안내 'NETIDQA — 백업 대상 보안디스크가 존재하지 않습니다.
  관리자에게 문의하여 주시기 바랍니다.' 가 떠 있었고, 뒷정리(cloudoc 픽스처) 뒤로 기록 없이 15시간 멈췄다. 뒷정리는 이 팝업을
  안 닫았다. → 뒷정리 맨 앞(증적을 남긴 뒤)에서 닫고, 멈춤 감시(core/hang_watch)도 다른 스레드에서 이걸로 닫는다.

UIA 를 안 쓰는 이유: 주 스레드가 그 프로세스 UIA 호출에 묶여 있을 때 다른 스레드에서 UIA 를 또 부르면 같이 묶일 수 있다.
그래서 EnumWindows·GetWindowText 로 찾고 [확인] 에 BM_CLICK 을 **PostMessage**(안 기다림)로 보낸다.
닫는 순서(CLAUDE.md): 버튼 → 제목줄 닫기(WM_CLOSE). ESC 는 안 보낸다. 닫혔는지 핸들로 확인한다.

고르는 조건 — 다른 프로그램의 [확인] 은 안 누른다:
  · 창 종류 #32770(표준 대화상자) · 보이는 최상위 창
  · 그 창 프로세스 실행 파일 이름이 'Plus'·'np' 로 시작(PlusDrive·PlusXprt·PlusFltCon·npBackup — ClouDoc 프로세스들)
  · 단추가 '확인' 하나뿐(예/아니요·취소가 있는 묻는 창은 답을 고르는 것이라 건드리지 않음)
"""
from __future__ import annotations

import ctypes
import logging
import os
from ctypes import wintypes
from typing import Any

from ..core.errors import TimeoutExpiredError
from ..core.waits import wait_until

log = logging.getLogger("cloudoc.agent_popups")

_BM_CLICK = 0x00F5
_WM_CLOSE = 0x0010
#: 이 이름으로 시작하는 프로세스의 창만 — ClouDoc 에이전트(PlusDrive.exe 등)·np 계열(npBackup·npSafeDeleteSvc)
#: ★ 11/18 VM 실측(scripts/dump_dialogs.py): '백업 대상 보안디스크가 존재하지 않습니다' 팝업 주인은 **npBackup.exe** — 'plus' 만 봐서 못 닫았다
AGENT_EXE_PREFIX = ("plus", "np")
_OK_WORDS = ("확인", "ok")


def _user32() -> Any:
    return ctypes.windll.user32


def _text(h: int) -> str:
    u = _user32()
    n = u.GetWindowTextLengthW(h)
    buf = ctypes.create_unicode_buffer(n + 1)
    u.GetWindowTextW(h, buf, n + 1)
    return buf.value


def _class(h: int) -> str:
    buf = ctypes.create_unicode_buffer(256)
    _user32().GetClassNameW(h, buf, 256)
    return buf.value


def _exe(h: int) -> str:
    pid = wintypes.DWORD()
    _user32().GetWindowThreadProcessId(h, ctypes.byref(pid))
    k = ctypes.windll.kernel32
    proc = k.OpenProcess(0x1000, False, pid.value)   # PROCESS_QUERY_LIMITED_INFORMATION
    if not proc:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(1024)
        size = wintypes.DWORD(1024)
        if k.QueryFullProcessImageNameW(proc, 0, buf, ctypes.byref(size)):
            return os.path.basename(buf.value)
        return ""
    finally:
        k.CloseHandle(proc)


def _children(h: int) -> list[int]:
    out: list[int] = []
    cb = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)(lambda c, _l: out.append(int(c)) or True)
    _user32().EnumChildWindows(h, cb, 0)
    return out


def _tops() -> list[int]:
    out: list[int] = []
    cb = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)(lambda h, _l: out.append(int(h)) or True)
    _user32().EnumWindows(cb, 0)
    return out


def _clean(s: str) -> str:
    return s.replace("&", "").strip()


def visible_dialogs() -> list[dict]:
    """보이는 #32770 창 전부(제목·실행 파일) — 멈춤 기록용. 걸러 내는 조건(Plus*·[확인] 하나)이 맞았는지 나중에 보려고(11/18)."""
    u = _user32()
    out = []
    for h in _tops():
        try:
            if u.IsWindowVisible(h) and _class(h) == "#32770":
                out.append({"title": _text(h)[:60], "exe": _exe(h)})
        except Exception:   # noqa: BLE001
            continue
    return out


def info_popups() -> list[dict]:
    """떠 있는 에이전트 안내 팝업들 — {hwnd, ok, title, text, exe}. 못 읽은 창은 건너뛴다."""
    u = _user32()
    found: list[dict] = []
    for h in _tops():
        try:
            if not u.IsWindowVisible(h) or _class(h) != "#32770":
                continue
            exe = _exe(h)
            if not exe.lower().startswith(AGENT_EXE_PREFIX):
                continue
            buttons, texts = [], []
            for c in _children(h):
                cls = _class(c)
                t = _clean(_text(c))
                if cls == "Button" and u.IsWindowVisible(c) and t:
                    buttons.append((c, t))
                elif cls == "Static" and t:
                    texts.append(t)
            if len(buttons) != 1 or not buttons[0][1].lower().startswith(_OK_WORDS):
                continue   # 묻는 창(예/아니요·취소)은 안 건드림
            found.append({"hwnd": h, "ok": buttons[0][0], "title": _text(h), "text": " ".join(texts)[:200], "exe": exe})
        except Exception:   # noqa: BLE001 - 그 사이 닫힌 창
            continue
    return found


def close_info_popups(why: str, *, wait_s: float = 3.0) -> list[dict]:
    """안내 팝업을 [확인](BM_CLICK) → 안 닫히면 제목줄 닫기(WM_CLOSE)로 닫는다. 닫은(시도한) 것마다 {title, text, exe, how, closed}."""
    u = _user32()
    done: list[dict] = []
    for p in info_popups():
        h = p["hwnd"]
        rec = {k: p[k] for k in ("title", "text", "exe")}
        u.PostMessageW(p["ok"], _BM_CLICK, 0, 0)
        rec["how"] = "확인"
        gone = _gone(h, wait_s)
        if not gone:
            u.PostMessageW(h, _WM_CLOSE, 0, 0)
            rec["how"] = "확인 → 제목줄 닫기"
            gone = _gone(h, wait_s)
        rec["closed"] = gone
        (log.info if gone else log.warning)("[%s] 에이전트 안내 팝업 닫음(%s): %s · %s · %s", why, rec["how"],
                                            rec["title"], rec["text"][:100], "닫힘" if gone else "안 닫힘")
        done.append(rec)
    return done


def _gone(h: int, wait_s: float) -> bool:
    u = _user32()
    try:
        wait_until(lambda: (not u.IsWindow(h) or not u.IsWindowVisible(h)) or None, timeout=wait_s, poll=0.2,
                   description="안내 팝업 닫힘")
        return True
    except TimeoutExpiredError:
        return False


#: 에이전트 '2단계 인증' 창 제목 — 12/04 200.5 실행에서 다시 로그인할 때 처음 뜸('서버에 알 수 없는 오류(Server Connecting Error)').
#: CLAUDE.md: OTP 등 2단계 인증이 생기면 자동 로그인을 멈추고 사람에게 넘긴다 → 보면 기록만 하고 **닫지 않는다**(사람이 코드를 넣거나 확인).
TWO_FACTOR_TITLE = "2단계 인증"
TWO_FACTOR_STOP = ("에이전트 로그인에 '2단계 인증' 창이 떴습니다 — 자동 로그인을 멈춥니다. 서버에 2단계 인증이 켜졌는지 확인하고 "
                   "사람이 로그인해 주세요")


def two_factor_windows() -> list[dict]:
    """떠 있는 에이전트 '2단계 인증' 창 — [{title, cls, exe, texts, buttons}]. 창 종류는 가리지 않는다(#32770 인지 WPF 인지 아직 실측 전 —
    12/04 화면은 둥근 [확인(O)] 단추). 안 닫는다. win32 로만 읽는다(UIA 에 안 잡힐 수 있고 다른 스레드에서도 부를 수 있게)."""
    u = _user32()
    found: list[dict] = []
    for h in _tops():
        try:
            if not u.IsWindowVisible(h) or TWO_FACTOR_TITLE not in _text(h):
                continue
            exe = _exe(h)
            if exe and not exe.lower().startswith(AGENT_EXE_PREFIX):
                continue   # 다른 프로그램의 같은 제목 창은 안 봄(못 읽은 exe 는 놓치지 않게 포함)
            texts, buttons = [], []
            for c in _children(h):
                t = _clean(_text(c))
                if not t:
                    continue
                (buttons if _class(c) == "Button" else texts).append(t)
            found.append({"title": _text(h), "cls": _class(h), "exe": exe, "texts": texts[:8], "buttons": buttons[:6]})
        except Exception:   # noqa: BLE001 - 그 사이 닫힌 창
            continue
    return found


def two_factor_reason(wins: list[dict]) -> str:
    """사람에게 보일 이유 — 창 문구까지(비밀번호·코드는 읽지 않는다: Static·Button 글자만)."""
    said = " / ".join(" ".join(w.get("texts") or []) for w in wins).strip()
    return f"{TWO_FACTOR_STOP}{f' — 창 문구: {said[:160]}' if said else ''}"


#: 로그인할 때마다 뜨는 안내(시험과 상관없음) — 이것만 골라 닫는다. 다른 안내(서비스 실행 안내 등)는 테스트가 보는 대상이라 안 건드림
AFTER_LOGIN_NOISE = ("백업 대상 보안디스크가 존재하지 않습니다",)


def close_after_login_noise(why: str, *, appear_s: float = 20.0, also=None) -> list[dict]:
    """에이전트 로그인 직후 뜨는 '백업 대상 보안디스크가 존재하지 않습니다' 팝업을 **뜨기를 기다렸다가** 닫는다(11/19).
    ★ 11/19 사용자: 에이전트를 껐다 켜는 테스트마다 이 팝업이 떠 있는 채로 남았다 — 닫기는 테스트 뒷정리(conftest)와
      멈춤 감시에만 있었고, 다시 로그인한 그 자리(테스트 중간)엔 없었다. 계정에 따라 안 뜰 수 있어 appear_s 초까지만 보고,
      뜨면 그 순간 닫고 끝낸다(안 뜨면 [] — 실패 아님)."""
    from ..core.errors import TimeoutExpiredError
    from ..core.waits import wait_until

    def noise() -> list[dict] | None:
        if also is not None:
            # ★ 12/09: 이 20초 동안 **다른 안내도 같이 본다** — 11/19 이 대기를 넣은 뒤 '서비스 실행 안내'(접속 후 10초쯤 떴다가
            #   몇 초 만에 사라지는 Windows 알림)를 테스트가 20초 뒤에야 보기 시작해 늘 놓쳤다(11/16 까지 통과, 그 뒤 늘 Fail)
            try:
                also()
            except Exception:   # noqa: BLE001 - 보는 쪽 오류가 이 대기를 깨지 않게
                pass
        hit = [p for p in info_popups() if any(n in p["text"] for n in AFTER_LOGIN_NOISE)]
        return hit or None
    try:
        wait_until(noise, timeout=appear_s, poll=0.5, description="로그인 뒤 '백업 대상 보안디스크' 안내")
    except TimeoutExpiredError:
        return []
    done: list[dict] = []
    u = _user32()
    for p in noise() or []:
        rec = {k: p[k] for k in ("title", "text", "exe")}
        u.PostMessageW(p["ok"], _BM_CLICK, 0, 0)   # SendMessage 는 모달이면 막힐 수 있다 — 기존 닫기와 같이 Post
        try:
            wait_until(lambda h=p["hwnd"]: not u.IsWindow(h) or not u.IsWindowVisible(h), timeout=3.0, poll=0.2,
                       description="안내 닫힘")
            rec["closed"] = True
        except TimeoutExpiredError:
            u.PostMessageW(p["hwnd"], _WM_CLOSE, 0, 0)
            try:
                wait_until(lambda h=p["hwnd"]: not u.IsWindow(h) or not u.IsWindowVisible(h), timeout=3.0, poll=0.2,
                           description="안내 닫힘(제목줄)")
                rec["closed"] = True
            except TimeoutExpiredError:
                rec["closed"] = False
        done.append(rec)
    if done:
        log.info("[%s] 로그인 뒤 안내 닫음: %s", why, done)
    return done
