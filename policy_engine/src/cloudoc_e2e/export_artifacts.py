r"""반출물(승인 후 생성된 반출 파일) 검증.

'신청 버튼을 눌렀다' -> 'submitted' -> '승인됨' 다음의 마지막 관문:
**반출물이 실제로 생겼고 내용이 원본과 같은가.**

실측 구조(2026-09-15, 200.7, 개인문서함)
------------------------------------
반출물은 **신청한 문서함 안의 `DOC_EXPORT\` 하위**에 생긴다.

    <문서함>\DOC_EXPORT\<날짜[시.분.초]>\<원본 파일명>
    Z:\DOC_EXPORT\2026-09-15[15.47.41]\e2e-20260915-143906-918c02.txt

- 폴더 이름의 시각은 **반출(승인 완료) 시각**이지 신청 시각이 아니다.
- 폴더 안에는 원본 "파일" 이 들어간다(제목이 아니라). 그래서 **파일명·내용**이
  검증의 근거다. 우리는 대상 파일 내용에 상관 ID 를 적어 두므로 대조가 가능하다.

주의
----
- 승인만으로 반출물이 바로 안 생길 수 있다. 선결재는 승인 후 **에이전트 알림 관리
  창에서 받기** 조작이 필요할 수 있다(미측정). 그래서 여기서는 '없으면 실패' 가
  아니라 **폴링으로 기다렸다가, 나타나면 검증**한다.
- 드라이브 문자는 로그인마다 바뀐다. 문서함은 볼륨 이름으로 해석한다(drives).
"""

from __future__ import annotations

import filecmp
from typing import Any
import re
import time
from dataclasses import dataclass
from pathlib import Path

from .core.ids import extract_correlation_id
from .core.logging_setup import get_logger
from .drives import resolve_path

log = get_logger("export_artifacts")

#: 반출물이 모이는 폴더 이름(실측). 제품이 바꾸면 여기만 고친다.
EXPORT_DIRNAME = "DOC_EXPORT"

#: 반출 폴더 이름 형식: 2026-09-15[15.47.41]
_EXPORT_FOLDER_RE = re.compile(r"^\d{4}-\d{2}-\d{2}\[\d{2}\.\d{2}\.\d{2}\]$")


@dataclass(frozen=True)
class ExportArtifact:
    """찾아낸 반출물 한 건."""

    folder: Path        # 반출 폴더 (…\DOC_EXPORT\2026-09-15[15.47.41])
    file: Path          # 반출된 원본 파일
    correlation_id: str  # 파일명/내용에서 읽은 상관 ID(있으면)

    def to_dict(self) -> dict[str, str]:
        return {
            "folder": str(self.folder),
            "file": str(self.file),
            "correlation_id": self.correlation_id,
        }


def export_root(store_spec: str) -> Path:
    r"""문서함(볼륨 이름 또는 경로)의 DOC_EXPORT 폴더 경로.

    "개인문서함" -> Z:\DOC_EXPORT (그 세션의 드라이브로 해석).

    ★ DOC_EXPORT 는 **문서함 맨 위**에 있다 — 테스트 폴더가 하위 폴더(예 NETIDQA\품질보증팀)면
      그 폴더 밑이 아니라 위쪽(W:\DOC_EXPORT)에 생긴다(사용자 확인 2026-10-06: W:\품질보증팀\DOC_EXPORT 는
      없어 반출물 검증 실패). 그래서 지정 폴더부터 위로 올라가며 DOC_EXPORT 가 있는 첫 곳을 쓴다.
      아직 어디에도 없으면(첫 반출 전) 문서함 맨 위를 돌려준다.
    """
    directory = Path(resolve_path(store_spec))
    for candidate in (directory, *directory.parents):
        if (candidate / EXPORT_DIRNAME).is_dir():
            return candidate / EXPORT_DIRNAME
    return Path(directory.anchor or directory) / EXPORT_DIRNAME


def find_export_artifact(
    store_spec: str,
    *,
    correlation_id: str | None = None,
    file_name: str | None = None,
) -> ExportArtifact | None:
    """DOC_EXPORT 하위에서 상관 ID(또는 파일명)에 맞는 반출물을 찾는다.

    상관 ID 를 우선한다. 우리가 만든 파일은 파일명·내용에 ID 가 박혀 있어
    폴더 이름(반출 시각)과 무관하게 정확히 찾을 수 있다. 없으면 None.
    """
    root = export_root(store_spec)
    if not root.exists():
        return None

    # 상관 ID 만 뽑는다. 제목("E2E-...")이 그대로 오면 파일명("e2e-...")과 안 맞는다.
    wanted_id = extract_correlation_id(correlation_id) or correlation_id \
        or extract_correlation_id(file_name)
    for folder in _export_folders(root):
        # ★ 폴더 안 파일도 os.scandir 로 매번 새로 읽는다.
        #   실측(2026-09-16): ClouDoc 은 반출 폴더를 먼저 만들고 파일을 나중에
        #   복사한다. 그 사이 폴더를 훑으면 '빈 폴더' 로 캐시되어, 파일이 채워진
        #   뒤에도 같은 프로세스는 계속 빈 것으로 본다(별도 프로세스는 즉시 봄).
        #   iterdir 는 그 캐시를 탔다 -> scandir 로 캐시를 피한다.
        for file in _files_in(folder):
            name = file.name
            if wanted_id:
                if wanted_id in name or wanted_id in _read_head(file):
                    return ExportArtifact(folder, file, wanted_id)
            elif file_name and name == file_name:
                return ExportArtifact(folder, file, extract_correlation_id(name) or "")
    return None


