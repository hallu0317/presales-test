"""Cloudoc Windows 클라이언트 진입점(Application Facade).

테스트는 이 객체 하나만 받아서 화면 단위 Page Object 로 내려간다.

    cloudoc = CloudocApp.attach(driver, settings)
    cloudoc.explorer.select_file("보고서.docx")
    cloudoc.click_menu("반출 신청")
    dialog = cloudoc.export_request_dialog()
"""

from __future__ import annotations

import re
import time
from typing import Any

from ..config import Settings
from ..core.errors import AppNotFoundError, ElementNotFoundError, PreconditionNotMet
from ..core.logging_setup import get_logger
from ..drives import describe_mounted, require_letter_mounted, resolve_path
from .element import UiaElement
from .pages.context_menu import ContextMenu
from .pages.explorer_page import ExplorerPage
from .pages.export_request_dialog import ExportRequestDialog
from .pages.tray import TrayPage
from .uia_driver import UiaDriver

log = get_logger("app")


class CloudocApp:
    def __init__(self, driver: UiaDriver, settings: Settings, window: UiaElement):
        self.driver = driver
        self.settings = settings
        self.window = window
        driver.window_root = window
        self.explorer = ExplorerPage(driver, settings, window)
        self.explorer.menu_guard = self._cloudoc_menu_guard

    # --- 우클릭 메뉴에서 cloudoc 항목이 통째로 빠졌을 때(11/20) ---------------------------------------
    # 10/22·11/09·11/10·11/16·11/20 실측: 문서함 파일 우클릭에 cloudoc 항목이 하나도 없는 채 새로고침으로 안 돌아오고,
    # 에이전트를 껐다 켜면 돌아왔다(11/20 사용자: 껐다 켜니 다시 나옴 - 기록은 하되 테스트는 이어 가게).
    # 전엔 폴더 관리 두 곳에만 있어 반출 등은 15분 동안 같은 이유로 Fail 이 쌓였다 → 메뉴를 여는 공통 자리에서 한다.
    #: 늘 붙는 cloudoc 항목 - 등급 권한으로 반출·DRM·링크만 빠지는 건 정상이고 그때도 이 중 몇은 남는다
    CLOUDOC_MENU_MARKS = ("파일 관리(", "폴더 관리(", "파일 검색(", "다운로드(", "UNC 복사(", "대용량 서버 작업(", "반출 신청(")
    #: 한 실행(파이썬 하나)에서 에이전트를 껐다 켜는 상한 - 더 나오면 멈추고 사람에게(CLAUDE.md 반복 상한)
    AGENT_RESTART_CAP = 3
    #: 껐다 켠 기록 - 실행 끝에 run.json metadata.agent_restarts 로 남는다(conftest)
    agent_restarts: list[dict] = []

    @classmethod
    def menu_has_cloudoc(cls, names: list[str]) -> bool:
        return any(m in (n or "") for n in names for m in cls.CLOUDOC_MENU_MARKS)

    def _on_store_drive(self) -> bool:
        """지금 탐색기 창이 설정 문서함(windows.app.explorer_path)과 같은 드라이브를 보고 있나 - 로컬 디스크 파일은 원래 cloudoc 항목이 없다."""
        store = str(self.settings.get("windows.app.explorer_path") or "")
        drive = re.match(r"^([A-Za-z]:)", store)
        if not drive:
            return False
        here = self._shell_window_paths().get(self._handle_of(self.window), "")
        return here.upper().startswith(drive.group(1).upper())

    def _cloudoc_menu_guard(self, menu: ContextMenu, target: UiaElement) -> ContextMenu:
        names = menu.item_names()
        if self.menu_has_cloudoc(names) or not self._on_store_drive():
            return menu
        try:
            name = (target.window_text() or "").strip()
        except Exception:
            name = ""
        here = self._shell_window_paths().get(self._handle_of(self.window), "")
        log.warning("[cloudoc 메뉴 없음] %s 우클릭에 cloudoc 항목이 하나도 없음: %s - 새로고침하며 30초 다시 봅니다", name or "?", names)
        event = {"at": time.strftime("%H:%M:%S"), "file": name, "folder": here, "menu": names}
        menu.close()

        def reopen(explorer) -> ContextMenu | None:
            try:
                explorer.refresh(want=name or None)
                item = explorer.select_file(name)
                return explorer.open_context_menu_raw(item)
            except Exception as exc:
                log.warning("[cloudoc 메뉴 없음] 다시 열기 실패: %s", exc)
                return None

        end = time.monotonic() + 30.0
        while name and time.monotonic() < end:
            again = reopen(self.explorer)
            if again is not None and self.menu_has_cloudoc(again.item_names()):
                event["recovered"] = "새로고침"
                log.warning("[cloudoc 메뉴 없음] 새로고침 뒤 돌아옴")
                self.agent_restarts.append(event)
                return again
            if again is not None:
                again.close()
        if not name:   # 다시 고를 이름을 못 읽음 - 손대지 않고 그 항목 메뉴를 그대로(판정은 테스트가)
            return self.explorer.open_context_menu_raw(target)
        done = [e for e in self.agent_restarts if e.get("restart")]
        if len(done) >= self.AGENT_RESTART_CAP:
            event.update(recovered=False, note=f"이번 실행에서 이미 {len(done)}번 껐다 켬 - 더 하지 않음(사람 확인 필요)")
            log.error("[cloudoc 메뉴 없음] %s", event["note"])
            self.agent_restarts.append(event)
            raise PreconditionNotMet(f"문서함 파일 우클릭에 cloudoc 항목이 통째로 없음 - {event['note']}. 에이전트를 껐다 켜 주세요")
        log.warning("[에이전트 다시 켜기] cloudoc 메뉴가 30초 동안 안 돌아옴 - 트레이 [종료] 뒤 다시 로그인(채워진 값 그대로)")
        rs = self.tray.restart_agent()
        event["restart"] = rs
        log.warning("[에이전트 다시 켜기] 결과: %s", rs)
        again = None
        if rs.get("connected"):
            again = reopen(self.explorer)
            if again is None and here:
                # 다시 붙으며 탐색기 창이 끊긴 적이 있다(11/16 144659) - 그 폴더로 탐색기를 다시 열고 이 앱이 그 창을 쓴다
                try:
                    fresh = CloudocApp.attach(self.driver, self.settings.override({"windows.app.explorer_path": here}))
                    self.window, self.explorer = fresh.window, fresh.explorer
                    self.driver.window_root = fresh.window
                    self.explorer.menu_guard = self._cloudoc_menu_guard
                    again = reopen(self.explorer)
                except Exception as exc:
                    log.warning("[에이전트 다시 켜기] 탐색기 다시 열기 실패: %s", exc)
        event["recovered"] = bool(again is not None and self.menu_has_cloudoc(again.item_names()))
        log.warning("[에이전트 다시 켜기] cloudoc 메뉴 %s", "돌아옴 - 테스트를 이어 갑니다" if event["recovered"] else "여전히 없음")
        self.agent_restarts.append(event)
        if not event["recovered"]:
            if again is not None:
                again.close()
            # 제품 동작 판정이 아니라 이 PC 의 에이전트 상태 - Fail 을 쌓지 않고 이유를 남겨 건너뛴다(11/20 실행: 15분 동안 Fail 14)
            raise PreconditionNotMet(f"문서함 파일 우클릭에 cloudoc 항목이 통째로 없음 - 에이전트를 껐다 켜도 안 돌아옴"
                                     f"(다시 붙음 {rs.get('connected')}{', ' + str(rs.get('reason') or rs.get('error')) if not rs.get('connected') else ''})")
        return again

    # --- 연결 --------------------------------------------------------------
    @classmethod
    def attach(cls, driver: UiaDriver, settings: Settings) -> "CloudocApp":
        """실행 중인 Cloudoc 창에 붙는다. 없으면 launch_path 로 기동을 시도한다."""
        # 드라이브 문자는 장비마다 다르다. 볼륨 이름으로 적힌 경로를 먼저 실제
        # 경로로 바꿔 두면 이후 로직은 전부 그대로 동작한다.
        settings = cls._resolve_paths(settings)
        window = cls._find_window(driver, settings)
        if window is None:
            wait = float(settings.get("windows.app.launch_timeout", 30))
            # 1) 보안 드라이브 폴더를 탐색기로 직접 연다(파일 탐색기 배포판).
            explorer_path = str(settings.get("windows.app.explorer_path") or "").strip()
            if explorer_path:
                cls._open_explorer(explorer_path)
                window = cls._find_window(driver, settings, timeout=wait)
            # 2) 자체 탐색기 앱 배포판이면 실행 파일을 띄운다.
            if window is None:
                launch_path = str(settings.get("windows.app.launch_path") or "").strip()
                if launch_path:
                    cls._launch(launch_path, settings)
                    window = cls._find_window(driver, settings, timeout=wait)
        if window is None:
            raise AppNotFoundError(
                "Cloudoc 탐색기 창을 찾지 못했습니다.\n"
                f"  window_title_re = {settings.get('windows.app.window_title_re')!r}\n"
                f"  explorer_path   = {settings.get('windows.app.explorer_path')!r}"
                f"  -> 창 제목에 {cls._expected_title_tokens(settings)!r} 중 하나가 있어야 합니다\n"
                f"  process         = {settings.get('windows.app.process')!r}\n"
                f"현재 마운트된 드라이브: {describe_mounted()}\n"
                "현재 최상위 창 목록:\n" + driver.dump_desktop_windows()
            )
        log.info("Cloudoc 창에 연결했습니다: %r", window.name)
        return cls(driver, settings, window)

    @classmethod
    def _find_window(
        cls,
        driver: UiaDriver,
        settings: Settings,
        timeout: float | None = None,
    ) -> UiaElement | None:
        if timeout is None:
            timeout = float(settings.get("windows.app.attach_timeout", 5))
        title_re = str(settings.get("windows.app.window_title_re") or ".*Cloudoc.*")

        # ★ "탐색기 창 아무거나" 가 아니라 "대상 문서함 창" 이 뜰 때까지 기다린다.
        #   실측 사고(2026-09-15): FAQ 창이 이미 떠 있으면 find_all 이 그걸 찾고
        #   즉시 리턴해서, 정작 Z: 창을 여는 데 준 launch_timeout(30s)이 무의미했다.
        #   대상 창 선택까지 한 번의 폴링 안에서 판정해야 열리기를 기다린다.
        def locate() -> UiaElement | None:
            candidates = driver.find_all(
                "explorer.window", timeout=0.0, minimum=0, app_title_re=title_re
            )
            return cls._match_target(candidates, settings)

        try:
            return driver.wait_for(
                locate, timeout=timeout, description="대상 문서함 탐색기 창"
            )
        except Exception:
            return None

    @classmethod
    def _match_target(
        cls, candidates: list[UiaElement], settings: Settings
    ) -> UiaElement | None:
        pid = cls._resolve_pid(settings)
        if pid is not None:
            matched = [
                c for c in candidates if getattr(c.element_info, "process_id", None) == pid
            ]
            if matched:
                candidates = matched
            else:
                log.warning("프로세스 %s 에 해당하는 창이 없어 제목 기준으로만 매칭합니다.", pid)

        return cls._select_target_window(candidates, settings)

    @staticmethod
    def _resolve_paths(settings: Settings) -> Settings:
        """볼륨 이름으로 적힌 경로를 실제 드라이브 경로로 바꾼 설정을 돌려준다.

        `"개인문서함"` -> `"Z:\\"`, `"부서문서함\\NETIDQA"` -> `"X:\\NETIDQA"`.
        드라이브 문자로 시작하면 손대지 않되, 그 드라이브가 안 붙어 있으면 DocumentStoreUnavailable(11/25 —
        탐색기 창을 30초씩 기다리지 않고 바로 알려, conftest 가 에이전트를 다시 로그인시키게).
        """
        spec = str(settings.get("windows.app.explorer_path") or "").strip()
        resolved = resolve_path(spec)
        require_letter_mounted(resolved)
        if resolved == spec:
            return settings
        return settings.override({"windows.app.explorer_path": resolved})

    @staticmethod
    def _target_drive_token(settings: Settings) -> str | None:
        """explorer_path 에서 창 제목에 나타나는 드라이브 표기를 뽑는다. 예: "(Z:)"."""
        match = re.match(r"^([A-Za-z]):", str(settings.get("windows.app.explorer_path") or ""))
        return f"({match.group(1).upper()}:)" if match else None

    @staticmethod
    def _target_folder_name(settings: Settings) -> str | None:
        """하위 폴더를 지정한 경우의 폴더 이름. 예: `X:\\NETIDQA` -> `NETIDQA`.

        문서함 루트가 아니라 하위 폴더를 열면 창 제목에 드라이브 표기가 없다
        (루트는 `개인문서함 (Z:) - 파일 탐색기`, 하위는 `NETIDQA - 파일 탐색기`).
        그래서 폴더 이름으로도 창을 고를 수 있게 한다.
        """
        path = str(settings.get("windows.app.explorer_path") or "").strip().rstrip("\\/")
        if not re.match(r"^[A-Za-z]:", path):
            return None
        # 드라이브 루트("Z:" / "Z:\")는 하위 폴더가 아니다. 폴더 이름이 없다.
        # (버그: 루트에서 leaf 를 뽑으면 "Z:" 가 나와 로그가 폴더='Z:' 로 찍혔다)
        if re.fullmatch(r"[A-Za-z]:", path):
            return None
        leaf = path.split("\\")[-1].split("/")[-1]
        return leaf or None

    @staticmethod
    def _handle_of(element: UiaElement) -> int:
        try:
            return int(element.element_info.handle or 0)
        except Exception:
            return 0

    @staticmethod
    def _shell_window_paths() -> dict[int, str]:
        """열린 탐색기 창마다 {창 핸들: 지금 보고 있는 폴더 경로} — 셸(Shell.Application)에서 읽기만. 실패하면 {}."""
        out: dict[int, str] = {}
        try:
            import pythoncom
            import win32com.client

            pythoncom.CoInitialize()
            for w in win32com.client.Dispatch("Shell.Application").Windows():
                try:
                    path = str(w.Document.Folder.Self.Path)
                except Exception:
                    continue
                # 드라이브·UNC 경로만 '안다'로 친다 — '::{...}' 같은 셸 가상 폴더 이름이면 모름(제목으로 판단)
                if re.match(r"^([A-Za-z]:|\\\\)", path):
                    out[int(w.HWND)] = path
        except Exception as exc:
            log.debug("탐색기 창 경로 읽기 실패: %s", exc)
        return out

    @staticmethod
    def _title_is_folder(title: str | None, folder: str) -> bool:
        """창 제목이 '이 폴더' 의 창인가.

        실측 제목 형식: `"FAQ - 파일 탐색기"` (폴더 이름 + " - " + 앱 이름).

        ★ 접두 일치로 판정하지 않는다. `"FAQ"` 가 `"FAQ_backup - 파일 탐색기"` 를
        집으면 엉뚱한 폴더에서 테스트가 돈다. 구분자 `" - "` 까지 포함해 비교하면
        폴더 이름 안에 `" - "` 가 들어 있어도(예: `"QA - 자동분류"`) 안전하다.
        """
        name = (title or "").strip()
        return name == folder or name.startswith(f"{folder} - ")

    @classmethod
    def _expected_title_tokens(cls, settings: Settings) -> list[str]:
        """창 제목에 있어야 할 후보들(진단 메시지에도 그대로 쓴다)."""
        return [t for t in (cls._target_drive_token(settings), cls._target_folder_name(settings)) if t]

    @classmethod
    def _select_target_window(
        cls, candidates: list[UiaElement], settings: Settings
    ) -> UiaElement | None:
        """탐색기 창 후보 중 대상 문서함의 창을 고른다.

        문서함마다 창 제목이 다르고(개인문서함 (Z:) / TEAMDRIVE (Y:) ...) 관계없는
        탐색기 창이 떠 있을 수도 있다. explorer_path 의 드라이브가 지정돼 있으면
        그 창만 인정한다. 못 찾으면 None 을 돌려 호출자가 해당 폴더를 열게 한다.
        (아무 탐색기 창이나 붙으면 엉뚱한 폴더에서 테스트가 돌아간다)
        """
        if not candidates:
            return None
        token = cls._target_drive_token(settings)
        folder_wanted = cls._target_folder_name(settings)
        if token and folder_wanted:
            # ★ 하위 폴더를 지정했으면 **그 폴더 창만** 인정한다. 드라이브 표기(W:)만 보고 루트 창에 붙으면
            #   엉뚱한 폴더(문서함 전체)에서 파일을 찾느라 몇 분씩 돈다 — 10/19 실측: 'W:\품질보증팀' 설정인데
            #   'NETID (W:) - 파일 탐색기'(루트)에 붙어 F5·재탐색만 10분 넘게 반복했다.
            # ★ 제목만으로는 **같은 이름의 다른 폴더**를 못 가른다 — 10/21 실측: 'W:\RECYCLER\품질보증팀' 창도
            #   제목이 '품질보증팀' 이라 거기 붙어, 새 파일을 못 찾았다(보이는 목록 = 휴지통 안 파일).
            #   그래서 셸이 알려 주는 창의 실제 폴더 경로가 있으면 그것과 맞춘다(읽을 수 없으면 제목만으로).
            titled = [c for c in candidates if cls._title_is_folder(c.name, folder_wanted)]
            if not titled:
                log.debug("하위 폴더 %r 창이 아직 없습니다(후보 %d개).", folder_wanted, len(candidates))
                return None
            want = str(settings.get("windows.app.explorer_path") or "").rstrip("\\").lower()
            paths = cls._shell_window_paths()
            unknown = []
            for c in titled:
                path = paths.get(cls._handle_of(c))
                if path is None:
                    unknown.append(c)
                elif path.rstrip("\\").lower() == want:
                    return c
                else:
                    log.debug("제목은 %r 이지만 실제 폴더가 %r 이라 건너뜁니다.", c.name, path)
            if unknown:
                if paths:
                    log.info("창 실제 경로를 못 읽어 제목으로 골랐습니다: %r", unknown[0].name)
                return unknown[0]
            log.debug("제목이 %r 인 창은 있지만 모두 다른 폴더입니다: %s", folder_wanted,
                      [paths.get(cls._handle_of(c)) for c in titled])
            return None
        if token is None:
            if len(candidates) > 1:
                log.warning(
                    "탐색기 창이 %d개인데 explorer_path 가 없어 첫 번째를 씁니다: %r",
                    len(candidates),
                    candidates[0].name,
                )
            return candidates[0]

        for candidate in candidates:
            if token in (candidate.name or "").upper():
                return candidate

        # 문서함 루트가 아니라 하위 폴더를 연 경우 창 제목에 드라이브 표기가 없다.
        #   루트  "개인문서함 (Z:) - 파일 탐색기"   (실측)
        #   하위  "FAQ - 파일 탐색기"              (실측 2026-09-15, VM)
        # 드라이브 표기로 못 찾았을 때만 폴더 이름으로 한 번 더 본다.
        folder = cls._target_folder_name(settings)
        if folder:
            for candidate in candidates:
                if cls._title_is_folder(candidate.name, folder):
                    log.info("드라이브 표기가 없어 폴더 이름으로 창을 골랐습니다: %r", candidate.name)
                    return candidate

        # 폴링 루프 안에서 매번 호출되므로 debug 로만 남긴다(창이 열리는 동안 반복됨).
        log.debug(
            "%s 문서함 창이 아직 없습니다(후보 %d개, 폴더=%r).", token, len(candidates), folder
        )
        return None

    @staticmethod
    def _resolve_pid(settings: Settings) -> int | None:
        process = str(settings.get("windows.app.process") or "").strip()
        if not process:
            return None
        try:
            from pywinauto.application import Application

            app = Application(backend="uia").connect(path=process, timeout=5)
            return int(app.process)
        except Exception as exc:
            log.warning("프로세스 %r 연결 실패(제목 기준으로 진행): %s", process, exc)
            return None

    @staticmethod
    def _open_explorer(path: str) -> None:
        """보안 드라이브 폴더를 Windows 탐색기로 연다.

        테스트 전에 사람이 창을 열어 둬야 하는 준비 단계를 없애기 위한 것.
        이미 같은 폴더 창이 있으면 탐색기가 알아서 그 창을 활성화한다.
        """
        import subprocess

        log.info("탐색기로 폴더를 엽니다: %s", path)
        subprocess.Popen(["explorer.exe", path])

    @staticmethod
    def _launch(launch_path: str, settings: Settings) -> Any:
        from pywinauto.application import Application

        log.info("Cloudoc 클라이언트를 실행합니다: %s", launch_path)
        return Application(backend="uia").start(
            launch_path,
            timeout=float(settings.get("windows.app.launch_timeout", 30)),
        )

    # --- 화면 전환 ---------------------------------------------------------
    def focus(self) -> "CloudocApp":
        self.window.focus()
        return self

    def click_menu(self, name: str) -> None:
        """열려 있는 컨텍스트 메뉴에서 표시 이름으로 항목을 실행한다.

        "반출 신청" 으로 실제 Name "반출 신청(X)..." 를 찾는다.
        메뉴가 아직 열려 있지 않으면 탐색기의 현재 선택 항목에 대해 연다.
        """
        self.context_menu(open_if_needed=True).click_menu(name)

    def click_action(self, action: str) -> None:
        """논리 액션 키로 컨텍스트 메뉴 항목을 실행한다(권장).

        식별 정보(AutomationId/Name)는 로케이터 YAML 의
        `context_menu.actions.<action>` 에만 존재한다.
        """
        self.context_menu(open_if_needed=True).click_action(action)

    def context_menu(self, *, open_if_needed: bool = False) -> ContextMenu:
        menu = ContextMenu.find_open(self.driver, self.settings)
        if menu is not None:
            return menu
        if not open_if_needed:
            raise ElementNotFoundError("열려 있는 컨텍스트 메뉴", self.driver.timeouts.menu)
        return self.explorer.open_context_menu()

    def export_request_dialog(self, timeout: float | None = None) -> ExportRequestDialog:
        """반출 신청 창을 기다렸다가 Page Object 로 반환한다. 없으면 예외 + 진단."""
        return ExportRequestDialog.wait_for(self.driver, self.settings, timeout=timeout)

    def export_request_dialog_if_open(self) -> ExportRequestDialog | None:
        """열려 있으면 반환하고 없으면 None.

        "없는 게 정상"인 상황(테스트 뒷정리 등)에서 쓴다.
        진단 리포트를 만들지 않으므로 로그가 더러워지지 않는다.
        """
        root = self.driver.find_optional("export_dialog.window", timeout=0.0)
        if root is None:
            return None
        return ExportRequestDialog(self.driver, self.settings, root)

    # --- 트레이 / 정책 전파 ------------------------------------------------
    @property
    def tray(self) -> TrayPage:
        """ClouDoc 트레이 아이콘 조작(알림 관리·정책 새로고침·정책 보기)."""
        return TrayPage(self.driver, self.settings)

    def sync_policy(self, *, settle_seconds: float = 0.0) -> bool:
        """서버에서 바꾼 정책을 에이전트에 **확정적으로** 반영시킨다.

        트레이 '정책 새로고침'으로 전파를 앞당긴다(지금까지는 blind sleep 으로 기다렸다 —
        환경에 따라 부족·과다). best-effort: 트레이가 실패해도 settle_seconds 만큼 기다려
        폴백한다. 새로고침이 되면 대기를 줄인다(≤2s).

        Returns: 트레이 새로고침 성공 여부(기록용).
        """
        refreshed = False
        try:
            self.tray.refresh_policy()
            refreshed = True
            log.info("트레이 '정책 새로고침' 성공 — 정책 전파 확정")
            from .. import policy_sync_state   # 12/14 — 바뀐 것 없는 중복 새로고침을 가리려고(_policy_sync)
            policy_sync_state.mark_synced()
        except Exception as exc:  # 트레이 실패는 치명적이지 않다(폴백=대기)
            log.warning("트레이 '정책 새로고침' 실패 — settle 대기로 폴백: %s", exc)
        if settle_seconds > 0:
            time.sleep(min(settle_seconds, 2.0) if refreshed else settle_seconds)
        return refreshed

    def detect_export_dialog(self) -> tuple[str | None, Any]:
        """지금 열린 반출 신청 창의 (버전, 창) 을 감지한다.

        v1(구, #32770+승인권자콤보) / v2(신, WPF 마법사) / (None, None). 흐름이 이걸로 분기한다.
        docs/dialog_versions.md.
        """
        from .dialog_version import detect_open_dialog

        return detect_open_dialog()

    # --- 진단 --------------------------------------------------------------
    def dump_tree(self, depth: int | None = None) -> str:
        return self.driver.dump_tree(self.window, depth=depth)
