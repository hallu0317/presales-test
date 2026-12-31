"""고객사 PC에서 설치 없이 실행하는 패키지(zip)를 dist 폴더에 만든다.

    %USERPROFILE%\\ClouDoc_AutoTest_venv\\Scripts\\python.exe packaging\\build_package.py

setup.bat으로 준비한 PC의 Python 3.12와 라이브러리를 그대로 복사하므로 인터넷이 필요 없다.
Git에 등록된 파일만 넣으므로 config_local.py, plan.json, evidence, 저장소 기록은 들어가지 않는다.
"""
import ast
import hashlib
import importlib.metadata
import json
import os
import py_compile
import re
import shutil
import struct
import subprocess
import sys
import warnings
import zipfile
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
HERE = ROOT / "packaging"
DIST = ROOT / "dist"
NAME = "ClouDoc_AutoTest"
PYTHON = Path(sys.base_prefix)
PROGRAM = "ClouDocAutoTest.exe"      # run.bat으로 실행할 때와 같은 이름. 보안 정책에 이 이름을 등록한다.

APP_FOLDERS = ("automation", "tests", "policy_engine")
APP_FILES = ("main.py", "config.py", "config_local.example.py")
KEEP_SOURCE = {"config.py", "config_local.example.py", "policy_engine/scripts/presales_run_tests.py"}    # 나머지는 주석을 뺀 pyc로 넣는다.
SKIP_LIB = {"test", "idlelib", "tkinter", "turtledemo", "ensurepip", "lib2to3", "site-packages", "__pycache__", "venv", "pydoc_data"}
SKIP_DLL = re.compile(r"^(_test|_ctypes_test|_tkinter|tcl|tk|zlib1).*|.*\.(ico|cat)$", re.I)
SKIP_PACKAGE = {"pip", "adodbapi", "isapi", "pythonwin", "__pycache__", "PyWin32.chm"}      # 쓰지 않는 것
# PySide6은 화면에 쓰는 파일만 넣는다. (전체 213MB)
QT = ["__init__.py", "_config.py", "_git_pyside_version.py", "QtCore.pyd", "QtGui.pyd", "QtWidgets.pyd", "Qt6Core.dll", "Qt6Gui.dll",
      "Qt6Widgets.dll", "pyside6.abi3.dll", "msvcp140*.dll", "vcruntime140*.dll", "concrt140.dll",
      "plugins/platforms/qwindows.dll", "plugins/styles/*.dll", "plugins/imageformats/qjpeg.dll", "plugins/imageformats/qico.dll", "support/**/*.py"]

# 진짜 win32ui는 Windows에 기본으로 없는 mfc140u.dll(Visual C++ 재배포 패키지)이 필요하다. pywinauto는 시작할 때 이름만 불러오고,
# 모니터가 두 대 이상일 때 capture_as_image에서만 쓴다. 보안 정책 테스트의 실패 화면이며, 찍지 못하면 건너뛴다.
NO_WIN32UI = '''"""고객사용 패키지에는 MFC가 없어 win32ui를 쓸 수 없다. (packaging/build_package.py)"""


def __getattr__(name):
    if name.startswith("__"):
        raise AttributeError(name)
    raise RuntimeError("win32ui를 쓸 수 없음")
'''
# Windows에 기본으로 있지만 제품 이름이 'Windows Operating System'이 아닌 것
LONGEST_PATH = 150      # 패키지 안의 경로 길이. Windows는 전체 경로가 260자를 넘으면 압축을 풀거나 파일을 열지 못한다.
WINDOWS_DLL = {"msi.dll", "propsys.dll", "urlmon.dll", "wininet.dll", "icuuc.dll"}       # icuuc.dll은 Windows 10 1703부터


def site_packages() -> Path:
    return Path(sys.prefix) / "Lib" / "site-packages"


def tracked() -> list[str]:
    def files(*options):
        out = subprocess.run(["git", "ls-files", "-z", *options, "--", *APP_FOLDERS, *APP_FILES], cwd=ROOT, capture_output=True, check=True)
        return [name for name in out.stdout.decode("utf-8").split("\0") if name]
    forgotten = files("--others", "--exclude-standard")
    if forgotten:
        raise SystemExit("Git에 등록되지 않은 파일이 있어 멈춤. git add를 하거나 지우세요:\n" + "\n".join(forgotten))
    return files()


def compile_to(source: Path, target: Path, shown: str, optimize: int, checked: bool = False) -> None:
    """이 PC의 경로가 남지 않게 shown을 파일 이름으로 적어 컴파일한다."""
    mode = py_compile.PycInvalidationMode
    target.parent.mkdir(parents=True, exist_ok=True)
    py_compile.compile(str(source), str(target), shown, doraise=True, optimize=optimize,
                       invalidation_mode=mode.CHECKED_HASH if checked else mode.UNCHECKED_HASH)