def _files_in(folder: Path) -> list[Path]:
    """폴더 안 파일들. 매 호출 새 핸들(os.scandir)로 열거 캐시를 피한다."""
    import os

    try:
        with os.scandir(folder) as it:
            return [Path(e.path) for e in it if e.is_file()]
    except OSError:
        return []


def wait_for_export_artifact(
    store_spec: str,
    *,
    correlation_id: str | None = None,
    file_name: str | None = None,
    timeout: float = 30.0,
    poll: float = 2.0,
) -> ExportArtifact | None:
    """반출물이 나타날 때까지 기다린다.

    승인 후 반출물 생성에 시간차가 있거나(가상 드라이브), 알림 관리 창에서
    받기 조작이 선행돼야 할 수 있어 폴링으로 기다린다. 안 나타나면 None.
    """
    deadline = time.monotonic() + timeout
    wanted = correlation_id or extract_correlation_id(file_name)

    while True:
        # ★ 매 폴링을 **새 프로세스**로 확인한다.
        #   실측(2026-09-16): 테스트 프로세스는 pywinauto 로 이 가상 드라이브를
        #   먼저 열어서, 그 뒤 만들어진 반출물 폴더/파일을 90초가 지나도 못 본다
        #   (같은 시각 별도 프로세스는 즉시 봄). scandir 로도 안 뚫린다 - 프로세스
        #   핸들 단위의 디렉터리 캐시다. 그래서 매번 새 프로세스로 조회한다.
        hit = _find_in_subprocess(store_spec, wanted)
        if hit is not None:
            log.info("반출물 발견(서브프로세스): %s", hit["file"])
            return ExportArtifact(Path(hit["folder"]), Path(hit["file"]), hit["correlation_id"])

        if time.monotonic() >= deadline:
            log.info("반출물이 기한 내에 나타나지 않았습니다(%.0fs). 찾던 ID=%s", timeout, wanted)
            return None
        time.sleep(poll)


def _find_in_subprocess(store_spec: str, wanted: str | None) -> dict[str, str] | None:
    """반출물 조회를 **새 파이썬 프로세스**로 실행한다(디렉터리 캐시 우회).

    ★ 한글 store_spec('개인문서함')을 argv 로 넘기면 Windows 인코딩에서 깨져
    서브프로세스가 드라이브를 못 찾고 조용히 None 을 낸다(실측 2026-09-16).
    그래서 부모에서 **ASCII 경로(Z:\\DOC_EXPORT)로 해석**해 넘긴다. wanted 도 ASCII.
    """
    import json
    import os
    import subprocess
    import sys

    root = str(export_root(store_spec))   # 부모가 해석. 예: "Z:\\DOC_EXPORT" (ASCII)
    # ★ wanted 는 제목 전체("E2E-20260916-...")로 올 수 있다. 파일명은 "e2e-..." 라
    #   접두사·대소문자가 달라 그대로 비교하면 안 맞는다(실측 2026-09-16: 폴더·파일을
    #   다 봤는데 'E2E-...' in 'e2e-...' 가 False 라 놓침). 상관 ID 부분만 뽑아 쓴다.
    wanted = extract_correlation_id(wanted) or (wanted or "")
    # 서브프로세스: 주어진 폴더를 scandir 로 훑어 상관 ID 를 담은 파일을 찾는다.
    # 한글·프로젝트 import 없이 순수 os 로만 동작(인코딩·경로 문제 최소화).
    code = (
        "import os,sys,json,re\n"
        "root=sys.argv[1]; wanted=sys.argv[2]\n"
        "pat=re.compile(r'^\\d{4}-\\d{2}-\\d{2}\\[\\d{2}\\.\\d{2}\\.\\d{2}\\]$')\n"
        "res=None\n"
        "try:\n"
        " folders=sorted([e.path for e in os.scandir(root) if e.is_dir() and pat.match(e.name)],reverse=True)\n"
        " for f in folders:\n"
        "  for e in os.scandir(f):\n"
        "   if e.is_file() and wanted in e.name:\n"
        "    res={'folder':f,'file':e.path,'correlation_id':wanted}; break\n"
        "  if res: break\n"
        "except OSError: pass\n"
        "print(json.dumps(res))\n"
    )
    try:
        out = subprocess.run(
            [sys.executable, "-c", code, root, wanted],
            capture_output=True, text=True, encoding="utf-8", timeout=15,
        )
        text = (out.stdout or "").strip()
        if not text or text.splitlines()[-1] == "null":
            # 왜 못 찾았는지 확실히 남긴다(live log 는 결과 파일에 안 담긴다).
            _debug_dump(
                root, wanted,
                exe=sys.executable, rc=out.returncode,
                stdout=text[:300], stderr=(out.stderr or "").strip()[:400],
            )
            return None
        return json.loads(text.splitlines()[-1])
    except Exception as exc:
        log.warning("서브프로세스 조회 실패, 인프로세스로 폴백: %s", exc)
        _debug_dump(root, wanted, error=repr(exc))
        art = find_export_artifact(store_spec, correlation_id=wanted or None)
        return art.to_dict() if art else None


