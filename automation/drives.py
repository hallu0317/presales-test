r"""문서함 이름으로 드라이브를 찾는다.

드라이브 문자는 사용자와 PC마다 다르므로, 설정에는 문자 대신 탐색기에 보이는 이름(볼륨 이름)을 적는다.
    부서문서함\자동화도구테스트  →  Y:\자동화도구테스트  (부서문서함이 Y:인 PC)
"""
from pathlib import Path, PureWindowsPath

# 환경에 따라 둘 중 하나의 이름을 쓴다. 적힌 이름이 없으면 다른 이름으로 찾는다.
DEPARTMENT = ("부서문서함", "전사문서함")
PERSONAL = ("개인문서함",)
SHARED = ("공유문서함",)
WORK = DEPARTMENT + PERSONAL        # ClouDoc 기능(우클릭 메뉴)을 쓸 수 있는 문서함

# 이전 config_local.py에 적힌 드라이브 문자의 뜻. 지금 그 문자가 무엇이든 이 문서함으로 찾는다.
OLD_LETTERS = {"X:": SHARED[0], "Y:": DEPARTMENT[0], "Z:": PERSONAL[0]}
CD_ROM = 5


def same_name(a: str, b: str) -> bool:
    return "".join(a.split()).casefold() == "".join(b.split()).casefold()


def mounted() -> dict[str, str]:
    """지금 연결된 드라이브. {"Y:": "부서문서함"}"""
    import win32api
    import win32file
    found = {}
    for root in win32api.GetLogicalDriveStrings().split("\0"):
        if not root or win32file.GetDriveType(root) == CD_ROM:
            continue
        try:
            found[root[:2].upper()] = win32api.GetVolumeInformation(root)[0]
        except win32api.error:      # 연결이 끊긴 드라이브
            continue
    return found


def split(spec) -> tuple[str, tuple]:
    """설정의 경로를 (문서함 이름 또는 드라이브 문자, 나머지 폴더들)로 나눈다."""
    path = PureWindowsPath(str(spec).strip())
    if path.drive:
        return OLD_LETTERS.get(path.drive.upper(), path.drive.upper()), path.parts[1:]
    parts = [p for p in path.parts if p != "\\"]
    return (parts[0], tuple(parts[1:])) if parts else ("", ())


def find(name: str) -> str:
    """문서함 이름에 맞는 드라이브 문자. 없으면 빈 글자."""
    names = [name, *(DEPARTMENT if any(same_name(name, d) for d in DEPARTMENT) else ())]
    drives = mounted()
    return next((letter for wanted in names for letter, label in drives.items() if same_name(label, wanted)), "")


def resolve(spec) -> Path:
    r"""설정의 경로를 이 PC의 실제 경로로 바꾼다. 문서함을 찾지 못하면 드라이브가 없는 경로가 된다.

    그 경로에 파일을 만들면 안 되므로, 쓰기 전에 tests.base.require_box로 먼저 확인한다.
    """
    head, rest = split(spec)
    letter = head if head.endswith(":") else find(head)
    return Path(f"{letter}\\", *rest) if letter else Path(head, *rest)


def box_of(path) -> str:
    """실제 경로가 있는 문서함의 이름. 알 수 없으면 빈 글자."""
    return mounted().get(Path(path).drive.upper(), "")


def show(spec) -> str:
    r"""안내 창에 보여 줄 경로. 예: 부서문서함(Y:)\자동화도구테스트"""
    if not str(spec).strip():
        return "(미입력)"
    path = resolve(spec)
    if not path.drive:
        return f"{path} (문서함을 찾지 못함)"
    return "\\".join([f"{box_of(path)}({path.drive})", *path.parts[1:]])


def describe() -> str:
    return ", ".join(f"{label or '이름 없음'}({letter})" for letter, label in mounted().items()) or "없음"