def copy_runtime(target: Path) -> None:
    """서명된 원본 파이썬을 그대로 복사한다. ._pth가 있으면 PC의 파이썬, 환경 변수, 레지스트리를 보지 않는다."""
    target.mkdir(parents=True)
    shutil.copy2(PYTHON / "python.exe", target / PROGRAM)        # 이름만 바꾼다. 서명은 그대로 남는다. (automation/program_exe.py)
    for name in ("pythonw.exe", "python3.dll", "python312.dll", "vcruntime140.dll", "vcruntime140_1.dll", "LICENSE.txt"):
        shutil.copy2(PYTHON / name, target / name)
    shutil.copytree(PYTHON / "Lib", target / "Lib", ignore=lambda folder, names: SKIP_LIB & set(names) if Path(folder) == PYTHON / "Lib"
                    else {"__pycache__"} & set(names))
    shutil.copytree(PYTHON / "DLLs", target / "DLLs", ignore=lambda _, names: [n for n in names if SKIP_DLL.match(n)])
    # 'import site'를 넣으면 PC에 사용자가 따로 설치한 패키지(%APPDATA%\\Python)까지 읽으므로 넣지 않고, 필요한 폴더를 모두 적는다.
    paths = ("Lib", "DLLs", r"..\app", r"Lib\site-packages", r"Lib\site-packages\win32", r"Lib\site-packages\win32\lib")
    (target / "python312._pth").write_text("\n".join(paths) + "\n", encoding="utf-8")

    source, packages = site_packages(), target / "Lib" / "site-packages"
    skip_info = {p.name for p in source.glob("pip-*.dist-info")}
    for item in source.iterdir():
        if item.name in SKIP_PACKAGE | skip_info | {"PySide6"}:
            continue
        if item.is_dir():
            shutil.copytree(item, packages / item.name, ignore=shutil.ignore_patterns("__pycache__", "tests", "demos", "*.lib", "*.h"))
        else:
            packages.mkdir(exist_ok=True)
            shutil.copy2(item, packages / item.name)
    for file in (packages / "pywin32_system32").glob("*.dll"):              # site가 없으면 이 폴더를 찾지 못하므로 실행 파일 옆에 둔다.
        shutil.copy2(file, target / file.name)
    shutil.rmtree(packages / "comtypes" / "gen", ignore_errors=True)        # 이 PC의 Windows에 맞춰 만들어진 파일. 실행할 때 새로 만든다.
    (packages / "win32com" / "gen_py").mkdir(exist_ok=True)                 # 없으면 사용자의 %TEMP%\gen_py를 다른 파이썬과 함께 쓴다.
    (packages / "win32com" / "gen_py" / "__init__.py").write_text("", encoding="utf-8")
    (packages / "win32ui.py").write_text(NO_WIN32UI, encoding="utf-8")
    for pattern in QT:
        for file in (source / "PySide6").glob(pattern):
            goal = packages / "PySide6" / file.relative_to(source / "PySide6")
            goal.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(file, goal)
    for info in packages.glob("*.dist-info"):       # 라이선스와 이름만 남긴다. direct_url.json, RECORD에는 PC의 경로가 있을 수 있다.
        for name in ("RECORD", "direct_url.json", "INSTALLER", "REQUESTED"):
            (info / name).unlink(missing_ok=True)

    def cache(file: Path) -> None:
        shown = str(file.relative_to(target))
        try:
            compile_to(file, file.parent / "__pycache__" / f"{file.stem}.cpython-312.pyc", shown, 0)
        except Exception:       # 일부러 틀리게 쓴 견본 파일
            pass
    warnings.simplefilter("ignore", SyntaxWarning)        # 라이브러리의 오래된 표기
    with ThreadPoolExecutor(4) as pool:
        list(pool.map(cache, target.rglob("*.py")))


def copy_app(target: Path) -> None:
    for name in tracked():
        source, goal = ROOT / name, target / name
        goal.parent.mkdir(parents=True, exist_ok=True)
        if name in KEEP_SOURCE:
            text = source.read_text(encoding="utf-8")
            goal.write_text(text, encoding="utf-8", newline="\r\n" if name.startswith("config") else "\n")
        elif source.suffix == ".py":        # 주석과 설명에 사내 서버와 개발 기록이 있어 pyc로만 넣는다.
            compile_to(source, goal.with_suffix(".pyc"), name.replace("/", "\\"), 2)
        elif source.suffix == ".yaml":      # 같은 이유로 주석을 뺀다.
            data = yaml.safe_load(source.read_text(encoding="utf-8"))
            if name.endswith("config/settings.yaml"):
                data.pop("update", None)    # 개발 PC용 사내 저장소 주소
            goal.write_text(yaml.safe_dump(data, allow_unicode=True, sort_keys=False), encoding="utf-8")
        else:
            shutil.copy2(source, goal)
    shutil.copy2(HERE / "start.py", target / "start.py")


