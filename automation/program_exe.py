"""작업 관리자와 보안 정책에 python.exe가 아니라 ClouDocAutoTest.exe로 보이게 실행 파일을 준비한다.

    ClouDoc_AutoTest_venv\\Scripts\\python.exe -I automation\\program_exe.py      (setup.bat과 run.bat이 실행한다)

가상환경의 python.exe는 설치된 Python의 python.exe를 다시 실행하므로, 그 파일의 이름만 바꾸면 여전히 python.exe로 보인다.
그래서 설치된 Python의 python.exe와 필요한 DLL을 가상환경에 복사한다. 내용을 바꾸지 않으므로 Python의 디지털 서명이 그대로 남는다.
"""
import filecmp
import shutil
import sys
from pathlib import Path

NAME = "ClouDocAutoTest.exe"
FILES = {"python.exe": NAME, **{name: name for name in ("python3.dll", "python312.dll", "vcruntime140.dll", "vcruntime140_1.dll")}}


def prepare(source: Path, target: Path) -> list[str]:
    """없거나 설치된 Python과 달라진 파일만 복사하고, 복사한 이름을 돌려준다."""
    copied = []
    for original, name in FILES.items():
        if not (target / name).is_file() or not filecmp.cmp(source / original, target / name):      # 크기와 수정 시각이 같으면 같은 파일로 본다.
            shutil.copy2(source / original, target / name)
            copied.append(name)
    return copied


if __name__ == "__main__":
    if sys.prefix == sys.base_prefix:
        sys.exit("setup.bat으로 만든 환경의 python.exe로 실행하세요.")
    try:
        prepare(Path(sys.base_prefix), Path(sys.prefix) / "Scripts")
    except OSError as error:
        sys.exit(f"{NAME}를 준비하지 못했습니다. 이 프로그램이 이미 실행 중이면 닫고 다시 시작하세요.\n{error}")