#: 진단 콜백(테스트가 결과 파일 저장기를 연결한다). 없으면 로그로만.
diagnostics_sink: "Any" = None


def _debug_dump(root: str, wanted: str, **info: Any) -> None:
    import os

    try:
        # 이 프로세스가 지금 실제로 보는 것도 같이 기록
        seen_folders = []
        newest_files = []
        try:
            seen_folders = sorted(
                [e.name for e in os.scandir(root) if e.is_dir()], reverse=True
            )[:6]
            if seen_folders:
                newest = os.path.join(root, seen_folders[0])
                newest_files = [e.name for e in os.scandir(newest) if e.is_file()]
        except OSError as exc:
            info["scan_error"] = repr(exc)
        lines = [
            f"root={root}",
            f"wanted={wanted}",
            *[f"{k}={v}" for k, v in info.items()],
            f"이_프로세스가_본_폴더={seen_folders}",
            f"최신_폴더_파일={newest_files}",
        ]
        report = "반출물 서브프로세스 진단\n" + "\n".join(lines)
        log.warning(report)
        if diagnostics_sink is not None:
            diagnostics_sink("export_artifact_debug.txt", report)
    except Exception as exc:
        log.debug("진단용 폴더 목록 읽기 실패: %s", exc)


def _list_export_folders(store_spec: str) -> list[str]:
    """진단용: DOC_EXPORT 하위 폴더 이름 목록(최신순). 캐시를 피해 매번 새로 읽는다."""
    root = export_root(store_spec)
    try:
        import os

        # os.scandir 는 매 호출 새 핸들 -> 디렉터리 열거 캐시를 덜 탄다
        with os.scandir(root) as it:
            names = [e.name for e in it if e.is_dir()]
        return sorted(names, reverse=True)
    except OSError:
        return []

def _list_files_in_newest(store_spec: str) -> list[str]:
    """진단용: 가장 최신 반출 폴더 안의 파일 이름들."""
    folders = _export_folders(export_root(store_spec))
    if not folders:
        return []
    return [f.name for f in _files_in(folders[0])]


def verify_export_content(artifact: ExportArtifact, original: str | Path) -> bool:
    """반출물 내용이 원본과 같은지 확인한다.

    빈 파일이면 어떤 빈 파일과도 같아 검증이 무의미하므로, 원본이 비어 있으면
    False 를 돌린다(우리 대상 문서는 상관 ID 를 내용으로 갖는다).
    """
    original_path = Path(original)
    if not original_path.exists() or not artifact.file.exists():
        return False
    try:
        if original_path.stat().st_size == 0:
            log.warning("원본이 빈 파일이라 내용 비교가 무의미합니다: %s", original_path)
            return False
        return filecmp.cmp(str(original_path), str(artifact.file), shallow=False)
    except OSError as exc:
        log.warning("반출물 비교 실패: %s", exc)
        return False


def _export_folders(root: Path) -> list[Path]:
    """DOC_EXPORT 하위의 반출 폴더들. 최신(이름 역순)부터.

    가상 드라이브의 디렉터리 열거 캐시를 덜 타도록 os.scandir(매 호출 새 핸들)로 읽는다.
    """
    import os

    try:
        with os.scandir(root) as it:
            folders = [
                Path(e.path) for e in it
                if e.is_dir() and _EXPORT_FOLDER_RE.match(e.name)
            ]
    except OSError:
        return []
    return sorted(folders, key=lambda p: p.name, reverse=True)


def _read_head(file: Path, limit: int = 256) -> str:
    try:
        return file.read_text(encoding="utf-8", errors="replace")[:limit]
    except OSError:
        return ""