def private_values() -> dict[str, str]:
    """이 PC의 config_local.py에서 견본과 공통값에 없는 값. (이름 → 값)"""
    local = ROOT / "config_local.py"
    if not local.exists():
        return {}
    shared = "".join((ROOT / name).read_text(encoding="utf-8") for name in ("config.py", "config_local.example.py"))
    found = {}
    for node in ast.parse(local.read_text(encoding="utf-8-sig")).body:
        for value in ast.walk(node) if isinstance(node, ast.Assign) else ():
            if isinstance(value, ast.Constant) and isinstance(value.value, str) and len(value.value) >= 4 and value.value not in shared:
                found[f"{node.targets[0].id}:{value.lineno}"] = value.value
    return found


def check(folder: Path) -> None:
    """들어가면 안 되는 파일이나 값이 있으면 zip을 만들지 않는다."""
    names = {p.name for p in folder.rglob("*")}
    bad = [n for n in ("config_local.py", "plan.json", "evidence", ".git", "output") if n in names]
    bad += [f"경로가 너무 김: {shown}" for p in folder.rglob("*") if len(shown := str(p.relative_to(folder))) > LONGEST_PATH]
    home = [re.compile(re.escape(text.encode()), re.I) for text in (str(Path.home()), str(Path.home()).replace("\\", "/"), "192.168.3.174")]
    # 'test'처럼 흔한 글자의 일부와 겹치지 않게 낱말 전체로 찾는다. 파이썬과 라이브러리(runtime)는 설정값과 관계없다.
    values = {name: re.compile(rb"(?<![0-9A-Za-z_])" + re.escape(value.encode("utf-8")) + rb"(?![0-9A-Za-z_])") for name, value in private_values().items()}
    code = b"\n".join((ROOT / name).read_bytes() for name in tracked())
    common = {name for name, pattern in values.items() if pattern.search(code)}       # 예: 고객사 이름을 test로 적은 경우
    for file in (p for p in folder.rglob("*") if p.is_file()):
        data, shown = file.read_bytes(), file.relative_to(folder)
        bad += [f"{shown}: 이 PC의 경로나 사내 주소" for pattern in home if pattern.search(data)]
        if shown.parts[0] != "runtime":
            for name in (n for n, pattern in values.items() if pattern.search(data)):
                if name in common:
                    print(f"참고: {shown}에 config_local.py의 {name}과 같은 낱말이 있음 (원래 코드에 있는 낱말)")
                else:
                    bad.append(f"{shown}: config_local.py의 {name}")
    if bad:
        raise SystemExit("패키지에 넣으면 안 되는 것이 있어 멈춤:\n" + "\n".join(bad))


def needed_dlls(file: Path) -> list[str]:
    """실행 파일(64비트 PE)이 시작할 때 필요로 하는 DLL 이름."""
    data = file.read_bytes()
    header = struct.unpack_from("<I", data, 60)[0]
    count, size = struct.unpack_from("<H", data, header + 6)[0], struct.unpack_from("<H", data, header + 20)[0]
    table = struct.unpack_from("<I", data, header + 24 + 112 + 8)[0]
    sections = [struct.unpack_from("<8sIIII", data, header + 24 + size + 40 * number) for number in range(count)]

    def place(address):
        return next(address - start + raw for _, length, start, raw_length, raw in sections if start <= address < start + max(length, raw_length))
    names, entry = [], place(table) if table else 0
    while entry and (name := struct.unpack_from("<I", data, entry + 12)[0]):
        begin = place(name)
        names.append(data[begin:data.index(b"\0", begin)].decode("ascii").lower())
        entry += 20
    return names


def check_dlls(folder: Path) -> None:
    """필요한 DLL이 패키지나 Windows 기본 구성에 모두 있는지 확인한다. 이 PC에만 따로 설치된 DLL이면 고객사 PC에서 실행되지 않는다."""
    import win32api
    files = [p for p in folder.rglob("*") if p.suffix.lower() in (".dll", ".pyd", ".exe")]
    inside, outside = {p.name.lower() for p in files} | WINDOWS_DLL, {}
    for file in files:
        for name in needed_dlls(file):
            if name not in inside and not name.startswith(("api-ms-", "ext-ms-")):
                outside.setdefault(name, file.name)
    bad = []
    for name, user in outside.items():
        path = str(Path(os.environ["SystemRoot"]) / "System32" / name)
        try:
            language = win32api.GetFileVersionInfo(path, r"\VarFileInfo\Translation")[0]
            product = win32api.GetFileVersionInfo(path, rf"\StringFileInfo\{language[0]:04X}{language[1]:04X}\ProductName")
        except win32api.error:
            product = "없음"
        if "Operating System" not in product:
            bad.append(f"{name} ({user}이 사용, {product})")
    if bad:
        raise SystemExit("Windows에 기본으로 없는 DLL이 필요해 멈춤:\n" + "\n".join(bad))
    print(f"DLL 확인: 실행 파일 {len(files)}개, Windows의 DLL {len(outside)}개 사용")


