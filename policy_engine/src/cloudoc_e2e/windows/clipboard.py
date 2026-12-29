"""Windows 클립보드 읽기/비우기 — 링크 '복사'가 담은 다운로드 링크를 얻는다.

웹링크 복사(Y·E·X)는 '새 메일에 붙여넣기'용 리치 콘텐츠(텍스트 + HTML)를 클립보드에 넣는다(실측
2026-09-28). 거기서 http(s) URL 을 뽑아 다운로드 링크로 쓴다.

★ 복사 **전에 비운다**(clear). 안 비우면 이전 실행이 남긴 링크를 이번 결과로 오인한다.
"""
from __future__ import annotations

import re
from typing import Any

from ..core.logging_setup import get_logger

log = get_logger("windows.clipboard")

_URL_RE = re.compile(r"https?://[^\s\"'<>]+")


def sequence() -> int:
    """클립보드 변경 번호(GetClipboardSequenceNumber) — 무엇이든 클립보드에 들어가면 늘어난다. 못 읽으면 -1."""
    try:
        import win32clipboard
        return int(win32clipboard.GetClipboardSequenceNumber())
    except Exception as exc:
        log.warning("클립보드 변경 번호 읽기 실패: %s", exc)
        return -1


def clear() -> bool:
    """클립보드를 비운다. 실패해도 예외를 던지지 않는다(반환값으로 알림)."""
    try:
        import win32clipboard
        win32clipboard.OpenClipboard()
        try:
            win32clipboard.EmptyClipboard()
        finally:
            win32clipboard.CloseClipboard()
        return True
    except Exception as exc:
        log.warning("클립보드 비우기 실패: %s", exc)
        return False


def read() -> dict[str, Any]:
    """클립보드 텍스트·HTML 과 그 안의 URL 목록. 읽기 전용."""
    out: dict[str, Any] = {"text": "", "html": ""}
    try:
        import win32clipboard
        win32clipboard.OpenClipboard()
        try:
            try:
                out["text"] = (win32clipboard.GetClipboardData(win32clipboard.CF_UNICODETEXT) or "")[:2000]
            except Exception:
                out["text"] = ""
            try:
                fmt = win32clipboard.RegisterClipboardFormat("HTML Format")
                if win32clipboard.IsClipboardFormatAvailable(fmt):
                    raw = win32clipboard.GetClipboardData(fmt)
                    html = raw.decode("utf-8", "ignore") if isinstance(raw, bytes) else str(raw)
                    out["html"] = html[:4000]
            except Exception as exc:
                log.debug("클립보드 HTML 읽기 실패: %s", exc)
        finally:
            win32clipboard.CloseClipboard()
    except Exception as exc:
        out["error"] = f"{type(exc).__name__}: {exc}"
    out["urls"] = extract_urls(out.get("text", ""), out.get("html", ""))
    return out


def extract_urls(text: str, html: str = "") -> list[str]:
    """텍스트와 CF_HTML 에서 링크 URL(중복 제거, 최대 8개).

    CF_HTML 은 본문 앞에 'Version:… SourceURL:…' 머리말이 붙는다. 머리말 URL 은 링크가 아니니
    첫 '<' 이후(본문)에서만 찾는다."""
    body = html[html.find("<"):] if "<" in (html or "") else ""
    urls = _URL_RE.findall((text or "") + " " + body)
    return list(dict.fromkeys(urls))[:8]


def file_drop_state() -> dict[str, Any]:
    """클립보드에 파일(잘라내기·복사)이 들어 있나 — {files: [경로…], effect: 'move'|'copy'|'?'}. 읽기 전용(11/19).
    탐색기 Ctrl+X/C 는 CF_HDROP(파일 목록) + 'Preferred DropEffect'(2 = 이동, 1·5 = 복사)를 넣는다."""
    out: dict[str, Any] = {"files": [], "effect": None}
    try:
        import struct

        import win32clipboard
        win32clipboard.OpenClipboard()
        try:
            if win32clipboard.IsClipboardFormatAvailable(win32clipboard.CF_HDROP):
                out["files"] = list(win32clipboard.GetClipboardData(win32clipboard.CF_HDROP))[:5]
            fmt = win32clipboard.RegisterClipboardFormat("Preferred DropEffect")
            if win32clipboard.IsClipboardFormatAvailable(fmt):
                raw = win32clipboard.GetClipboardData(fmt)
                v = struct.unpack("<I", raw[:4])[0] if isinstance(raw, (bytes, bytearray)) and len(raw) >= 4 else None
                out["effect"] = {2: "move", 1: "copy", 5: "copy"}.get(v, f"?{v}")
        finally:
            win32clipboard.CloseClipboard()
    except Exception as exc:   # noqa: BLE001
        out["error"] = f"{type(exc).__name__}: {exc}"[:120]
    return out
