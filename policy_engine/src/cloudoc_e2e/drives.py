r"""보안 드라이브 해석.

왜 필요한가
----------
**드라이브 문자는 장비마다 다르다.** 실측(2026-09-15):

    호스트   Z: 개인문서함   X: 공유문서함   Y: TEAMDRIVE
    VM       Z: 개인문서함   U: 공유문서함   X: (NETIDQA 폴더가 있는 문서함)

설정에 `Z:\` 라고 적어 두면 그 장비에서만 돈다. 그래서 **볼륨 이름으로 찾는다.**
사람이 부르는 이름("개인문서함")은 장비가 달라도 같기 때문이다.

같은 문제로 다른 자동화가 크게 깨진 적이 있다 — 팀 문서함 경로를 못 찾아
`TypeError: unsupported operand type(s) for +: 'NoneType' and 'str'` 가 나면서
TC 12개가 한꺼번에 죽었다. 원인은 설정값 한 줄이었는데 결과표에는 제품 결함처럼
보였다. 그래서 여기서는 **못 찾으면 무엇이 붙어 있는지 전부 보여 주고 실패**시킨다.

경로 표기
--------
    "개인문서함"            -> "Z:\"           볼륨 이름
    "부서문서함\NETIDQA"    -> "X:\NETIDQA"    볼륨 이름 + 하위 경로
    "Z:\"                   -> "Z:\"           드라이브 문자는 그대로 (하위 호환)
"""

from __future__ import annotations

import re
import string
from dataclasses import dataclass
from pathlib import Path

from .core.errors import DocumentStoreUnavailable
from .core.logging_setup import get_logger

log = get_logger("drives")

#: "Z:" 처럼 드라이브 문자로 시작하는 경로
_DRIVE_PATH = re.compile(r"^[A-Za-z]:")


@dataclass(frozen=True)
class DriveInfo:
    letter: str   # "Z"
    root: str     # "Z:\"
    label: str    # "개인문서함" (없으면 빈 문자열)

    def describe(self) -> str:
        return f"{self.letter}:({self.label})" if self.label else f"{self.letter}:"


def mounted_drives() -> list[DriveInfo]:
    """지금 붙어 있는 드라이브. 가능하면 볼륨 이름까지.

    볼륨 이름 조회는 pywin32 가 있을 때만 한다 - 이 모듈은 ClouDoc 이 없는
    장비에서도 import 되어야 한다.
    """
    try:
        import win32api
    except ImportError:
        win32api = None  # type: ignore[assignment]

    found: list[DriveInfo] = []
    for letter in string.ascii_uppercase:
        root = f"{letter}:\\"
        if not Path(root).exists():
            continue
        label = ""
        if win32api is not None:
            try:
                label = win32api.GetVolumeInformation(root)[0] or ""
            except Exception:
                label = ""
        found.append(DriveInfo(letter=letter, root=root, label=label))
    return found


def describe_mounted() -> str:
    """진단 메시지용 한 줄 요약."""
    drives = mounted_drives()
    return ", ".join(d.describe() for d in drives) if drives else "(없음)"


def _normalize(text: str) -> str:
    """볼륨 이름 비교용. 공백과 대소문자 차이만 흡수한다."""
    return "".join(text.split()).casefold()


def find_drive(volume_name: str) -> DriveInfo | None:
    """볼륨 이름으로 드라이브를 찾는다. 없으면 None.

    완전일치 -> 공백/대소문자 무시 일치 순으로만 본다. **부분일치는 하지 않는다.**
    "공유문서함" 이 "공유문서함2" 를 집으면 엉뚱한 문서함에서 테스트가 돌아간다.
    """
    wanted = _normalize(volume_name)
    if not wanted:
        return None
    drives = mounted_drives()
    for drive in drives:
        if drive.label == volume_name:
            return drive
    for drive in drives:
        if _normalize(drive.label) == wanted:
            return drive
    return None


def require_drive(volume_name: str) -> DriveInfo:
    """볼륨 이름으로 드라이브를 찾는다. 없으면 실패시킨다.

    Raises:
        DocumentStoreUnavailable: 그 이름의 문서함이 안 붙어 있을 때.
            skip 이 아니라 실패다 - 마운트는 이 제품의 기능이라, 붙어야 하는데
            안 붙은 것일 수 있다.
    """
    drive = find_drive(volume_name)
    if drive is not None:
        return drive
    raise DocumentStoreUnavailable(
        f"'{volume_name}' 문서함이 붙어 있지 않습니다.\n"
        f"  현재 마운트된 드라이브: {describe_mounted()}\n"
        "\n"
        "  보안 드라이브가 하나도 없다면 -> ClouDoc 로그인 전입니다(환경 문제).\n"
        "  다른 계정으로 로그인했다면 -> 그 계정에 이 문서함이 없을 수 있습니다.\n"
        "     (문서함 구성은 계정마다 다르다)\n"
        "  이 계정에 있어야 하는 문서함인데 없다면 -> **제품이 마운트하지 못한 것**입니다.\n"
        "\n"
        "  설정 확인: windows.app.explorer_path (볼륨 이름 또는 드라이브 경로)\n"
        "  ※ 드라이브 문자는 로그인/마운트마다 달라지므로 문자로 적지 말 것."
    )