def try_runtime(folder: Path) -> None:
    """패키지의 파이썬만으로 이 프로그램의 모든 모듈이 불러와지는지 확인한다. 빠진 라이브러리는 실행 중에야 드러나기 때문이다."""
    code = """
import importlib, pathlib, sys
sys.coinit_flags, sys.dont_write_bytecode = 0, True
app = pathlib.Path(sys.executable).parents[1] / "app"
engine = app / "policy_engine" / "src"
sys.path.insert(0, str(engine))
names = [p.relative_to(base).with_suffix("").as_posix().replace("/", ".") for base, top in ((app, "automation"), (app, "tests"), (engine, "cloudoc_e2e"))
         for p in (base / top).rglob("*.pyc")]
extra = ["pywinauto.application", "pywinauto.controls", "pywinauto.keyboard", "pywinauto.mouse", "win32com.client", "win32print", "docx", "pptx", "openpyxl",
         "lxml.etree", "PIL.PngImagePlugin", "PIL.JpegImagePlugin", "sqlite3", "ssl", "main"]
for name in names + extra:
    importlib.import_module(name)
print(len(names + extra))
"""
    done = subprocess.run([str(folder / "runtime" / PROGRAM), "-W", "ignore", "-c", code], capture_output=True, text=True, encoding="utf-8", errors="replace",
                          creationflags=subprocess.CREATE_NO_WINDOW)
    if done.returncode:
        raise SystemExit("패키지의 파이썬으로 불러오지 못한 모듈이 있어 멈춤:\n" + done.stderr[-1500:])
    print(f"불러오기 확인: 모듈 {done.stdout.strip()}개")
    shutil.rmtree(folder / "runtime" / "Lib" / "site-packages" / "comtypes" / "gen", ignore_errors=True)     # 확인하면서 생긴 파일
    for made in (folder / "runtime" / "Lib" / "site-packages" / "win32com" / "gen_py").glob("dicts.dat"):
        made.unlink()


def main() -> None:
    if sys.version_info[:2] != (3, 12) or sys.prefix == sys.base_prefix:
        raise SystemExit("setup.bat으로 만든 환경의 python으로 실행하세요. (이 파일의 맨 위 설명 참고)")
    commit = subprocess.run(["git", "describe", "--always", "--dirty"], cwd=ROOT, capture_output=True, text=True, check=True).stdout.strip()
    version = f"{date.today():%Y.%m.%d}-{commit}"
    folder = DIST / NAME
    if folder.exists():
        shutil.rmtree(folder)
    copy_runtime(folder / "runtime")
    copy_app(folder / "app")
    shutil.copy2(HERE / "launch.bat", folder / "ClouDoc 테스트 시작.bat")
    for text in HERE.glob("*.txt"):
        (folder / text.name).write_text(text.read_text(encoding="utf-8-sig").replace("{VERSION}", version), encoding="utf-8-sig", newline="\r\n")
    libraries = {d.metadata["Name"]: d.version for d in importlib.metadata.distributions() if d.metadata["Name"] != "pip"}
    (folder / "app" / "version.json").write_text(json.dumps({"version": version, "python": sys.version.split()[0], "libraries": libraries},
                                                              ensure_ascii=False, indent=1), encoding="utf-8")
    check_dlls(folder)
    try_runtime(folder)
    check(folder)
    files = sorted(p for p in folder.rglob("*") if p.is_file())
    listing = "".join(f"{hashlib.sha256(p.read_bytes()).hexdigest()}  {p.relative_to(folder)}\n" for p in files)
    (folder / "파일목록_SHA256.txt").write_text(listing, encoding="utf-8-sig", newline="\r\n")

    target = DIST / f"{NAME}_{version}.zip"
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
        for file in [*files, folder / "파일목록_SHA256.txt"]:
            archive.write(file, f"{NAME}/{file.relative_to(folder).as_posix()}")
    print(f"파일 {len(files) + 1}개, 풀었을 때 {sum(p.stat().st_size for p in files) / 1e6:.0f}MB, zip {target.stat().st_size / 1e6:.0f}MB")
    print(f"만든 파일: {target}\nSHA256: {hashlib.sha256(target.read_bytes()).hexdigest()}")


if __name__ == "__main__":
    main()
