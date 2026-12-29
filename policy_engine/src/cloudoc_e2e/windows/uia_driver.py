"""UI Automation 드라이버.

Page Object 와 pywinauto 사이의 유일한 접점. 로케이터 키("explorer.file_item")를
받아 UiaElement 를 돌려준다.

설계 원칙
  - 좌표 클릭/이미지 인식 없음. 탐색은 control_type / name / automation_id 로만 한다.
  - 모든 탐색은 폴링 대기를 포함한다(고정 sleep 금지).
  - 한 로케이터는 좁은 조건에서 넓은 조건으로 자동 fallback 한다(core.locators.Tier).
  - 끝내 못 찾으면 그 시점의 UI tree 와 주변 요소 정보를 진단 리포트로 남긴다.
"""

from __future__ import annotations

from typing import Any, Callable, Sequence

from ..config import Settings
from ..core.errors import ElementNotFoundError
from ..core.locators import LocatorRepository, LocatorSet, SearchStep, Tier
from ..core.logging_setup import get_logger
from ..core.text import normalize_ui_text
from ..core.waits import wait_until
from .element import UiaElement

log = get_logger("uia.driver")

#: 진단 리포트에 나열할 주변 요소 최대 개수
MAX_NEIGHBOURS = 40


def _pywinauto():
    """pywinauto 지연 임포트. Windows 밖에서 모듈만 import 해도 깨지지 않게 한다."""
    from pywinauto import findwindows
    from pywinauto.controls.uiawrapper import UIAWrapper

    return findwindows, UIAWrapper


#: 브라우저 최상위 창 클래스(Edge·Chrome·Firefox)
BROWSER_CLASSES = frozenset({"Chrome_WidgetWin_1", "MozillaWindowClass"})


def _drop_browser_windows(step: SearchStep, elements: list[UiaElement]) -> list[UiaElement]:
    """**제목 글자로 창(Window)을 찾을 때 브라우저 창은 빼다**(11/03). 실행 화면 탭 제목에 지금 테스트 이름('… 링크 다운로드 …')이
    들어가 링크 창 규칙('제목에 링크·메일')이 사용자의 Edge 를 잡았고, 남은 링크 창 정리가 그 Edge 를 닫아 HTML 페이지까지 꺼졌다.
    로케이터가 브라우저 클래스를 콕 집은 경우만 예외."""
    crit = step.criteria
    if crit.get("control_type") != "Window" or str(crit.get("class_name") or "") in BROWSER_CLASSES:
        return elements
    out = []
    for e in elements:
        try:
            if (e.class_name or "") in BROWSER_CLASSES:
                log.debug("창 후보에서 브라우저 창 뺌: %r", e.name)
                continue
        except Exception:
            pass
        out.append(e)
    return out


