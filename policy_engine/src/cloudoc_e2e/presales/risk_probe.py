"""위험 측정 - 시험 PC 쪽. 정책을 바꾸지 않고, 차단 전·차단 중·되돌린 뒤에 같은 항목을 재서 비교한다.

저장이 막히면 측정 결과도 저장되지 않을 수 있다. 그래서 결과와 캡처를 메모리에 들고 있다가 단계마다 저장을 시도하고,
되돌린 뒤 한 번 더 저장한다. 어느 단계에서 어디에 저장됐는지도 측정 결과다.
"""
from __future__ import annotations

import io
import json
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from ..core.errors import TimeoutExpiredError
from ..core.waits import wait_until

BLACK = 0.8   # 창 자리에서 이 비율 이상이 검으면 '검게 찍힘'(test_screen_capture_control 과 같은 기준)
CASES = {"capture": "화면 캡처 금지", "save": "로컬저장금지"}
APPS = {"word": "Word", "excel": "Excel", "ppt": "PowerPoint"}


def attempt(fn: Callable[[], Any], timeout: float) -> dict:
    """멈출 수 있는 일을 따로 돌린다 → {ok, value | error, seconds}. 시간이 넘으면 기다리지 않고 '멈춤'으로 적는다."""
    box: dict[str, Any] = {}

    def work() -> None:
        try:
            box["value"] = fn()
        except Exception as exc:   # noqa: BLE001 - 무엇으로 막혔는지가 측정 결과
            box["error"] = f"{type(exc).__name__}: {' '.join(str(exc).split())}"[:300]
    t0 = time.monotonic()
    th = threading.Thread(target=work, daemon=True)
    th.start()
    th.join(timeout)
    took = round(time.monotonic() - t0, 1)
    if th.is_alive():
        return {"ok": False, "error": f"{timeout:g}초 안에 끝나지 않음", "hung": True, "seconds": took}
    return {"ok": "error" not in box, "seconds": took, **box}


def write_file(path: Path) -> dict:
    """새 파일을 쓰고 다시 읽는다. 이미 있는 파일은 건드리지 않는다."""
    def go() -> str:
        text = "presales risk probe " + datetime.now().isoformat()
        with path.open("x", encoding="utf-8") as f:
            f.write(text)
        if path.read_text(encoding="utf-8") != text:
            raise OSError("쓴 내용과 읽은 내용이 다름")
        return str(path)
    return attempt(go, 20)


def black_ratio(img: Any) -> float:
    hist = img.convert("L").histogram()
    return round(sum(hist[:16]) / max(1, sum(hist)), 3)


def png(img: Any) -> bytes:
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