def require_letter_mounted(path: str) -> None:
    r"""드라이브 문자로 적힌 경로(`W:\팀\나`)면 **그 드라이브가 붙어 있는지** 본다. 없으면 실패(require_drive 와 같은 방침).

    ★ 11/25 팀원 PC(200.5): 설정이 'W:\품질보증팀\개인폴더' 인데 W: 가 끊겨 있었다 — 볼륨 이름이 아니라 붙었는지 안 보고 넘어가
      탐색기 창만 30초씩 두 번 기다리다 '창을 못 찾음'(AppNotFoundError)으로 10개가 오류. DocumentStoreUnavailable 이어야
      conftest 가 에이전트를 다시 로그인시킨다(_attach_or_reconnect). 드라이브는 있는데 하위 폴더만 없을 땐 여기서 막지 않는다."""
    if not _DRIVE_PATH.match(path or ""):
        return
    letter = path[0].upper()
    if Path(f"{letter}:\\").exists():
        return
    raise DocumentStoreUnavailable(
        f"'{letter}:' 드라이브가 붙어 있지 않습니다(설정 경로 {path}).\n"
        f"  현재 마운트된 드라이브: {describe_mounted()}\n"
        "\n"
        "  보안 드라이브가 하나도 없다면 -> ClouDoc 로그인 전이거나 연결이 끊긴 것입니다(환경 문제).\n"
        "  로그인되어 있는데 이 드라이브만 없다면 -> 문자가 바뀌었을 수 있습니다(로그인/마운트마다 달라짐).\n"
        "\n"
        "  설정 확인: windows.app.explorer_path 를 드라이브 문자 대신 볼륨 이름으로(예: 'NETID\\품질보증팀\\개인폴더')."
    )


def describe_target(spec: str) -> dict[str, str]:
    """이 실행이 어느 문서함에서 돌았는지 결과에 남길 정보.

    **드라이브 문자는 로그인/마운트마다 달라진다**(실측 2026-09-15). 그래서
    경로만 남기면 나중에 "X: 가 그때 무슨 문서함이었지?" 를 알 수 없다.
    볼륨 이름을 함께 기록해야 결과가 나중에도 읽힌다.
    """
    resolved = resolve_path(spec)
    info: dict[str, str] = {"spec": spec, "path": resolved}
    match = _DRIVE_PATH.match(resolved)
    if match:
        letter = match.group(0)[0].upper()
        for drive in mounted_drives():
            if drive.letter == letter:
                info["drive"] = f"{letter}:"
                if drive.label:
                    info["volume"] = drive.label
                break
    return info


def resolve_path(spec: str) -> str:
    r"""설정의 경로 표기를 실제 경로로 바꾼다.

    드라이브 문자로 시작하면 그대로 둔다(하위 호환). 그렇지 않으면 첫 조각을
    볼륨 이름으로 보고 찾는다.

        "Z:\"                 -> "Z:\"
        "개인문서함"           -> "Z:\"
        "부서문서함\NETIDQA"   -> "X:\NETIDQA"
        "\\host\share\x"      -> 그대로(UNC)

    Raises:
        DocumentStoreUnavailable: 볼륨 이름을 못 찾았을 때.
    """
    spec = (spec or "").strip()
    if not spec or _DRIVE_PATH.match(spec):
        return spec
    # UNC 경로(\\서버\공유\...)도 그대로 — 10/20 VM: 공유 폴더(\\vmware-host\Shared Folders\...)에 만든 임시 폴더를
    # 첫 조각('')을 문서함 이름으로 읽어 "'' 문서함이 붙어 있지 않습니다" 로 3건 실패했다(호스트는 C:\ 라 통과)
    if spec.replace("/", "\\").startswith("\\\\"):
        return spec

    head, _, tail = spec.replace("/", "\\").partition("\\")
    drive = require_drive(head)
    resolved = drive.root if not tail else str(Path(drive.root) / tail)
    log.info("문서함 '%s' -> %s", head, resolved)
    return resolved
