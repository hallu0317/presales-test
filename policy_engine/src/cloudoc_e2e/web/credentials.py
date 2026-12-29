"""웹 로그인 정보(아이디·비밀번호) — **Windows 자격 증명 관리자**에만 둔다(10/19 사용자 결정).

왜: 10/19부터 웹 세션이 마지막 동작 뒤 20분이면 끝난다. 사람이 매번 save_login 으로 다시 로그인하면
실행이 끊긴다 → 세션이 죽었을 때 테스트가 **스스로 다시 로그인**하게 한다(auto_login.py).

원칙:
- 비밀번호는 **파일·환경변수·로그·run.json 어디에도 쓰지 않는다.** 이 PC·이 Windows 계정의 자격 증명 관리자에만.
  공유 폴더(VM)·GitLab 으로 새어 나갈 길이 없다. 넣는 건 사람이 프로그램 화면(run.bat)에서 한다.
- 서버마다·역할마다 따로: 대상 이름 `cloudoc-e2e:<서버 주소>:<역할>` (예: cloudoc-e2e:192.168.200.5:8443:approver).
- 추가 설치 없이 advapi32(CredWriteW/CredReadW/CredDeleteW)를 ctypes 로 부른다 — ClouDoc 이 pip 를 자주 막아서
  팀원 설치를 늘리지 않으려고(keyring 패키지 대신).
"""
from __future__ import annotations

import ctypes
import sys
from ctypes import wintypes
from urllib.parse import urlparse

PREFIX = "cloudoc-e2e"
_CRED_TYPE_GENERIC = 1
_CRED_PERSIST_LOCAL_MACHINE = 2   # 로그오프·재부팅 뒤에도 남는다(이 Windows 계정에만)
_ERROR_NOT_FOUND = 1168


class _CREDENTIAL(ctypes.Structure):
    _fields_ = [
        ("Flags", wintypes.DWORD), ("Type", wintypes.DWORD), ("TargetName", wintypes.LPWSTR),
        ("Comment", wintypes.LPWSTR), ("LastWritten", wintypes.FILETIME),
        ("CredentialBlobSize", wintypes.DWORD), ("CredentialBlob", ctypes.POINTER(ctypes.c_ubyte)),
        ("Persist", wintypes.DWORD), ("AttributeCount", wintypes.DWORD), ("Attributes", ctypes.c_void_p),
        ("TargetAlias", wintypes.LPWSTR), ("UserName", wintypes.LPWSTR),
    ]


def available() -> bool:
    return sys.platform == "win32"


def server_key(base_url: str) -> str:
    """'https://192.168.200.5:8443/' → '192.168.200.5:8443'."""
    u = urlparse(base_url)
    return f"{u.hostname}:{u.port}" if u.port else str(u.hostname or base_url)


def target(base_url: str, role: str) -> str:
    return f"{PREFIX}:{server_key(base_url)}:{role}"


def _api():
    adv = ctypes.WinDLL("advapi32", use_last_error=True)
    adv.CredWriteW.argtypes = [ctypes.POINTER(_CREDENTIAL), wintypes.DWORD]
    adv.CredWriteW.restype = wintypes.BOOL
    adv.CredReadW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                              ctypes.POINTER(ctypes.POINTER(_CREDENTIAL))]
    adv.CredReadW.restype = wintypes.BOOL
    adv.CredDeleteW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD]
    adv.CredDeleteW.restype = wintypes.BOOL
    adv.CredFree.argtypes = [ctypes.c_void_p]
    adv.CredFree.restype = None
    return adv


def save(base_url: str, role: str, login: str, password: str) -> None:
    """저장(같은 서버·역할이면 덮어씀). 실패하면 OSError."""
    if not available():
        raise OSError("Windows 에서만 로그인 정보를 저장할 수 있습니다.")
    if not login or not password:
        raise ValueError("아이디와 비밀번호를 둘 다 넣어 주세요.")
    blob = password.encode("utf-16-le")
    buf = (ctypes.c_ubyte * len(blob)).from_buffer_copy(blob)
    cred = _CREDENTIAL()
    cred.Type = _CRED_TYPE_GENERIC
    cred.TargetName = target(base_url, role)
    cred.Comment = "ClouDoc E2E 자동 로그인(run.bat 에서 넣음)"
    cred.CredentialBlobSize = len(blob)
    cred.CredentialBlob = ctypes.cast(buf, ctypes.POINTER(ctypes.c_ubyte))
    cred.Persist = _CRED_PERSIST_LOCAL_MACHINE
    cred.UserName = login
    if not _api().CredWriteW(ctypes.byref(cred), 0):
        raise OSError(f"자격 증명 저장 실패(오류 {ctypes.get_last_error()})")


def load(base_url: str, role: str) -> tuple[str, str] | None:
    """(아이디, 비밀번호). 없으면 None. ★ 돌려받은 비밀번호를 로그·기록에 남기지 않는다."""
    if not available():
        return None
    api = _api()
    ptr = ctypes.POINTER(_CREDENTIAL)()
    if not api.CredReadW(target(base_url, role), _CRED_TYPE_GENERIC, 0, ctypes.byref(ptr)):
        err = ctypes.get_last_error()
        if err == _ERROR_NOT_FOUND:
            return None
        raise OSError(f"자격 증명 읽기 실패(오류 {err})")
    try:
        c = ptr.contents
        blob = ctypes.string_at(c.CredentialBlob, c.CredentialBlobSize)
        return (c.UserName or ""), blob.decode("utf-16-le")
    finally:
        api.CredFree(ptr)


def written_at(base_url: str, role: str) -> float | None:
    """자격 증명이 **마지막으로 저장된 시각**(유닉스 초) — 비밀이 아니다. 없으면 None.
    자동 로그인 멈춤을 '그 뒤에 새로 넣었나'로 풀 때 쓴다(10/20)."""
    if not available():
        return None
    api = _api()
    ptr = ctypes.POINTER(_CREDENTIAL)()
    if not api.CredReadW(target(base_url, role), _CRED_TYPE_GENERIC, 0, ctypes.byref(ptr)):
        return None
    try:
        ft = ptr.contents.LastWritten
        ticks = (ft.dwHighDateTime << 32) | ft.dwLowDateTime   # 1601-01-01 부터 100ns
        return ticks / 10_000_000 - 11_644_473_600
    finally:
        api.CredFree(ptr)


def login_id(base_url: str, role: str) -> str:
    """저장된 아이디만(화면 표시용 — 비밀번호는 절대 안 돌려준다). 없으면 ''."""
    try:
        found = load(base_url, role)
    except OSError:
        return ""
    return found[0] if found else ""


def delete(base_url: str, role: str) -> bool:
    if not available():
        return False
    if _api().CredDeleteW(target(base_url, role), _CRED_TYPE_GENERIC, 0):
        return True
    if ctypes.get_last_error() == _ERROR_NOT_FOUND:
        return False
    raise OSError(f"자격 증명 지우기 실패(오류 {ctypes.get_last_error()})")
