"""웹 세션 열기 — 영속 브라우저 프로필 방식.

문제(실측 2026-09-18): storage_state 스냅샷을 매번 **새 컨텍스트**에 부으면 이 서버가
재인증을 요구하며 로그인으로 튕긴다(세션이 재로딩 시 무효화). 개발 루프에서 매 실행 로그인 =
극도로 불편.

해결: `launch_persistent_context(user_data_dir=...)` 로 **진짜 브라우저 프로필**을 쓴다.
사람이 그 프로필에 **한 번만** 로그인하면, 크롬을 켜둔 것처럼 로그인 상태가 프로필에 유지돼
이후 실행은 무인이다(진짜 만료될 때까지). **비밀번호는 어디에도 저장하지 않는다** — 규칙 준수.

프로필 폴더는 .auth/profile_<role> 에 둔다(.auth 는 gitignore).
"""
from __future__ import annotations

import time
from pathlib import Path
from typing import Any

from ..config import Settings
from ..core.errors import PreconditionNotMet
from ..core.logging_setup import get_logger

log = get_logger("web.session")

#: 브라우저가 이 PC 에 없을 때 Playwright 가 내는 말 — 제품 문제가 아니라 설치 문제(skip)
_NO_BROWSER = ("Executable doesn't exist", "is not found at", "Chromium distribution", "playwright install")


def _no_browser(exc: Exception) -> bool:
    return any(m in str(exc) for m in _NO_BROWSER)


def _short(exc: Exception) -> str:
    return str(exc).strip().splitlines()[0][:200] if str(exc).strip() else type(exc).__name__


def launch_with_fallback(settings: Settings, start: Any) -> Any:
    """settings.web.channel 브라우저(chrome 등)로 띄우고, 안 되면 Playwright 번들 크로미움으로.

    ★ 11/05 VM: 둘 다 없어 'Executable doesn't exist ... playwright install' 로 테스트가 오류(error)가 됐다(크롬이 안 뜨고 번들 크로미움으로
    넘어갔는데 번들은 없음). 설치 문제라 제품 결함이 아니다 → 두 시도 모두 브라우저가 없으면 PreconditionNotMet(skip)으로,
    사유에 두 오류(크롬이 왜 안 떴는지)를 적는다. start(channel or None) 가 브라우저/컨텍스트를 연다."""
    channel = str(settings.get("web.channel") or "").strip()
    first: Exception | None = None
    if channel:
        try:
            return start(channel)
        except Exception as exc:   # 채널 브라우저가 없으면 번들로 폴백(있을 때만 뜬다)
            first = exc
            log.warning("브라우저 '%s' 를 못 띄움 → 번들 크로미움으로: %s", channel, _short(exc))
    try:
        return start(None)
    except Exception as exc:
        if not _no_browser(exc):
            raise
        tried = f"'{channel}': {_short(first)} · " if first is not None else ""
        raise PreconditionNotMet(
            "자동화용 웹 브라우저가 이 PC 에 없습니다(설치 문제 — 제품 결함 아님). "
            f"{tried}번들 크로미움: {_short(exc)} → 이 환경은 설치된 크롬(web.channel)을 씁니다(번들 크로미움은 막힘, 10/8) — "
            "크롬이 깔려 있고 업데이트 중이 아닌지(크롬을 한 번 열어 '다시 시작' 안내가 있으면 누르기) 확인한 뒤 다시 돌리세요."
        ) from exc


def _profile_dir(settings: Settings, role: str) -> Path:
    auth_dir = Path(str(settings.get("web.auth_dir", ".auth")))
    if not auth_dir.is_absolute():
        auth_dir = Path(__file__).resolve().parents[3] / auth_dir
    d = auth_dir / f"profile_{role}"
    d.mkdir(parents=True, exist_ok=True)
    return d


def open_persistent_context(pw: Any, settings: Settings, role: str, *, headless: bool) -> Any:
    """영속 프로필 컨텍스트를 연다(로그인 상태가 프로필에 유지됨)."""
    base = str(settings.get("web.base_url") or "").rstrip("/")
    profile =str(_profile_dir(settings, role))
    kw: dict[str, Any] = {
        "headless": headless,
        "ignore_https_errors": bool(settings.get("web.ignore_https_errors", True)),
        "base_url": base,
    }
    return launch_with_fallback(settings, lambda ch: pw.chromium.launch_persistent_context(profile, channel=ch, **kw) if ch
                                else pw.chromium.launch_persistent_context(profile, **kw))


def _auth_file(settings: Settings, role: str) -> Path:
    auth_dir = Path(str(settings.get("web.auth_dir", ".auth")))
    if not auth_dir.is_absolute():
        auth_dir = Path(__file__).resolve().parents[3] / auth_dir
    return auth_dir / f"{role}.json"


