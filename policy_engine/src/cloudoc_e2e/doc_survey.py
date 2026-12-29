"""문서함 읽기 — 파일을 반출 신청 창에 올려 보안등급·개인정보·**승인권자 목록**을 읽고 바로 취소한다('신청' 안 누름).

테스트의 문서 고르기(tests/e2e/_grade_docs.find_doc)와 승인 권한 점검(scripts/check_approvers.py)이 같이 쓴다.
- 문서 이름을 설정에 미리 넣지 않는다(9/17·10/12 사용자 지시) — 정보로 고른다.
- 승인권자 목록은 **신청 창에 실제로 뜨는 것**을 기준으로 한다. 관리자 '승인권자 현황'(li_00355)은 10/7 에
  '권한 있음'인데 4등급 문서 신청 창엔 없던 사례가 있어(이유 미확인) 판단 근거로 쓰지 않는다.
"""
from __future__ import annotations

import re

from pathlib import Path
from typing import Any, Callable
from .core.logging_setup import get_logger

#: 고르지 않을 파일 — 테스트가 만든 임시 파일·오피스 잠금 파일·시스템 파일
SKIP_PREFIX = ("e2e-", "~$", ".")
SKIP_NAMES = {"desktop.ini", "thumbs.db"}


_log = get_logger("doc_survey")


def kind_of(info: dict[str, Any]) -> str:
    if info.get("has_security_level"):
        return "security"
    if int(info.get("personal_info_count") or 0) > 0:
        return "privacy"
    return "general"


def is_user_file(p: Path) -> bool:
    """사람이 보는 일반 파일인가 — 숨김·시스템 속성 파일(desktop.ini 등)은 아니다.
    ★ 11/05 사용자: GUEST 폴더의 desktop.ini 를 [파일 추가]에 넣어 '…이(가) 없습니다' — 파일 고르기 창엔 숨김 파일이 안 보인다."""
    import stat
    try:
        if not p.is_file():
            return False
        attrs = getattr(p.stat(), "st_file_attributes", 0)
    except OSError:
        return False
    if attrs & (stat.FILE_ATTRIBUTE_HIDDEN | stat.FILE_ATTRIBUTE_SYSTEM):
        return False
    return p.name.lower() not in SKIP_NAMES and not p.name.startswith(("~$", "."))


#: 반출 신청 창으로 읽을 파일의 크기 상한(바이트). ★ 11/24: 11/23 전체 실행(174012)·11/24 확인 실행(090144) 모두 문서 훑기가
#:   2MB 텍스트(t-mixed.txt)에 반출 신청을 누른 순간부터 '파일 또는 폴더를 추가중입니다… 처리 중' 진행 창이 끝나지 않고(버튼 없음 —
#:   자동화로 못 닫음) 뒤 반출 신청이 모두 '현재 진행 중인 작업이 있습니다'로 막혔다. 등급·개인정보를 읽는 데는 작은 문서면 된다.
MAX_SURVEY_BYTES = 1_000_000


def _small_enough(p: Path, max_bytes: int | None) -> bool:
    if not max_bytes:
        return True
    try:
        return p.stat().st_size <= max_bytes
    except OSError:
        return False


#: 랜섬웨어 '파일명 패턴'(관리자 콘솔 settingPattern — admin_console_inventory) 모양 이름 — 시험 문서로 고르지도, 열어 읽지도 않는다.
#: ★ 12/03 200.5 173011: 문서함에 남은 '!!!SAVE YOUR FILES!.bmp'(남이 둔 파일, 등급 있음)를 보안등급 문서로 골라 문서링크 창이 안 열림
RANSOM_NOTE_RE = re.compile(r"^(_HELP_HELP_HELP_|_READ_THIS_FILE_|!!!SAVE YOUR FILES!|!## DECRYPT)", re.I)


def candidates(directory: str | Path, max_bytes: int | None = None) -> list[str]:
    """고를 수 있는 파일 이름(이름 순). max_bytes 를 주면 그보다 큰 파일은 뺀다. 랜섬웨어 안내문 모양 이름은 뺀다(12/03)."""
    return sorted(p.name for p in Path(directory).iterdir()
                  if is_user_file(p) and not p.name.startswith(SKIP_PREFIX) and not RANSOM_NOTE_RE.match(p.name)
                  and _small_enough(p, max_bytes))


