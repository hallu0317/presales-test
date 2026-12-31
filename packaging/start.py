"""고객사용 패키지의 시작 파일. 개발할 때 쓰는 run.bat은 이 파일을 쓰지 않는다.

설정, plan.json, 시작 기록(program.log)은 프로그램(app)과 나누어 패키지의 맨 위 폴더에 둔다. 콘솔이 없으므로 오류를 창으로 알린다.
"""
import ctypes
import os
import runpy
import shutil
import subprocess
import sys
import tempfile
import traceback
from pathlib import Path

APP = Path(__file__).resolve().parent
ROOT = APP.parent
SETTINGS = ROOT / "config_local.py"
TITLE = "ClouDoc 테스트 자동화"
MUTEX = "Local\\ClouDocAutoTest"     # 이 이름을 가진 프로그램만 실행된다. 끝나면 Windows가 놓아준다.
RESTART_WAIT = 10       # [저장하고 다시 시작]을 눌렀을 때 이전 프로그램이 닫히기를 기다리는 최대 시간(초)


def tell(text: str) -> None:
    ctypes.windll.user32.MessageBoxW(0, text, TITLE, 0x10010)     # 오류 표시, 맨 앞에


def clean_environment(environ) -> None:
    """다른 프로그램이 PC에 설정해 둔 Qt와 Python의 환경 변수를 이 프로그램에서만 뺀다. PC의 설정은 바꾸지 않는다.

    예: QT_QPA_PLATFORM이 있으면 창을 띄우지 못하고 멈춘다. (2026-12-30 확인)
    """
    for name in list(environ):
        if name.upper().startswith(("QT_", "QML", "PYTHON", "PYSIDE", "SHIBOKEN")) or name.upper() == "QTDIR":
            del environ[name]


def only_one(timeout: float) -> bool:
    """이미 실행 중이면 False. 두 개가 함께 실행되면 마우스와 창을 서로 빼앗는다."""
    kernel = ctypes.WinDLL("kernel32")
    kernel.CreateMutexW.restype, kernel.CreateMutexW.argtypes = ctypes.c_void_p, (ctypes.c_void_p, ctypes.c_int, ctypes.c_wchar_p)
    kernel.WaitForSingleObject.argtypes = ctypes.c_void_p, ctypes.c_uint32
    handle = kernel.CreateMutexW(None, False, MUTEX)        # 닫지 않아야 실행하는 동안 유지된다.
    return not handle or kernel.WaitForSingleObject(handle, int(timeout * 1000)) in (0, 0x80)       # 0x80: 이전 프로그램이 갑자기 꺼짐


def prepare() -> bool:
    """설정 파일과 기록 파일을 준비한다. 쓸 수 없는 폴더이면 알리고 멈춘다."""
    try:
        if not SETTINGS.exists():
            shutil.copyfile(APP / "config_local.example.py", SETTINGS)
        (ROOT / "evidence").mkdir(exist_ok=True)
        sys.stdout = sys.stderr = open(ROOT / "evidence" / "program.log", "w", encoding="utf-8", buffering=1)
    except OSError as error:
        tell(f"이 폴더에 파일을 만들 수 없어 시작하지 못했습니다.\n{ROOT}\n\n"
             f"바탕 화면처럼 쓸 수 있는 폴더에 압축을 풀었는지, 보안 정책이 저장을 막는지 확인하세요.\n\n{error}")
        return False
    return True


def settings_ok() -> bool:
    try:
        import config  # noqa: F401
        return True
    except (Exception, SystemExit) as error:
        traceback.print_exc()
        tell(f"설정 파일을 읽지 못했습니다. 확인을 누르면 메모장으로 열립니다.\n따옴표가 지워지지 않았는지 확인하고 저장한 뒤 다시 시작하세요.\n\n{error}")
        subprocess.Popen(["notepad.exe", str(SETTINGS)])
        return False


def clean() -> None:
    """테스트용 Edge 프로필을 지운다. 실패한 화면을 보려고 Edge를 열어 둔 경우에는 그대로 둔다."""
    from automation.edge import PROFILE_PREFIX
    for profile in Path(tempfile.gettempdir()).glob(PROFILE_PREFIX + "*"):
        old = profile.with_name(profile.name + "_old")
        try:
            profile.rename(old)         # 쓰고 있는 폴더는 이름을 바꿀 수 없다.
        except OSError:
            continue
        shutil.rmtree(old, ignore_errors=True)


def main() -> int:
    clean_environment(os.environ)
    if Path(sys.executable).name.lower() == "pythonw.exe":
        # 작업 관리자와 보안 정책에 보이는 이름(ClouDocAutoTest.exe)으로 실행하고, 콘솔 창만 띄우지 않는다.
        subprocess.Popen([str(Path(sys.executable).with_name("ClouDocAutoTest.exe")), __file__], creationflags=subprocess.CREATE_NO_WINDOW)
        return 0
    os.environ["CLOUDOC_AUTOTEST_DATA"] = str(ROOT)
    sys.dont_write_bytecode = True
    sys.path.insert(1, str(ROOT))       # config_local.py
    if not only_one(RESTART_WAIT):
        tell("프로그램이 이미 실행 중입니다. 작업 표시줄에서 열려 있는 창을 확인하세요.")
        return 1
    if not prepare() or not settings_ok():
        return 1
    try:
        runpy.run_module("main", run_name="__main__", alter_sys=True)
    except SystemExit as done:
        return int(done.code or 0)
    except Exception:
        traceback.print_exc()
        tell(f"프로그램을 시작하지 못했습니다.\n자세한 내용: {ROOT / 'evidence' / 'program.log'}\n\n{traceback.format_exc()[-600:]}")
        return 1
    finally:
        clean()
    return 0


if __name__ == "__main__":
    sys.exit(main())