class UiaDriver:
    def __init__(self, settings: Settings, locators: LocatorRepository):
        self.settings = settings
        self.locators = locators
        self.timeouts = settings.timeouts
        self._window_root: UiaElement | None = None
        #: 진단 리포트를 받아 갈 콜백(파일 저장 등). conftest 가 리포터에 연결한다.
        self.diagnostics_sink: Callable[[str, str], None] | None = None

    # --- 루트 관리 ---------------------------------------------------------
    @property
    def window_root(self) -> UiaElement | None:
        """scope: window 로케이터의 기본 탐색 기준(보통 Cloudoc 메인 창)."""
        return self._window_root

    @window_root.setter
    def window_root(self, element: UiaElement | None) -> None:
        self._window_root = element

    # --- 탐색 --------------------------------------------------------------
    def find(
        self,
        key: str,
        /,
        *,
        root: UiaElement | None = None,
        timeout: float | None = None,
        visible_only: bool = True,
        **params: Any,
    ) -> UiaElement:
        """조건에 맞는 첫 요소를 기다렸다가 반환한다. 못 찾으면 진단과 함께 예외."""
        locator_set = self.locators.get(key, **params)
        timeout = self.timeouts.default if timeout is None else timeout
        found = self._wait_for_elements(
            locator_set, root=root, timeout=timeout, minimum=1, visible_only=visible_only
        )
        element = found[0]
        element.description = f"{key} -> {element.description}"
        return element

    def find_optional(
        self,
        key: str,
        /,
        *,
        root: UiaElement | None = None,
        timeout: float = 0.0,
        visible_only: bool = True,
        diagnose: bool = False,
        **params: Any,
    ) -> UiaElement | None:
        """없을 수도 있는 요소. 기본적으로 진단 리포트를 만들지 않는다."""
        locator_set = self.locators.get(key, **params)
        try:
            found = self._wait_for_elements(
                locator_set,
                root=root,
                timeout=timeout,
                minimum=1,
                visible_only=visible_only,
                diagnose=diagnose,
            )
        except ElementNotFoundError:
            return None
        element = found[0]
        element.description = f"{key} -> {element.description}"
        return element

    def find_all(
        self,
        key: str,
        /,
        *,
        root: UiaElement | None = None,
        timeout: float | None = None,
        minimum: int = 0,
        visible_only: bool = True,
        **params: Any,
    ) -> list[UiaElement]:
        """조건에 맞는 모든 요소. `minimum` 개 이상 나올 때까지 기다린다.

        가상화(virtualization)된 목록은 화면 밖 항목이 트리에 없을 수 있어
        `visible_only=False` 로 호출하면 off-screen 항목까지 포함된다.
        """
        locator_set = self.locators.get(key, **params)
        timeout = self.timeouts.default if timeout is None else timeout
        if minimum <= 0:
            return self._search_set(locator_set, root=root, visible_only=visible_only)[0]
        return self._wait_for_elements(
            locator_set, root=root, timeout=timeout, minimum=minimum, visible_only=visible_only
        )

    def exists(
        self,
        key: str,
        /,
        *,
        root: UiaElement | None = None,
        timeout: float = 0.0,
        **params: Any,
    ) -> bool:
        return self.find_optional(key, root=root, timeout=timeout, **params) is not None

    def wait_gone(self, element: UiaElement, timeout: float | None = None) -> None:
        """요소(보통 창)가 사라질 때까지 기다린다."""
        timeout = self.timeouts.dialog if timeout is None else timeout
        wait_until(
            lambda: not (element.exists() and element.is_visible()),
            timeout=timeout,
            poll=self.timeouts.poll_interval,
            description=f"{element.description} 닫힘",
        )

    def wait_for(
        self,
        condition: Callable[[], Any],
        *,
        timeout: float | None = None,
        description: str = "조건",
    ) -> Any:
        return wait_until(
            condition,
            timeout=self.timeouts.default if timeout is None else timeout,
            poll=self.timeouts.poll_interval,
            description=description,
        )

    # --- 내부 탐색 ---------------------------------------------------------
    def _wait_for_elements(
        self,
        locator_set: LocatorSet,
        *,
        root: UiaElement | None,
        timeout: float,
        minimum: int,
        visible_only: bool,
        diagnose: bool = True,
    ) -> list[UiaElement]:
        result: list[UiaElement] = []
        attempts: list[tuple[SearchStep, int]] = []

        def attempt() -> bool:
            nonlocal result, attempts
            result, attempts = self._search_set(locator_set, root=root, visible_only=visible_only)
            return len(result) >= minimum

        try:
            wait_until(
                attempt,
                timeout=timeout,
                poll=self.timeouts.poll_interval,
                description=locator_set.key,
            )
        except Exception:
            report = ""
            if diagnose:
                report = self._diagnose(locator_set, root, attempts, minimum, len(result))
            raise ElementNotFoundError(
                description=f"{locator_set.key} (최소 {minimum}개 필요, 현재 {len(result)}개)"
                + (f"\n{report}" if report else ""),
                timeout=timeout,
                tried=[f"{step.describe()} -> {count}개" for step, count in attempts],
            ) from None
        return result

    def _search_set(
        self,
        locator_set: LocatorSet,
        *,
        root: UiaElement | None,
        visible_only: bool,
    ) -> tuple[list[UiaElement], list[tuple[SearchStep, int]]]:
        """fallback 단계를 순서대로 시도하고 (결과, 단계별 개수)를 돌려준다."""
        attempts: list[tuple[SearchStep, int]] = []
        for step in locator_set.steps():
            elements = self._search_step(step, root=root, visible_only=visible_only)
            attempts.append((step, len(elements)))
            if elements:
                if step.tier != Tier.AUTOMATION_ID and len(attempts) > 1:
                    log.debug(
                        "%s: 1순위 실패 후 '%s' 단계로 찾음. 로케이터 갱신을 검토하세요.",
                        locator_set.key,
                        step.tier,
                    )
                return elements, attempts
        return [], attempts

    def _search_step(
        self,
        step: SearchStep,
        *,
        root: UiaElement | None,
        visible_only: bool,
    ) -> list[UiaElement]:
        elements = self._raw_search(step.criteria, scope=step.scope, root=root, visible_only=visible_only)
        elements = _drop_browser_windows(step, elements)
        if step.scan_name is None:
            return elements
        # 정규화 스캔: 니모닉 "(X)", 말줄임 "...", 공백 차이를 무시하고 이름 비교
        wanted = normalize_ui_text(step.scan_name)
        if not wanted:
            return []
        # ★ 완전일치만 인정한다. 부분일치는 하지 않는다.
        #   실측 사고: "새 텍스트 문서.txt" 를 찾았는데 "새 텍스트 문서 (2).txt" 가
        #   선택됐다(앞부분이 포함되므로). 파일명·메뉴명에서 부분일치는
        #   "못 찾는" 것보다 나쁜 "엉뚱한 것을 고르는" 결과를 낳는다.
        #   니모닉 "(X)" / 말줄임 "..." / 공백 차이는 정규화가 이미 흡수하므로
        #   부분일치가 필요한 경우가 없다. 의도적으로 부분 매칭을 하려면
        #   로케이터에 name_re 를 명시한다.
        exact = [e for e in elements if normalize_ui_text(e.name) == wanted]
        if not exact:
            near = [e.name for e in elements if wanted in normalize_ui_text(e.name)]
            if near:
                log.debug(
                    "%r 완전일치 없음. 비슷한 이름은 있지만 고르지 않습니다: %s",
                    step.scan_name,
                    near,
                )
        return exact

    def _raw_search(
        self,
        criteria: dict[str, Any],
        *,
        scope: str,
        root: UiaElement | None,
        visible_only: bool,
    ) -> list[UiaElement]:
        findwindows, UIAWrapper = _pywinauto()

        kwargs: dict[str, Any] = dict(criteria)
        kwargs["backend"] = "uia"
        kwargs["visible_only"] = visible_only

        if scope == "desktop":
            kwargs["top_level_only"] = True
        else:
            kwargs["top_level_only"] = False
            parent = root or self._window_root
            if parent is not None:
                kwargs["parent"] = parent.element_info

        try:
            infos: Sequence[Any] = findwindows.find_elements(**kwargs)
        except TypeError:
            # 일부 pywinauto 버전은 depth 인자를 지원하지 않는다.
            kwargs.pop("depth", None)
            try:
                infos = findwindows.find_elements(**kwargs)
            except Exception as exc:
                log.debug("탐색 실패 %s: %s", criteria, exc)
                return []
        except Exception as exc:
            # ElementNotFoundError, COMError 등은 없음으로 취급하고 재시도한다.
            log.debug("탐색 실패 %s: %s", criteria, exc)
            return []

        elements: list[UiaElement] = []
        for info in infos:
            try:
                elements.append(UiaElement(UIAWrapper(info)))
            except Exception as exc:  # 검색 도중 사라진 요소
                log.debug("래핑 실패: %s", exc)
        return elements

    # --- 진단 --------------------------------------------------------------
    def _diagnose(
        self,
        locator_set: LocatorSet,
        root: UiaElement | None,
        attempts: list[tuple[SearchStep, int]],
        minimum: int,
        found: int,
    ) -> str:
        """요소를 못 찾았을 때의 디버깅 리포트를 만들고 로그에 남긴다."""
        target = root or self._window_root
        lines: list[str] = [
            "=" * 72,
            f"[요소 탐색 실패] {locator_set.key} (필요 {minimum}개 / 발견 {found}개)",
            f"로케이터 정의: {locator_set.describe()}",
            f"탐색 기준 루트: {target.description if target else '<없음>'}"
            + (f" name={target.name!r}" if target else ""),
            "",
            "-- 시도한 탐색 단계 --",
        ]
        lines += [f"  {i + 1}. {step.describe()} -> {count}개" for i, (step, count) in enumerate(attempts)]

        lines += ["", "-- 주변 요소(같은 ControlType) --"]
        lines += self._neighbours(locator_set, target)

        lines += ["", "-- UI Automation tree --"]
        lines.append(self.dump_tree(target) if target else "<루트 없음>")
        lines.append("=" * 72)

        report = "\n".join(lines)
        log.error(
            "요소 탐색 실패: %s. 진단 리포트를 남깁니다(%d줄).", locator_set.key, len(lines)
        )
        log.debug("%s", report)
        if self.diagnostics_sink is not None:
            try:
                self.diagnostics_sink(f"not_found_{_safe(locator_set.key)}.txt", report)
            except Exception as exc:  # pragma: no cover
                log.debug("진단 리포트 저장 실패: %s", exc)
        return report

    def _neighbours(self, locator_set: LocatorSet, root: UiaElement | None) -> list[str]:
        """같은 ControlType 을 가진 실제 요소들을 나열한다.

        "AutomationId 가 바뀌었나? Name 이 바뀌었나?" 를 바로 판단할 수 있게
        실제 값을 그대로 보여 준다.
        """
        control_types = {c.control_type for c in locator_set if c.control_type}
        if not control_types:
            return ["  (control_type 이 지정되지 않아 생략)"]

        lines: list[str] = []
        for control_type in sorted(control_types):
            scope = next((c.scope for c in locator_set if c.control_type == control_type), "window")
            elements = self._raw_search(
                {"control_type": control_type}, scope=scope, root=root, visible_only=False
            )
            lines.append(f"  [{control_type}] {len(elements)}개")
            for element in elements[:MAX_NEIGHBOURS]:
                lines.append(
                    f"    - name={element.name!r} automation_id={element.automation_id!r} "
                    f"class_name={element.class_name!r}"
                )
            if len(elements) > MAX_NEIGHBOURS:
                lines.append(f"    ... 외 {len(elements) - MAX_NEIGHBOURS}개")
        return lines or ["  (없음)"]

    def dump_tree(self, root: UiaElement | None = None, depth: int | None = None) -> str:
        """UIA 트리를 텍스트로 덤프한다. 로케이터를 맞출 때 쓰는 1차 자료."""
        depth = int(self.settings.get("windows.dump_tree_depth", 6)) if depth is None else depth
        target = root or self._window_root
        if target is None:
            return "<덤프할 루트 창이 없습니다>"

        lines: list[str] = []

        def walk(info: Any, level: int) -> None:
            if level > depth:
                return
            lines.append("  " * level + "- " + describe_element_info(info))
            try:
                children = info.children()
            except Exception:
                children = []
            for child in children:
                walk(child, level + 1)

        try:
            walk(target.element_info, 0)
        except Exception as exc:  # pragma: no cover
            lines.append(f"<덤프 중단: {exc}>")
        return "\n".join(lines)

    def dump_desktop_windows(self) -> str:
        """최상위 창 목록. 컨텍스트 메뉴/다이얼로그가 어디 붙었는지 확인용."""
        findwindows, _ = _pywinauto()
        try:
            infos = findwindows.find_elements(backend="uia", top_level_only=True, visible_only=True)
        except Exception as exc:  # pragma: no cover
            return f"<최상위 창 조회 실패: {exc}>"
        return "\n".join("- " + describe_element_info(i) for i in infos)