# --------------------------------------------------------------------------
# 실제 PC
# --------------------------------------------------------------------------
class Pc:
    """이 PC를 만지는 일을 모두 여기 둔다. 검사에서는 같은 이름의 가짜로 바꾼다."""

    def __init__(self, settings: Any, locators: Any):
        self.settings, self.locators = settings, locators

    def agent_servers(self, seconds: int = 12) -> list[str]:
        """ClouDoc 에이전트가 연결한 서버 주소. 에이전트는 필요할 때만 잠깐 붙어서 seconds 동안 보일 때까지 본다."""
        import subprocess

        cmd = (rf"$end=(Get-Date).AddSeconds({int(seconds)}); do {{ " + r"$i=(Get-Process | Where-Object { $_.Path -match '\\NetID\\' -or $_.Name -eq 'PlusDrive' }).Id; $a=@(Get-NetTCPConnection -State Established -ErrorAction SilentlyContinue | "
               r"Where-Object { $i -contains $_.OwningProcess } | ForEach-Object { $_.RemoteAddress } | "
               r"Where-Object { $_ -notmatch '^(127\.|::1|0\.)' } | Sort-Object -Unique); if (!$a) { Start-Sleep -Milliseconds 100 } } while (!$a -and (Get-Date) -lt $end); $a")
        r = subprocess.run(["powershell", "-NoProfile", "-Command", cmd], capture_output=True, text=True, timeout=30,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return [x.strip() for x in r.stdout.splitlines() if x.strip() and not x.startswith(("127.", "::1", "0."))]

    def docbox(self) -> Path | None:
        from ..drives import find_drive

        d = find_drive("개인문서함")
        return Path(d.root) if d else None

    def apps(self) -> list[str]:
        from .. import office

        return [a for a in APPS if office.installed(a)]

    def refresh(self) -> str:
        """트레이 '정책 새로고침'. 안 되면 사람이 누르도록 이유를 돌려준다."""
        from ..windows.pages.tray import TrayPage
        from ..windows.uia_driver import UiaDriver

        try:
            TrayPage(UiaDriver(self.settings, self.locators), self.settings).refresh_policy()
            return ""
        except Exception as exc:   # noqa: BLE001
            return f"{type(exc).__name__}: {' '.join(str(exc).split())}"[:200]

    def screen(self) -> bytes:
        from PIL import ImageGrab

        return png(ImageGrab.grab(all_screens=True))

    def windows(self) -> dict[int, str]:
        """보이는 최상위 창 {핸들: '제목 | 글자'} - 새로 뜬 경고를 찾으려고."""
        import win32gui

        out: dict[int, str] = {}

        def each(h: int, _: Any) -> bool:
            if win32gui.IsWindowVisible(h) and win32gui.GetWindowText(h):
                texts: list[str] = []
                if win32gui.GetClassName(h) == "#32770":
                    win32gui.EnumChildWindows(h, lambda c, _x: texts.append(win32gui.GetWindowText(c)) or True, None)
                out[h] = " | ".join(t for t in [win32gui.GetWindowText(h), *texts] if t)[:200]
            return True
        win32gui.EnumWindows(each, None)
        return out

    def close_popups(self) -> list[str]:
        from ..windows.agent_popups import close_info_popups

        return [f"{p['title']}: {p['text']}"[:200] for p in close_info_popups("위험 측정")]

    def view(self, app: str, seconds: float, until_black: bool, press: bool = False) -> dict:
        """Office 창을 띄워 캡처한다 → {window, black, affinity, black_at, image}. press 면 창이 떠 있는 동안 Print Screen 도 누른다."""
        import ctypes

        import win32gui
        from PIL import ImageGrab

        from .. import office

        last: dict[str, Any] = {}
        streak = [0]

        def look(h: int, t: float) -> dict:
            aff = ctypes.c_uint(0)
            got = ctypes.windll.user32.GetWindowDisplayAffinity(h, ctypes.byref(aff))
            try:
                win32gui.SetForegroundWindow(h)
            except Exception:   # noqa: BLE001 - 앞으로 못 와도 캡처는 한다
                pass
            left, top, right, bottom = win32gui.GetWindowRect(h)
            img = ImageGrab.grab(bbox=(left + 8, top + 40, right - 8, bottom - 8), all_screens=True)
            ratio = black_ratio(img)
            streak[0] = streak[0] + 1 if ratio >= BLACK and t >= 1 else 0   # 막 뜬 창은 아직 안 그려져 검을 수 있다
            hit = bool(aff.value) or streak[0] >= 3
            last.update(black=ratio, affinity=int(aff.value) if got else None, foreground=win32gui.GetForegroundWindow() == h, image=png(img))
            if hit and "black_at" not in last:
                last["black_at"] = round(t, 1)
            if press and t >= seconds - 1.5:   # 창이 떠 있는 동안, 마지막에 한 번 - 캡처 도구가 화면을 덮으므로 그 뒤로는 안 잰다
                last["prtsc"] = self._press_print_screen()
                return {"hit": hit, "done": True}
            return {"hit": hit}
        res = office.hold_visible(app, look, stop=lambda r: r.get("done") or until_black and r["hit"], max_seconds=seconds, text="RISK-PROBE")
        if res.get("error") or not last:
            raise RuntimeError(res.get("error") or "창을 관찰하지 못함")
        return last

    def _press_print_screen(self) -> dict:
        from pywinauto import keyboard

        before = set(self.windows())
        keyboard.send_keys("{PRTSC}")
        try:
            new = wait_until(lambda: [t for h, t in self.windows().items() if h not in before], timeout=5, poll=0.3, description="Print Screen 뒤 새 창")
        except TimeoutExpiredError:
            new = []
        shot = self.screen()
        keyboard.send_keys("{ESC}")   # Windows 캡처 도구가 떴으면 닫는다
        return {"new_windows": new, "closed": self.close_popups(), "image": shot}

    def browser(self, url: str) -> dict:
        """브라우저를 새로 켜고 서버의 첫 화면을 연다(로그인하지 않는다) → {title, image(브라우저가 만든 캡처), screen(화면 캡처)}."""
        from playwright.sync_api import sync_playwright

        from ..web.session import launch_with_fallback

        with sync_playwright() as pw:
            b = launch_with_fallback(self.settings, lambda ch: pw.chromium.launch(headless=False, **({"channel": ch} if ch else {})))
            try:
                page = b.new_page()
                r = page.goto(url, wait_until="load", timeout=20000)
                page.bring_to_front()
                return {"title": page.title(), "status": r.status if r else None, "image": page.screenshot(), "screen": self.screen()}
            finally:
                b.close()

    def word_save(self, path: Path) -> str:
        from .. import office

        office.create("word", path, "RISK-PROBE", timeout=40)
        if not path.is_file() or not path.stat().st_size:
            raise OSError("저장 명령은 끝났지만 파일이 없음")
        return str(path)


# --------------------------------------------------------------------------
# 측정
# --------------------------------------------------------------------------
class Probe:
    def __init__(self, pc: Any, case: str, url: str, folders: dict[str, Path], out: Path, say: Callable[[str], None], ask: Callable[[str], str],
                 poll: float = 3.0, limits: tuple[float, float] = (120, 180)):
        """folders = 저장을 시험할 폴더 {이름: 이미 있는 폴더}. limits = (차단, 해제)를 기다리는 초."""
        self.pc, self.case, self.url, self.folders, self.out = pc, case, url, folders, out
        self._print, self.ask, self.poll, self.limits = say, ask, poll, limits
        self.stamp = datetime.now().strftime("%m%d%H%M%S")
        self.made: list[Path] = []
        self.images: dict[str, bytes] = {}
        self.data: dict[str, Any] = {"case": case, "name": CASES[case], "server": url, "started": datetime.now().isoformat(timespec="seconds"),
                                     "stages": {}, "saved": {}}
        self._n = 0

    def say(self, text: str) -> None:
        """화면에 보이고 결과에도 남긴다(어디까지 갔는지 나중에 보려고)."""
        self.data.setdefault("log", []).append(f"{datetime.now():%H:%M:%S} {text}")
        self._print(text)

    # 파일 ---------------------------------------------------------------
    def _new(self, folder: Path, suffix: str) -> Path:
        self._n += 1
        p = folder / f"risk_probe_{self.stamp}_{self._n:03d}{suffix}"
        self.made.append(p)
        return p

    def _strip(self, value: Any, name: str) -> Any:
        """결과에서 그림을 떼어 images 에 두고 파일 이름만 남긴다."""
        if isinstance(value, bytes):
            self.images[name + ".png"] = value
            return name + ".png"
        if isinstance(value, dict):
            return {k: self._strip(v, f"{name}_{k}") for k, v in value.items()}
        return value

    def save(self, stage: str) -> dict[str, dict]:
        """지금까지의 결과를 저장해 본다. 막혀도 멈추지 않는다."""
        got = {}
        for name, folder in {"결과 폴더": self.out, **({"개인문서함": self.box} if self.box else {})}.items():
            def go(folder: Path = folder, name: str = name) -> int:
                target = folder if name == "결과 폴더" else folder / f"risk_probe_{self.stamp}"
                target.mkdir(parents=True, exist_ok=True)
                for file, body in self.images.items():
                    (target / file).write_bytes(body)
                (target / "result.json").write_text(json.dumps(self.data, ensure_ascii=False, indent=1), encoding="utf-8")
                return len(self.images) + 1
            got[name] = attempt(go, 30)
        self.data["saved"][stage] = got
        return got

    # 한 단계 -------------------------------------------------------------
    def stage(self, name: str) -> dict:
        self.say(f"[{name}] 측정 중")
        got: dict[str, Any] = {"at": datetime.now().isoformat(timespec="seconds"), "screen": attempt(self.pc.screen, 15)}
        if self.case == "capture":
            for i, app in enumerate(self.installed):
                got[app] = attempt(lambda app=app, i=i: self.pc.view(app, 6, False, press=i == 0), 60)
        else:
            for label, folder in {**self.folders, **({"개인문서함": self.box} if self.box else {})}.items():
                got["쓰기: " + label] = write_file(self._new(folder, ".txt"))
            if "word" in self.installed:
                before = set(self.pc.windows())
                path = self._new(self.folders["C: 시험 폴더"], ".docx")
                got["Word 저장"] = attempt(lambda: self.pc.word_save(path), 60)
                got["Word 저장"]["new_windows"] = [t for h, t in self.pc.windows().items() if h not in before]
        got["browser"] = attempt(lambda: self.pc.browser(self.url), 60)
        got["popups"] = attempt(self.pc.close_popups, 20)
        self.data["stages"][name] = self._strip(got, name)
        saved = self.save(name)
        self.say(f"[{name}] 끝. 저장: " + ", ".join(f"{k} {'됨' if v['ok'] else '안 됨'}" for k, v in saved.items()))
        return self.data["stages"][name]

    def blocked(self) -> bool:
        """지금 차단이 보이는가. 도구 자체의 쓰기가 막혔거나 Word 저장·캡처가 막혔으면 참."""
        if self.case == "capture":
            r = attempt(lambda: self.pc.view(self.installed[0], 10, True), 60)
            if not r["ok"]:
                raise RuntimeError(r["error"])
            return "black_at" in r["value"]
        folder = self.folders["C: 시험 폴더"]
        if not write_file(self._new(folder, ".txt"))["ok"]:
            return True
        return "word" in self.installed and not attempt(lambda: self.pc.word_save(self._new(folder, ".docx")), 60)["ok"]

    def wait_for(self, want: bool, limit: float) -> dict:
        """정책 새로고침을 하면서 차단(또는 해제)이 보일 때까지 기다린다."""
        t0, last, notes, tries = time.monotonic(), [-1e9], [], [0]
        what = "차단" if want else "해제"
        how = "Office 창이 떴다 닫힙니다" if self.case == "capture" else "시험 파일을 저장해 봅니다"
        self.say(f"{what} 확인을 시작합니다. 최대 {limit:g}초, {how}. 화면에 경고가 안 떠도 정상입니다.")

        def look() -> bool:
            if time.monotonic() - last[0] >= 30:
                last[0] = time.monotonic()
                self.say("정책 새로고침 하는 중...")
                if why := self.pc.refresh():
                    notes.append(why)
                    self.say("정책 새로고침이 안 됩니다. 트레이의 ClouDoc 아이콘을 우클릭해 '정책 새로고침'을 눌러 주세요.")
            tries[0] += 1
            try:
                now = self.blocked()
            except RuntimeError as exc:
                notes.append(str(exc))
                self.say(f"{tries[0]}번째 확인을 못 함: {exc}")
                return False
            self.say(f"{tries[0]}번째 확인: {'막혀 있음' if now else '안 막혀 있음'} ({time.monotonic() - t0:.0f}초)")
            return now is want
        try:
            wait_until(look, timeout=limit, poll=self.poll, description="정책 반영")
            seen = True
        except TimeoutExpiredError:
            seen = False
        return {"seen": seen, "seconds": round(time.monotonic() - t0, 1), "notes": notes[:5]}

    # 전체 ----------------------------------------------------------------
    def ready(self) -> list[str]:
        """시작하면 안 되는 이유."""
        import socket
        from urllib.parse import urlparse

        bad = []
        host = urlparse(self.url).hostname or ""
        try:
            address = socket.gethostbyname(host)
        except OSError:
            address = host
        servers = attempt(self.pc.agent_servers, 40)
        if address not in (servers.get("value") or []):
            bad.append(f"이 PC의 ClouDoc 에이전트가 {host}에 연결돼 있지 않아요(지금: {', '.join(servers.get('value') or []) or servers.get('error') or '연결 없음'}).")
        self.box = self.pc.docbox()
        self.installed = self.pc.apps()
        if self.case == "capture" and not self.installed:
            bad.append("Word·Excel·PowerPoint 가 없어 화면 캡처 금지를 잴 수 없어요.")
        return bad

    def run(self) -> bool:
        if bad := self.ready():
            for b in bad:
                self.say("시작하지 않았어요. " + b)
            return False
        self.data["docbox"], self.data["apps"] = str(self.box or "없음"), self.installed
        changed = False
        try:
            self.stage("1_차단 전")
            if self.blocked():
                self.say("시작하지 않았어요. 정책을 바꾸기 전인데 이미 막혀 있어요. 제어 PC에서도 바꾸지 마세요.")
                return False
            self.ask("제어 PC에 '차단 시작'을 알리세요. 제어 PC에 '바꿨습니다'가 나오면 Enter")
            changed = True
            self.data["block"] = self.wait_for(True, self.limits[0])
            self.say("차단이 보입니다." if self.data["block"]["seen"] else "차단이 보이지 않지만 그대로 잽니다.")
            self.stage("2_차단 중")
        finally:
            if changed:
                self._after()
            self.clean()
        return True

    def _after(self) -> None:
        self.ask("측정이 끝났습니다. 제어 PC에서 되돌리세요. 제어 PC에 '되돌렸습니다'가 나오면 Enter")
        self.data["unblock"] = self.wait_for(False, self.limits[1])
        self.say("차단이 풀렸습니다." if self.data["unblock"]["seen"] else "아직 차단이 풀리지 않았어요. 제어 PC의 화면을 확인해 주세요.")
        self.stage("3_되돌린 뒤")
        for line in summary(self.data):
            self.say(line)

    def clean(self) -> None:
        """이 측정이 만든 시험 파일만 지운다."""
        left = []
        for p in self.made:
            try:
                p.unlink(missing_ok=True)
            except OSError:
                left.append(str(p))
        self.data["left_files"] = left
        last = self.save("4_마무리") if self.data["stages"] else {}
        if last and not last["결과 폴더"]["ok"]:
            self.say("결과 폴더에 저장하지 못했어요. 아래 내용을 복사해 두세요.")
            self.say(json.dumps(self.data, ensure_ascii=False))
        if left:
            self.say("지우지 못한 시험 파일: " + ", ".join(left))


def summary(data: dict) -> list[str]:
    """차단 전과 차단 중을 나란히. 판정하지 않고 본 것만 적는다."""
    before, during = data["stages"].get("1_차단 전", {}), data["stages"].get("2_차단 중", {})

    def text(r: dict | None) -> str:
        if not r:
            return "안 잼"
        if not r["ok"]:
            return "안 됨(" + r["error"][:80] + ")"
        v = r.get("value")
        if isinstance(v, dict) and "black" in v:
            return f"{'막힘' if 'black_at' in v else '그대로 찍힘'}(검은 부분 {v['black']:.0%})"
        return "됨"
    names = {**APPS, "screen": "화면 전체 캡처", "browser": "브라우저 열기"}
    out = [f"{data['name']} 차단이 {'보였음' if data.get('block', {}).get('seen') else '보이지 않았음'}"]
    out += [f"{names.get(k, k)}: 차단 전 {text(before.get(k))} → 차단 중 {text(r)}" for k, r in during.items() if isinstance(r, dict) and k != "popups"]
    out += [f"결과 저장({k}): 차단 중 {'됨' if r['ok'] else '안 됨'}" for k, r in data["saved"].get("2_차단 중", {}).items()]
    return out