def open_web_context(pw: Any, settings: Settings, role: str, *, relogin: bool):
    """storage_state(.auth/<role>.json) 기반 웹 컨텍스트. save_login 이 만든 그 파일을 쓴다.

    실측(2026-09-21): 갓 저장한 storage_state 는 재로딩에도 살아있다(무인 가능). relogin=True 면
    라이브 로그인 후 **그 파일에 저장**해 이후 실행을 무인으로 만든다. 비밀번호는 저장 안 함.

    Returns: (ctx, page, authed).
    """
    base = str(settings.get("web.base_url") or "").rstrip("/")
    login_path = str(settings.get("web.login_path") or "/websvc/index/index_service.jsp")
    auth = _auth_file(settings, role)

    def _launch(headless: bool):
        return launch_with_fallback(settings, lambda ch: pw.chromium.launch(channel=ch, headless=headless) if ch
                                    else pw.chromium.launch(headless=headless))

    if relogin or not auth.exists():
        b = _launch(False)
        ctx = b.new_context(ignore_https_errors=True, base_url=base)
        page = ctx.new_page()
        from .auto_login import prime_domain
        prime_domain(page, base)   # 도메인 쿠키 먼저(10/21 서버 httpss 결함 우회)
        page.goto(base + login_path)
        input(f"[로그인] '{role}' 로 로그인 완료(메인 화면) 후 Enter — 세션을 저장해 이후 무인: ")
        try:   # networkidle 은 타임아웃까지 매달려 느림 — 문서 로드만 확인(고정 1초 대신, 10/14)
            page.wait_for_load_state("load", timeout=10000)
        except Exception as exc:
            log.warning("로그인 뒤 페이지 로드 확인 실패(그대로 저장): %s", exc)
        try:
            auth.parent.mkdir(parents=True, exist_ok=True)
            ctx.storage_state(path=str(auth))
            log.info("세션 저장: %s", auth)
        except Exception as exc:
            log.warning("세션 저장 실패: %s", exc)
    else:
        b = _launch(True)
        ctx = b.new_context(ignore_https_errors=True, base_url=base, storage_state=str(auth))
        page = ctx.new_page()

    # 인증 확인
    authed = False
    for _ in range(3):
        try:
            page.goto(base + "/websvc/index/main.jsp", wait_until="domcontentloaded")
            _settle(page)   # 고정 1초 대신 — 로드 끝 + 주소가 멈출 때까지(로그인 화면으로 튕기는 것까지, 10/14)
            if is_authenticated(page):
                authed = True
                break
        except Exception as exc:
            log.warning("웹 세션 확인 중 오류: %s", exc)
        time.sleep(1.0)
    return ctx, page, authed


def _settle(page: Any, timeout: float = 5.0) -> None:
    """로드가 끝나고 주소가 두 번 연속(0.3초 간격) 같을 때까지 — 스크립트로 로그인 화면에 튕기는 경우까지 본다."""
    try:
        page.wait_for_load_state("load", timeout=int(timeout * 1000))
    except Exception as exc:
        log.warning("페이지 로드 대기 시간 초과: %s", exc)
    end = time.monotonic() + timeout
    last = page.url
    while time.monotonic() < end:
        time.sleep(0.3)
        cur = page.url
        if cur == last:
            return
        last = cur
    log.warning("주소가 %.0f초 동안 계속 바뀜: %s", timeout, last)


def is_authenticated(page: Any) -> bool:
    """로그인 상태인가. 로그인 페이지 신호(URL·비번칸·id 로그인칸)를 종합 판단.

    index_service.jsp 같은 포털 로그인 페이지는 비번칸이 초기엔 안 보일 수 있어(오판 원인),
    URL 과 id 로그인 필드도 함께 본다."""
    try:
        url = (page.url or "").lower()
    except Exception:
        url = ""
    if any(k in url for k in ("index_service", "/login", "do_login")):
        return False
    try:
        if page.locator("input[type=password]").count() > 0:
            return False
        # 로그인 폼의 id 필드가 보이면 로그인 전이다.
        if page.locator("#id, input[name=id], input[name=username]").count() > 0:
            return False
    except Exception:
        return False
    return True


def ensure_logged_in(ctx: Any, settings: Settings, role: str, *,
                     allow_prompt: bool, force_login: bool = False) -> tuple[Any, bool]:
    """프로필 세션 확인. force_login=True 면 확인을 건너뛰고 바로 로그인시킨다(--relogin 의도).

    force_login 없이는 먼저 세션이 사는지 보고, 죽었고 allow_prompt=True 일 때만 로그인 프롬프트.
    Returns: (page, authed). authed=False 면 세션 없음(무인 불가).
    """
    base = str(settings.get("web.base_url") or "").rstrip("/")
    login_path = str(settings.get("web.login_path") or "/websvc/index/index_service.jsp")
    main = base + "/websvc/index/main.jsp"

    page = ctx.pages[0] if ctx.pages else ctx.new_page()

    def _check() -> bool:
        for _ in range(3):
            try:
                page.goto(main, wait_until="domcontentloaded")
                _settle(page)   # 고정 1초 대신 — 로드 끝 + 주소가 멈출 때까지(로그인 화면으로 튕기는 것까지, 10/14)
                if is_authenticated(page):
                    return True
            except Exception as exc:
                log.warning("웹 세션 확인 중 오류: %s", exc)
            time.sleep(1.0)
        return False

    # --relogin(force_login): 확인을 건너뛰고 무조건 로그인 창을 띄운다(오판으로 건너뛰지 않게).
    if not force_login:
        if _check():
            log.info("프로필 세션 살아있음(무인): %s", role)
            return page, True
        if not allow_prompt:
            log.warning("프로필 세션 없음/만료: %s (무인 불가)", role)
            return page, False

    # 최초 1회 로그인(사람이 직접 — 비번은 사람만 입력). 이후 실행은 프로필로 무인.
    from .auto_login import prime_domain
    prime_domain(page, base)   # 도메인 쿠키 먼저(10/21 서버 httpss 결함 우회)
    page.goto(base + login_path)
    input(f"[로그인] '{role}' 로 **로그인 완료(메인 화면 확인)** 후 Enter — 이후 실행은 무인: ")
    authed = _check()
    log.info("로그인 후 세션: %s authed=%s", role, authed)
    return page, authed
