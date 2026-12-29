"""세션이 죽었을 때 **저장된 로그인 정보로 다시 로그인**하고 세션 파일을 새로 저장한다(10/19).

로그인 정보는 credentials.py(Windows 자격 증명 관리자)에서만 읽는다. 사람이 run.bat 화면에서 넣는다.

로그인 화면(실측 10/19, 200.5 — 로그인 안 하고 화면만 읽음):
- `/` → set_domain_info.jsp → `/websvc/index/index_service.jsp`
- `form[name=pdriveLogin]` (onsubmit=loginCheck(), redirectSuccess=/websvc/index/main.jsp) · `#id` · `#pass` ·
  제출 버튼 `button.btn-next` — 이 폼은 **숨은 팝업 `#modalSignUpSm` 안**이라 팝업을 먼저 연다(10/20, 200.5·200.7 같음).
  `/websvc/index/login.jsp` 는 같은 첫 화면으로 되돌아온다(별도 로그인 화면 아님).
- 틀린 비밀번호면 화면 스크립트가 알림을 띄운다('Incorrect Pas…' 분기 — 문구는 미측정)
- 관리자 콘솔은 로그인 화면이 따로 없다 — 같은 화면에 관리자 아이디로 로그인한 뒤 `/adminsvc/index/index.jsp` 로
  들어가야 콘솔 세션이 잡힌다(save_login 9/21 실측과 같은 순서).

원칙: **틀리면 한 번만**(틀린 비밀번호로 반복하면 계정이 잠길 수 있다). 성공한 뒤 다시 끊기면 테스트 계정은 다시, admin 은 실행당
다른 PC 에서 들어와 있던 걸 밀어낸 로그인도 멈추지 않는다(admin 은 동시 로그인이 된다 — 11/27; 3분 양보는 12/14 없앰). 비밀번호를 보냈는데 실패하면
`.auth/<서버>/auto_login_blocked.json` 에 그 역할을 적고, 화면에서 새로 넣을 때까지 **어디서도 다시 시도하지 않는다**(10/20 —
처음엔 '한 번'이 테스트 하나 안에서만 지켜져, 틀린 비밀번호면 웹 테스트 수만큼 시도할 뻔했다). 비밀번호는 로그·예외 문구에 넣지 않는다.
누르기는 DOM click(마우스·좌표 아님 — CLAUDE.md).
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

from ..core.errors import PreconditionNotMet
from ..core.logging_setup import get_logger
from . import credentials

log = get_logger("web.auto_login")

LOGIN_FORM = "form[name=pdriveLogin]"
#: 로그인 칸을 감싼 팝업(첫 화면엔 숨어 있다 — 10/20 실측)
LOGIN_MODAL = "#modalSignUpSm"
ADMIN_HOME = "/adminsvc/index/index.jsp"
#: 도메인 정보 쿠키(domainInfo)를 주는 화면 — 첫 화면(/)이 쿠키 없는 접속을 여기로 보낸다
SET_DOMAIN = "/websvc/index/set_domain_info.jsp"


def prime_domain(page: Any, base_url: str) -> str | None:
    """로그인 화면으로 가기 전에 **도메인 정보 쿠키부터** 받는다 — 서버 결함 우회(10/21).

    10/21 15:21 뒤 200.7: 쿠키(domainInfo) 없이 첫 화면(/)을 열면 `location.href="httpss://…/set_domain_info.jsp"`
    (s 두 개)로 보내 새 브라우저는 빈 화면에서 멈췄다(크롬·엣지·화면 있음/없음 모두, scripts/check_web_reach.py).
    쿠키가 있으면 정상(/websvc/index/index.jsp). 사용자가 결함으로 보고함 → 테스트는 set_domain_info.jsp 를 정상 주소로
    먼저 열어 쿠키를 받고 들어간다. 서버가 여전히 깨진 주소를 주면 **경고를 남기고** 그 글을 돌려준다(문제를 가리지 않게)."""
    base = base_url.rstrip("/")
    warn = None
    try:
        html = page.context.request.get(base + "/", timeout=10000).text()
        if "httpss://" in html:
            warn = ("서버 첫 화면이 쿠키 없는 접속을 'httpss://'(깨진 주소)로 보냄 — 새 브라우저는 로그인 화면을 못 봄"
                    "(10/21 보고한 결함). set_domain_info.jsp 로 우회합니다.")
            log.warning(warn)
    except Exception as exc:
        log.debug("첫 화면 원본 읽기 실패(우회는 그대로): %s", exc)
    page.goto(base + SET_DOMAIN, wait_until="domcontentloaded")   # 쿠키 받고 '/' → 로그인 화면으로 이어진다
    return warn


#: 자동 로그인을 **멈춘** 역할 기록(10/20) — 틀린 비밀번호로 테스트마다 다시 시도하면 계정이 잠길 수 있다.
#: 세션 파일과 같은 폴더(.auth/<서버>/)에 둔다. 아이디·시각·이유만 — 비밀번호는 안 적는다.
BLOCK_FILE = "auto_login_blocked.json"

#: 이 실행(pytest 한 번)에서 자동 로그인에 **성공한** 횟수(역할별) — 11/03 사용자 결정:
#:   테스트 계정(user_a·approver 등)은 끊길 때마다 다시 · admin 은 실행당 ADMIN_MAX 번까지(한 곳만 로그인되는 계정이라
#:   다시 들어가면 다른 PC 의 admin 을 밀어낸다 — 2번째부터 경고). 틀린 비밀번호는 위 BLOCK_FILE 로 그 즉시 멈춤(그대로).
_SUCCESS: dict[str, int] = {}
#: 그중 **다른 PC 를 밀어냈을 수 있는** 로그인 횟수 — 서버 알림 '마지막 로그인 IP'가 이 PC 가 아니었던 것(11/10).
#: ★ 11/09 211028 전체 실행: admin 이 20분마다 끊겨(로그인 기준 20분 — expected_mismatch #16) 3번 한도를 22:00 에 다 쓰고
#:   뒤 admin 테스트가 다 멈췄다. 그런데 알림의 마지막 로그인 IP 는 매번 이 VM(192.168.200.51) — 밀어낸 게 아니라 시간 만료였다.
#:   그래서 한도(ADMIN_MAX)는 '다른 PC 에서 들어와 있던' 로그인만 센다(사용자 11/10). 끝없는 재로그인은 ADMIN_TOTAL_MAX 로 막는다.
_PUSHED: dict[str, int] = {}
SHARED_ROLES = ("admin",)
ADMIN_MAX = 3
#: 시간 만료로 다시 들어가는 것까지 합친 실행당 상한의 **바닥값**(2시간 전체 실행 ≈ 6~7번).
#: ★ 11/24 사용자(B): 11/23 전체 실행(174012, 7시간 22분)은 admin 이 계속 쓰는 중에도 **로그인 후 20~21분**마다 끊겨(11/23 관찰 —
#:   185번 쓰는 중에도 20.4분) 12번을 22:29 에 다 쓰고 뒤 관리자 테스트 약 96개가 건너뛰어졌다 → 상한을 실행 시간에 맞춰 늘린다:
#:   첫 자동 로그인부터 지난 시간 ÷ web.admin_session_minutes(기본 20) + ADMIN_TOTAL_SLACK, 단 ADMIN_TOTAL_MAX 보다 작아지지 않음.
#:   다른 PC 를 밀어냈을 수 있는 로그인은 그대로 ADMIN_MAX(3)번만.
ADMIN_TOTAL_MAX = 12
#: ★ 12/14 사용자: '다른 PC 에 3분 양보'(11/24 — 밀어내고 들어간 뒤 일찍 끊기면 그쪽이 다시 쓰는 것으로 보고 기다림)를 없앴다.
#:   admin 은 여러 곳에서 동시에 로그인되고(11/27 사용자 확인) 끊김은 로그인 20분 만료라 기다릴 이유가 없다 —
#:   11/24~12/02 VM 실행에서 3분씩 5번(약 15분)을 헛기다렸다.
ADMIN_TOTAL_SLACK = 3
#: 역할별 이 실행 첫 자동 로그인 성공 시각(monotonic) — 상한 계산의 기준
_FIRST_AT: dict[str, float] = {}


def admin_total_limit(role: str, settings: Any, now: float | None = None) -> int:
    """이 시각에 허용하는 '시간 만료 포함' 재로그인 수 — 실행이 길수록 늘어난다(20분마다 1번 꼴)."""
    import time as _t
    first = _FIRST_AT.get(role)
    if first is None:
        return ADMIN_TOTAL_MAX
    minutes = float(settings.get("web.admin_session_minutes", 20) or 20)
    elapsed = (_t.monotonic() if now is None else now) - first
    return max(ADMIN_TOTAL_MAX, int(elapsed // (minutes * 60)) + ADMIN_TOTAL_SLACK)


def _last_login_ip(alerts: list[str]) -> str:
    """로그인 뒤 서버 알림 '마지막 로그인 IP : x.x.x.x' — 이번 로그인 **직전**에 그 계정으로 들어온 곳."""
    import re

    for a in alerts:
        m = re.search(r"마지막\s*로그인\s*IP\s*:\s*([0-9.]+)", a or "")
        if m:
            return m.group(1)
    return ""


def _my_ips(base_url: str) -> set[str]:
    """이 PC 의 IP — 서버로 나가는 주소(UDP connect, 보내는 것 없음) + 이름으로 찾은 주소."""
    import socket
    from urllib.parse import urlparse

    ips: set[str] = set()
    host = urlparse(base_url).hostname or ""
    if host:
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            try:
                s.connect((host, 443))
                ips.add(s.getsockname()[0])
            finally:
                s.close()
        except OSError:
            pass
    try:
        ips.update(socket.gethostbyname_ex(socket.gethostname())[2])
    except OSError:
        pass
    return ips


def pushed_other(alerts: list[str], my_ips: set[str]) -> bool | None:
    """이번 로그인이 다른 PC 의 세션을 밀어냈을 수 있나. 알림에 IP 가 없으면 None(모름 — 센다)."""
    ip = _last_login_ip(alerts)
    if not ip:
        return None
    return ip not in my_ips


def _block_path(state_path: Path) -> Path:
    return state_path.parent / BLOCK_FILE


def blocked(state_path: Path, role: str) -> dict | None:
    """막혀 있으면 {'login','at','reason'}. 없으면 None."""
    import json

    try:
        return (json.loads(_block_path(state_path).read_text(encoding="utf-8")) or {}).get(role)
    except Exception:
        return None


def _set_block(state_path: Path, role: str, rec: dict | None) -> None:
    import json

    path = _block_path(state_path)
    try:
        data = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    except Exception:
        data = {}
    if rec is None:
        if role not in data:
            return
        data.pop(role, None)
    else:
        data[role] = rec
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")


def _changed_since(stop: dict, written: float | None) -> bool:
    """멈춘 뒤 로그인 정보가 새로 저장됐나. 저장 시각을 모르면 False(멈춘 채로 — 안전한 쪽)."""
    if written is None:
        return False
    if stop.get("cred_written") is not None:
        return written > float(stop["cred_written"]) + 0.5
    # 옛 기록(저장 시각 없음, 10/20 09:14 기록 등) — 멈춘 시각보다 뒤에 저장됐으면 바뀐 것
    at = stop.get("at_ts")
    if at is None:
        import time as _t
        try:
            at = _t.mktime(_t.strptime(f"{_t.localtime().tm_year}/{stop.get('at')}", "%Y/%m/%d %H:%M")) + 59
        except Exception:
            return False
    return written > float(at)


def clear_block(state_path: Path, role: str) -> None:
    """새 로그인 정보를 저장했을 때(run.bat [저장]) 멈춤을 푼다."""
    _set_block(state_path, role, None)


def _still_login_page(url: str) -> bool:
    # ★ '/websvc/index/index.jsp' 로 적는다 — 그냥 '/index/index.jsp' 로 봤더니 관리자 콘솔 첫 화면
    #   '/adminsvc/index/index.jsp' 까지 로그인 화면으로 읽어, **성공한 관리자 로그인을 실패로 보고 멈췄다**(10/20, 77건 skip)
    return any(m in url for m in ("index_service", "/websvc/index/index.jsp", "login.jsp", "do_login"))


def _in_admin_console(url: str, base_url: str) -> bool:
    """관리자 콘솔 안인가(/adminsvc/…, 로그인 화면 아님)."""
    return str(url or "").replace(base_url, "").startswith("/adminsvc") and not _still_login_page(str(url or ""))


def _logged_in_screen(role: str, diag: dict, base_url: str) -> bool:
    """_diagnose 결과가 **로그인된 화면**인가 — 비밀번호 칸이 없고, admin 이면 콘솔 안, 아니면 로그인 화면이 아님(11/30)."""
    url = str(diag.get("url") or "")
    if diag.get("error") or int(diag.get("password_fields") or 0) > 0 or diag.get("modal_visible"):
        return False
    return _in_admin_console(url, base_url) if role == "admin" else (bool(url) and not _still_login_page(url))


def _diagnose(page: Any) -> dict:
    """로그인이 막혔을 때 화면 상태(주소·제목·로그인 폼/칸/팝업이 있나·보이나). 읽기만 — 입력값은 읽지 않는다."""
    try:
        info = page.evaluate(f"""() => {{
            const vis = e => !!(e && (e.offsetWidth || e.offsetHeight || e.getClientRects().length));
            const f = document.querySelector('{LOGIN_FORM}'), i = f && f.querySelector('#id'), m = document.querySelector('{LOGIN_MODAL}');
            return {{title: document.title, form: !!f, id_field: !!i, id_visible: vis(i), modal: !!m, modal_visible: vis(m),
                     jquery: !!window.jQuery, forms: [...document.forms].map(x => x.name || x.id).slice(0, 6),
                     password_fields: document.querySelectorAll('input[type=password]').length,
                     body: (document.body && document.body.innerText || '').slice(0, 300)}};
        }}""")
        info["url"] = page.url
        info["body"] = " ".join(str(info.get("body") or "").split())[:160]
        return info
    except Exception as exc:
        return {"url": getattr(page, "url", "?"), "error": f"{type(exc).__name__}: {exc}"[:160]}


def login_and_save(browser: Any, settings: Any, role: str, state_path: Path) -> Any:
    """저장된 정보로 로그인 → state_path 에 세션 저장 → **로그인된 컨텍스트**를 돌려준다.

    로그인 정보가 없거나 로그인이 안 되면 PreconditionNotMet(환경 문제 — 테스트는 skip)."""
    base_url = str(settings.get("web.base_url") or "").rstrip("/")
    try:
        found = credentials.load(base_url, role)
    except OSError as exc:
        raise PreconditionNotMet(f"'{role}' 로그인 정보를 못 읽었습니다: {exc}") from None
    if not found:
        raise PreconditionNotMet(
            f"'{role}' 세션이 끊겼고 저장된 로그인 정보가 없습니다 — run.bat 화면 '준비 상태'에서 "
            f"'{role}' 아이디·비밀번호를 넣거나 save_login --as {role} 로 직접 로그인하세요.")
    login, password = found
    limit = int(settings.get("web.admin_relogin_max", ADMIN_MAX) or ADMIN_MAX)   # 경고 문구의 기준 횟수(더는 멈추지 않음)
    total_limit = admin_total_limit(role, settings)
    if role in SHARED_ROLES and _SUCCESS.get(role, 0) >= total_limit:
        raise PreconditionNotMet(
            f"'{role}' 을(를) 이 실행에서 {_SUCCESS.get(role, 0)}번 다시 로그인해 더 하지 않음(지금까지 허용 {total_limit}번 — "
            f"세션 {settings.get('web.admin_session_minutes', 20)}분마다 1번 꼴보다 잦음 · 서버 세션 시간 확인).")
    stop = blocked(state_path, role)
    if stop and _changed_since(stop, credentials.written_at(base_url, role)):
        # 멈춘 뒤 화면에서 새로 넣었다 → 풀고 한 번 해 본다(10/20 — 푸는 쪽이 프로그램 화면 서버에만 있어,
        # run.bat 을 다시 켜기 전엔 [바꾸기]를 눌러도 안 풀렸다. 이제 저장 시각으로 여기서 직접 가린다)
        log.info("'%s' 로그인 정보가 멈춘 뒤 새로 저장됐습니다 — 멈춤을 풀고 다시 시도합니다.", role)
        clear_block(state_path, role)
        stop = None
    if stop and stop.get("login") == login:
        # ★ 한 번 틀린 뒤엔 **다시 시도하지 않는다** — 사람이 화면에서 새로 넣을 때까지(계정 잠금 방지)
        raise PreconditionNotMet(
            f"'{role}' 자동 로그인을 멈춰 두었습니다(아이디 {login}, {stop.get('at')} 실패: {stop.get('reason')}). "
            "run.bat 화면 '준비 상태' 2단계에서 비밀번호를 다시 넣고 [바꾸기]를 누르세요.")

    import time as _tm
    laps: list[str] = []   # ★ 12/14 사용자 '로그인이 오래 걸림' — 단계별 초(어디가 느린지)
    t_lap = [_tm.monotonic()]

    def lap(what: str) -> None:
        now = _tm.monotonic()
        laps.append(f"{what} {now - t_lap[0]:.0f}")
        t_lap[0] = now

    context = browser.new_context(base_url=base_url,
                                  ignore_https_errors=bool(settings.get("web.ignore_https_errors", True)))
    context.set_default_timeout(float(settings.get("web.timeout", 15000)))
    alerts: list[str] = []

    def on_dialog(d: Any) -> None:
        alerts.append(d.message[:200])
        try:
            d.accept()
        except Exception:
            pass

    context.on("page", lambda p: p.on("dialog", on_dialog))   # new_page 에도 불린다(두 번 걸지 않는다)
    page = context.new_page()
    lap("창")
    ok = False
    submitted = False
    step = "첫 화면 열기"   # 실패하면 어느 단계였는지 남긴다(10/21 — 'TimeoutError'만 남아 원인을 못 봤다)
    try:
        prime_domain(page, base_url)   # 첫 화면 '/' 대신 — 서버가 쿠키 없는 접속을 httpss:// 로 보내는 결함 우회(10/21)
        lap("첫 화면")
        form = page.locator(LOGIN_FORM)
        step = "로그인 칸(#id) 나타남"
        form.locator("#id").wait_for(state="attached", timeout=15000)
        # ★ 10/20 실측(200.5·200.7 같음): 로그인 칸은 **숨은 팝업 #modalSignUpSm 안**에 있다(display:none).
        #   '보일 때까지' 기다리다 15초가 다 돼 TimeoutError — 첫 구현이 두 서버 모두 이걸로 실패했다.
        #   화면의 Bootstrap 팝업을 열면 칸이 보인다(같은 측정). 그래서 팝업부터 연다.
        if not form.locator("#id").is_visible():
            step = "로그인 팝업 열기"
            page.evaluate(f"() => window.jQuery && jQuery('{LOGIN_MODAL}').modal('show')")
        step = "로그인 칸 보임"
        form.locator("#id").wait_for(state="visible", timeout=10000)
        step = "아이디·비밀번호 넣고 로그인"
        form.locator("#id").fill(login)
        form.locator("#pass").fill(password)
        form.locator("button.btn-next").first.evaluate("e => e.click()")   # DOM click(onsubmit=loginCheck)
        submitted = True   # 여기부터 실패하면 '비밀번호를 보냈는데 안 됨' — 멈춤 대상
        lap("로그인 칸")
        try:
            page.wait_for_url(lambda u: not _still_login_page(u), timeout=15000)
        except Exception:
            laps.append("(도착 기다림 15초 넘김)")
        lap("도착")
        if role == "admin":   # 콘솔 세션을 잡는다(같은 화면 로그인 → 콘솔로 들어가야 storage 에 담김)
            # ★ 11/30 200.5 Win10: 로그인 뒤 이미 콘솔(/adminsvc/index/index.jsp)에 와 있는데 같은 주소를 또 열다 15초를 넘겨
            #   TimeoutError → 성공한 로그인을 실패로 보고 자동 로그인을 멈춰 관리자 테스트가 줄줄이 건너뜀 → 와 있으면 안 연다
            if not _in_admin_console(page.url, base_url):
                step = "관리자 콘솔 열기"
                page.goto(base_url + ADMIN_HOME, wait_until="domcontentloaded")
                lap("콘솔")
            ok = _in_admin_console(page.url, base_url)
        else:
            ok = not _still_login_page(page.url) and page.locator("input[type=password]").count() == 0
        landed = page.url.replace(base_url, "") or "/"
    except Exception as exc:
        landed = f"(오류 {type(exc).__name__} — 단계 '{step}')"
        diag = _diagnose(page)
        log.warning("'%s' 자동 로그인 — '%s' 단계에서 %s · 화면 %s · 걸린 초 %s", role, step, type(exc).__name__, diag,
                    " · ".join(laps))
        landed += f" 화면 {diag}"
        # ★ 11/30: 비밀번호를 보낸 뒤 화면이 늦었을 뿐 **이미 로그인된 화면**이면 성공으로 본다(아래에서 세션 저장)
        if submitted and _logged_in_screen(role, diag, base_url):
            log.info("'%s' 자동 로그인 — '%s' 단계가 시간 초과였지만 이미 로그인된 화면(%s)이라 성공으로 봅니다.",
                     role, step, diag.get("url"))
            ok = True
            landed = str(diag.get("url") or "").replace(base_url, "") or "/"
    if not ok:
        # ★ 11/30: 멈춤(다시 안 함)은 **비밀번호 탓일 때만** — 알림(틀린 비밀번호·잠김 등)이 떴거나 로그인 화면에 그대로 남았을 때.
        #   비밀번호를 보낸 뒤 다른 화면에서 시간 초과(서버가 느림)는 계정 잠금과 상관없어 멈추지 않는다(다음에 다시 시도).
        #   화면 주소는 닫기 **전에** 읽는다(닫은 뒤엔 모름 → 예전처럼 멈춤)
        try:
            on_login = _still_login_page(str(page.url or "")) or page.locator("input[type=password]").count() > 0
        except Exception:   # noqa: BLE001 - 못 읽으면 예전처럼(안전하게) 멈춘다
            on_login = True
        blocking = submitted and bool(alerts or on_login)
        context.close()
        if blocking:
            import time as _t
            _set_block(state_path, role, {"login": login, "at": _t.strftime("%m/%d %H:%M"), "at_ts": _t.time(),
                                          "cred_written": credentials.written_at(base_url, role),
                                          "reason": (alerts[0] if alerts else f"로그인 화면에 남음({landed})")[:160]})
        # ★ 비밀번호는 넣지 않는다. 알림 문구(틀린 비밀번호·잠김 등)와 도착 주소만
        raise PreconditionNotMet(
            f"'{role}' 자동 로그인 실패(아이디 {login}) — 도착 {landed} · 알림 {alerts or '없음'}. "
            + ("이 역할은 비밀번호를 다시 넣을 때까지 자동 로그인을 멈춥니다(계정 잠금 방지)." if blocking
               else "비밀번호를 보낸 뒤 화면이 늦어 확인 못 했습니다(비밀번호 탓 아님) — 다음에 다시 시도합니다." if submitted
               else "로그인 화면이 안 열려 비밀번호는 보내지 않았습니다 — 다음 실행에서 다시 시도합니다."))
    state_path.parent.mkdir(parents=True, exist_ok=True)
    context.storage_state(path=str(state_path))
    clear_block(state_path, role)
    lap("저장")
    log.info("'%s' 자동 로그인 성공(아이디 %s) → %s 저장 · 도착 %s · 알림 %s · 걸린 초 %s",
             role, login, state_path.name, landed, alerts or "없음", " · ".join(laps))
    _SUCCESS[role] = _SUCCESS.get(role, 0) + 1
    if role not in _FIRST_AT:
        import time as _t
        _FIRST_AT[role] = _t.monotonic()
    if role in SHARED_ROLES:
        pushed = pushed_other(alerts, _my_ips(base_url))
        last = " ".join(next((a for a in alerts if "IP" in a), "").split())[:120]
        if pushed is False:   # 직전 로그인이 이 PC — 우리 세션이 시간 만료로 끊긴 것. 한도에 안 센다
            log.info("'%s' 다시 로그인(이 실행 %d번째) — 직전 로그인도 이 PC 라 시간 만료로 봄(한도에 안 셈). %s",
                     role, _SUCCESS[role], last)
        else:
            _PUSHED[role] = _PUSHED.get(role, 0) + 1
            if _SUCCESS[role] >= 2:
                # ★ 12/02 사용자: admin 은 여러 곳에서 동시에 로그인된다(11/27) — 다른 PC 가 밀려나지 않으니 '사람 필요'로 띄우지 않고
                #   기록만(전엔 WARNING + '사람이 확인' 문구라 실행 화면이 '⚠ 사람 필요'로 끝났다 — 12/02 자가승인 10개 다 통과인데)
                log.info("'%s' 다시 로그인(이 실행 %d번째) — 직전 로그인은 다른 PC(%d번째). 동시 로그인이 돼 그쪽은 안 끊김. %s",
                         role, _SUCCESS[role], _PUSHED[role], last or "(알림에 IP 없음)")
    return context