def read_one(cloudoc: Any, name: str, path: str | Path | None = None) -> dict[str, Any]:
    """파일 하나를 반출 신청 창에 올려 등급·개인정보·승인권자 목록을 읽고 취소(신청 안 함). 실패하면 {'error': …}.
    ★ 11/30 Win10·200.5: 문서 하나에 30초 넘게 걸려 3분에 5개만 읽었다. 그 동안 '반출 정책에 따라 비밀번호 입력 시에만 반출이 가능합니다'
      팝업이 반출 창 위에 떠 있었다 → 단계마다 걸린 초(sec)와 뜬 팝업 문구(popups)를 결과에 남기고, 창을 닫을 때 팝업이 막고 있으면
      문구를 기록하고 [확인] 뒤 다시 취소한다(창 닫힘을 20초씩 헛기다리지 않게)."""
    import time as _t
    dialog = None
    if path is not None and not _small_enough(Path(path), MAX_SURVEY_BYTES):   # 11/24: 큰 파일은 반출 창에 안 올린다(위 MAX_SURVEY_BYTES)
        return {"error": f"큰 파일이라 안 읽음({Path(path).stat().st_size // 1024}KB > {MAX_SURVEY_BYTES // 1000}KB)"}
    t0 = _t.monotonic()
    sec: dict[str, float] = {}
    info: dict[str, Any] = {}

    def lap(step: str) -> None:
        sec[step] = round(_t.monotonic() - t0, 1)

    try:
        # path: 실제 파일 — 확장자만 다른 같은 이름 파일을 수정 시각·크기로 가린다(11/20)
        cloudoc.explorer.select_file(name, path=path) if path else cloudoc.explorer.select_file(name)
        lap("select")
        menu = cloudoc.explorer.open_context_menu()
        if not menu.has_action("export_request"):
            menu.close()
            return {"error": "반출 신청 메뉴 없음", "sec": sec}
        menu.click_action("export_request")
        lap("menu")
        dialog = cloudoc.export_request_dialog()
        lap("dialog")
        msg = _popup_text(dialog)
        if msg:
            info.setdefault("popups", []).append({"when": "창 열림", "message": msg})
        rows = dialog.get_export_rows()
        lap("rows")
        if not rows:
            info.update({"error": "반출 목록이 비어 있음", "sec": sec})
            return info
        row = rows[0]
        info.update({"security_level": row.security_level, "has_security_level": row.has_security_level,
                     "personal_info_count": row.personal_info_count})
        try:
            info["approvers"] = list(dialog.approver_names())
        except Exception as exc:   # 승인권자 콤보가 없거나 비어 있음 — 기록만
            info["approvers"] = []
            info["approvers_error"] = f"{type(exc).__name__}: {str(exc)[:80]}"
        lap("approvers")
        info["sec"] = sec
        return info
    except Exception as exc:   # 읽기 실패한 파일은 건너뛴다(권한 없는 문서 등)
        info.update({"error": f"{type(exc).__name__}: {str(exc)[:80]}", "sec": sec})
        return info
    finally:
        if dialog is not None:
            _close_dialog(dialog, info)
            lap("closed")
            info["sec"] = sec
        _log.info("문서 읽기 %s: %s초 %s%s", name, sec.get("closed", sec.get(max(sec, key=sec.get)) if sec else 0), sec,
                  f" · 팝업 {[p['message'][:60] for p in info.get('popups', [])]}" if info.get("popups") else "")


def _popup_text(dialog: Any) -> str:
    """반출 창 위에 모달로 뜬 안내 문구(없으면 ''). 읽기 실패는 ''(기록용이라 흐름을 막지 않음)."""
    try:
        return dialog._nested_popup_message() if dialog._nested_popup_button() is not None else ""
    except Exception:   # noqa: BLE001
        return ""


def _close_dialog(dialog: Any, info: dict[str, Any]) -> None:
    """[취소] → 닫혔는지 확인. 안 닫히고 모달 팝업이 막고 있으면 문구를 기록하고 [확인] 뒤 한 번 더 [취소](11/30)."""
    if not hasattr(dialog, "driver"):   # 창 흉내(단위 검사) 등 — 예전처럼 cancel() 만
        try:
            dialog.cancel()
        except Exception as exc:   # noqa: BLE001
            _log.warning("문서 정보 읽기 뒤 창 취소 실패(창이 남을 수 있음): %s", exc)
        return
    for attempt in range(2):
        try:
            button = dialog.find_optional("cancel_button", timeout=dialog.driver.timeouts.action)
            if button is not None:
                button.invoke()
            else:
                dialog.root.send_keys("{ESC}")
        except Exception as exc:   # noqa: BLE001
            _log.warning("문서 정보 읽기 뒤 [취소] 실패: %s", exc)
        from .core.waits import wait_until

        def settled():
            if dialog.driver.find_optional("export_dialog.window", timeout=0.0) is None:
                return "closed"
            return "popup" if dialog._nested_popup_button() is not None else None
        try:
            got = wait_until(settled, timeout=float(dialog.driver.timeouts.dialog), description="반출 창 닫힘 또는 안내 팝업")
        except Exception:   # noqa: BLE001
            got = None
        if got == "closed":
            return
        if got == "popup":
            try:
                consumed = dialog._consume_nested_popup(dialog._nested_popup_button())
                info.setdefault("popups", []).append({"when": f"취소 {attempt + 1}번째", "message": consumed.get("message", "")})
            except Exception as exc:   # noqa: BLE001
                _log.warning("반출 창 위 안내 팝업 닫기 실패: %s", exc)
            continue
        _log.warning("문서 정보 읽기 뒤 반출 창이 닫히지 않았습니다(%s초) — 남은 창은 다음 테스트 시작 때 정리됩니다.", dialog.driver.timeouts.dialog)
        return