#: 실패 캡처에서 뺄 최상위 창(작업 표시줄·바탕화면) — 화면 전체 캡처에 이미 들어 있다
_SHELL_CLASSES = ("Shell_TrayWnd", "Shell_SecondaryTrayWnd", "Progman", "WorkerW")


def capture_evidence(out_dir: Any, limit: int = 8) -> list[tuple[str, str]]:
    """실패 증적(10/14) — 화면 전체 1장 + 보이는 최상위 창마다 1장. [(경로, 설명)] 를 돌려준다.

    이미지 인식 용도가 아니다(판정에 쓰지 않음). 팝업·다이얼로그가 무엇이었는지 사람이 보려고 남긴다.
    한 장이 실패해도 나머지는 남긴다(실패 사유는 설명에)."""
    from pathlib import Path

    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    shots: list[tuple[str, str]] = []
    try:
        from PIL import ImageGrab

        path = out / "failure_desktop.png"
        ImageGrab.grab(all_screens=True).save(path)
        shots.append((str(path), "실패 시점 화면 전체"))
    except Exception as exc:
        log.warning("화면 전체 캡처 실패: %s", exc)
    findwindows, UIAWrapper = _pywinauto()
    try:
        infos = findwindows.find_elements(backend="uia", top_level_only=True, visible_only=True)
    except Exception as exc:
        log.warning("최상위 창 조회 실패(창 캡처 건너뜀): %s", exc)
        return shots
    n = 0
    for info in infos:
        if n >= limit:
            break
        if (getattr(info, "class_name", "") or "") in _SHELL_CLASSES:
            continue
        name = getattr(info, "name", "") or ""
        try:
            image = UIAWrapper(info).capture_as_image()
            if image is None:
                continue
            n += 1
            path = out / f"failure_window_{n:02d}_{_safe(name) or 'noname'}.png"
            image.save(path)
            shots.append((str(path), f"실패 시점 창: {name or '(이름 없음)'} [{getattr(info, 'class_name', '')}]"))
        except Exception as exc:
            log.warning("창 캡처 실패(%s): %s", name, exc)
    return shots


def describe_element_info(info: Any) -> str:
    """UIA 요소 한 줄 요약: ControlType / Name / AutomationId / ClassName."""
    ctrl = getattr(info, "control_type", "") or "?"
    name = getattr(info, "name", "") or ""
    auto_id = getattr(info, "automation_id", "") or ""
    cls = getattr(info, "class_name", "") or ""
    text = f"{ctrl} name={name!r}"
    if auto_id:
        text += f" automation_id={auto_id!r}"
    if cls:
        text += f" class_name={cls!r}"
    return text


def _safe(text: str) -> str:
    # 40자 - 공유 폴더 경로가 길어 80자면 260자를 넘어 저장이 실패했다(10/19 Errno 22)
    return "".join(ch if ch.isalnum() or ch in "-_." else "_" for ch in text)[:40]
