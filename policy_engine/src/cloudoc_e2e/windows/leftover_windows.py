"""테스트가 남긴 신청·링크 창을 찾아 닫는다(10/19 링크 창 → 11/24 신청 창까지).

★ 11/24: 11/23 전체 실행(174012)에서 승인권자 유형 매트릭스가 외부DRM 신청 창 9개를 남겼고(OTP 단계에서 멈춘 채), 그 뒤 반출
  신청마다 에이전트가 '현재 진행 중인 작업이 있습니다'(제목 '반출 신청' #32770)로 거절 — 그 안내 창도 안 닫혀 5개 더 쌓였다.
  테스트 뒷정리는 링크 창 제목만 봐서 이 창들을 지나쳤다. 그래서 링크 창 규칙에 신청 창 제목(정확히 같은 것만)을 더해
  테스트 앞·뒤와 반출 신청이 거절된 순간에 같은 함수로 닫는다.
닫기 순서(CLAUDE.md): 버튼(취소·닫기·확인) invoke → 제목줄 닫기 → 닫혔는지 확인. 보내기·신청·다음은 절대 안 누른다.
"""
from __future__ import annotations

from typing import Any

from ..core.logging_setup import get_logger

log = get_logger("leftover_windows")

#: 링크 창 제목 — '문서링크 복사'·'대외용 웹링크 복사'처럼 **그 이름으로 시작**한다
LINK_TITLES = ("웹링크 복사", "링크메일", "문서링크", "링크 공유")
#: 신청 창 제목 — **정확히 같은 것만**(11/23 174012 실측: 외부DRM 마법사 'Window' · 반출 신청·'진행 중' 안내 '#32770')
REQUEST_TITLES = ("외부DRM 반출 신청", "반출 신청",
                  "문서 보안등급 변경 신청", "문서 보존 기한 변경 신청")   # 11/30: 늦게 뜬 변경 신청 창도(Win10·200.5)
#: 제목이 맞아도 **절대 안 닫는** 창 — 명령 프롬프트·터미널(11/12 실행 중인 pytest 창을 닫음)·브라우저(11/03 Edge)
NEVER_CLOSE_CLASSES = frozenset({"ConsoleWindowClass", "CASCADIA_HOSTING_WINDOW_CLASS", "PseudoConsoleWindow",
                                 "Chrome_WidgetWin_1", "MozillaWindowClass"})
#: 누르는 버튼 — 앞에서부터. 신청·보내기·다음·예는 없다(안 누른다)
SAFE_BUTTONS = ("취소", "닫기", "확인", "OK", "Cancel", "Close")


def is_leftover_title(title: str) -> bool:
    t = (title or "").strip()
    if t in REQUEST_TITLES:
        return True
    return any(t.startswith(h) or t.startswith(f"대외용 {h}") or t.startswith(f"보안 {h}") for h in LINK_TITLES)


def _windows(extra_roots: tuple[Any, ...]) -> list[Any]:
    from pywinauto import Desktop
    out: list[Any] = []
    try:
        out += list(Desktop(backend="uia").windows())
    except Exception as exc:   # noqa: BLE001
        log.debug("최상위 창 조회 실패: %s", exc)
    for root in extra_roots:   # 링크 창은 탐색기 밑(소유 창)에 붙어 최상위 목록에 안 보인다(10/19 사용자 목격)
        try:
            out += list(root.descendants(control_type="Window"))
        except Exception as exc:   # noqa: BLE001
            log.debug("탐색기 밑 창 조회 실패: %s", exc)
    return out


def _close_one(win: Any) -> str:
    """버튼 → 제목줄 → 닫혔나. 돌려주는 값: 'button'·'titlebar'·'' (못 닫음)."""
    from .settle import wait_window_gone
    try:
        btns = [b for b in win.descendants(control_type="Button")]
    except Exception:   # noqa: BLE001
        btns = []
    for word in SAFE_BUTTONS:
        btn = next((b for b in btns if (b.window_text() or "").strip().startswith(word)), None)
        if btn is None:
            continue
        try:
            btn.invoke()
        except Exception as exc:   # noqa: BLE001
            log.debug("남은 창 버튼(%s) 실패: %s", word, exc)
            break
        if wait_window_gone(win, 5.0, description="남은 창 닫힘"):
            return "button"
        break
    try:
        win.iface_window.Close()
    except Exception as exc:   # noqa: BLE001
        log.debug("남은 창 제목줄 닫기 실패: %s", exc)
        return ""
    return "titlebar" if wait_window_gone(win, 3.0, description="남은 창 닫힘(제목줄)") else ""


def close_leftover_windows(extra_roots: tuple[Any, ...] = (), *, why: str = "") -> list[dict]:
    """남은 신청·링크 창을 닫는다 → [{title, class, how}] (how='' 면 못 닫음). 아무 일 없으면 []."""
    done: list[dict] = []
    seen: set = set()
    for win in _windows(extra_roots):
        try:
            title = win.window_text() or ""
            cls = win.element_info.class_name or ""
            handle = win.handle
        except Exception:   # noqa: BLE001
            continue
        if handle in seen or not is_leftover_title(title) or cls in NEVER_CLOSE_CLASSES:
            continue
        seen.add(handle)
        done.append({"title": title, "class": cls, "how": _close_one(win)})
    if done:
        left = [d["title"] for d in done if not d["how"]]
        log.info("남은 창 %d개 닫음%s%s", len(done) - len(left), f"({why})" if why else "",
                 f" · 못 닫음 {left}" if left else "")
    return done