def read_grade(cloudoc: Any, name: str) -> dict[str, Any]:
    """파일 하나의 **보안등급만** — '파일 관리 › 파일 속성' 창의 보안등급 칸을 읽고 [취소](11/09 사용자: 등급은 파일 속성으로 보면 된다).
    반출 신청 창보다 가볍고, 반출이 막힌 파일도 읽힌다. 개인정보·승인권자는 없다 — 그게 필요하면 read_one.
    {security_level, has_security_level, via: 'file_properties'} 또는 {error}. 등급이 없으면 칸이 '등급 없음'(11/05 실측) 또는 ''."""
    from .windows.pages.file_properties_dialog import FilePropertiesDialog

    dlg = None
    try:
        dlg = FilePropertiesDialog.open(cloudoc, name)
        if dlg is None:
            return {"error": "파일 속성 창을 못 엶(읽기만 허용 폴더면 메뉴 위치가 다름)"}
        grade = (dlg.values().get("grade") or "").strip()
        has = bool(grade) and "없음" not in grade.replace(" ", "")
        return {"security_level": grade if has else "", "has_security_level": has, "via": "file_properties"}
    except Exception as exc:
        return {"error": f"{type(exc).__name__}: {str(exc)[:80]}"}
    finally:
        if dlg is not None:
            try:
                dlg.close()
            except Exception as exc:
                _log.warning("파일 속성 창 닫기 실패(창이 남을 수 있음): %s", exc)


def grade_survey(cloudoc: Any, directory: str | Path, seen: dict[str, dict[str, Any]], *, skip: Any = (),
                 stop: Callable[[dict[str, Any]], bool] | None = None, budget: float = 180.0) -> dict[str, dict[str, Any]]:
    """survey 의 등급만 판 — 아직 안 읽은 파일(skip 에 든 이름 제외)을 이름순으로 read_grade. stop 이 참이면 멈춤, budget 초 넘으면 멈춤."""
    import time as _t

    deadline = _t.monotonic() + budget
    for name in candidates(directory):
        if name in seen or name in skip:
            continue
        if _t.monotonic() >= deadline:
            _log.warning("문서함 등급 훑기 %.0f초 넘음 — 거기까지만(%s)", budget, directory)
            break
        seen[name] = read_grade(cloudoc, name)
        if stop is not None and stop(seen[name]):
            break
    return seen


#: 문서함 한 번 훑기에 쓸 수 있는 시간(초). 파일마다 반출 창을 여닫기 때문에 큰 문서함에선 끝이 없다
#: — 10/19 실측: 엉뚱한(루트) 폴더에 붙어 10분 넘게 돌았다. 넘으면 **거기까지 읽은 것으로** 돌려준다.
SURVEY_BUDGET = 180.0


def survey(cloudoc: Any, directory: str | Path, seen: dict[str, dict[str, Any]], *,
           stop: Callable[[dict[str, Any]], bool] | None = None, limit: int = 0,
           budget: float = SURVEY_BUDGET, first: Any = ()) -> dict[str, dict[str, Any]]:
    """아직 안 읽은 파일을 이름 순으로 읽어 seen 에 쌓는다. stop(info) 가 참이면 거기서 멈춤. limit>0 이면 그만큼만 새로 읽음.
    budget 초를 넘으면 멈춘다(그때까지 읽은 것은 남는다)."""
    import time as _t

    read = 0
    deadline = _t.monotonic() + budget
    names = candidates(directory, max_bytes=MAX_SURVEY_BYTES)   # 반출 창에 올려 읽으므로 큰 파일은 뺀다(11/24)
    # first: 먼저 볼 이름(지난번에 종류별로 찾은 문서 - 11/20 '엄청 헤맨다'). 지금 문서함에 있는 것만, 나머지는 이름 순
    ahead = [n for n in first if n in names]
    for name in ahead + [n for n in names if n not in ahead]:
        if name in seen:
            continue
        if limit and read >= limit:
            break
        if _t.monotonic() >= deadline:
            _log.warning("문서함 훑기 %.0f초 넘음 — %d개까지만 읽고 멈춤(%s)", budget, read, directory)
            break
        seen[name] = read_one(cloudoc, name, Path(directory) / name)
        read += 1
        if stop is not None and stop(seen[name]):
            break
    return seen
