"""외부DRM 반출물(.cDRM) 경량 검증.

'파일이 열리는가'는 검증하지 않는다 — .cDRM 은 뷰어 에이전트(drm_setup)+권한이 있어야 열리고,
"권한 없인 안 열림"이 정상이라 여는 것 자체가 판정 근거가 못 된다(사용자 확인 2026-09-18).

대신 **안 열고도 되는** 두 가지를 본다(CLAUDE.md: 판정은 동작으로):
  1. DRM 컨테이너인가 — 실측: .cDRM 은 ZIP 기반 패키지(매직 'PK\\x03\\x04'), 원본보다 훨씬 큼.
  2. 평문이 노출되지 않았나 — 대상 문서에 심은 고유 마커가 .cDRM 안에서 **안 나와야** 한다
     (= 내용이 암호화/포장됨). 마커는 scratch 문서(e2e-<id>.txt)로 신청할 때만 의미 있다.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .core.logging_setup import get_logger

log = get_logger("drm_artifact")

#: 알려진 컨테이너 매직. 실측(2026-09-18): .cDRM 은 PK(zip). 서버/버전 따라 늘 수 있어 목록으로.
_CONTAINER_MAGICS = {
    b"PK\x03\x04": "zip",
    b"PK\x05\x06": "zip(empty)",
    b"MZ": "pe",
}


@dataclass
class DrmArtifactCheck:
    path: str
    exists: bool = False
    size: int = 0
    container_kind: str | None = None      # zip / pe / None(불명)
    is_container: bool = False
    marker_checked: bool = False
    plaintext_exposed: bool = False        # 마커가 파일 안에 그대로 보이면 True(=결함)
    ok: bool = False
    notes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "path": self.path, "exists": self.exists, "size": self.size,
            "container_kind": self.container_kind, "is_container": self.is_container,
            "marker_checked": self.marker_checked, "plaintext_exposed": self.plaintext_exposed,
            "ok": self.ok, "notes": self.notes,
        }


def verify_drm_artifact(
    path: str | Path,
    *,
    original_marker: str | None = None,
    min_size: int = 1024,
) -> DrmArtifactCheck:
    """받은 .cDRM 을 열지 않고 검증한다.

    Args:
        path: 다운로드된 .cDRM 경로.
        original_marker: 대상 문서에 심은 고유 문자열(scratch 문서 내용/상관 ID).
            주면 이 문자열이 파일 안에 **없어야** 통과(평문 미노출 = 암호화됨).
        min_size: 이보다 작으면 컨테이너로 보지 않는다(포장 안 된 정황).

    Returns:
        DrmArtifactCheck. ok = 컨테이너 O + 크기 충족 + 평문 노출 X.
    """
    p = Path(path)
    chk = DrmArtifactCheck(path=str(p))
    if not p.exists():
        chk.notes.append("파일 없음")
        return chk
    chk.exists = True
    data = p.read_bytes()
    chk.size = len(data)

    head = data[:8]
    for magic, kind in _CONTAINER_MAGICS.items():
        if head.startswith(magic):
            chk.container_kind = kind
            chk.is_container = True
            break
    if not chk.is_container:
        chk.notes.append(f"알려진 컨테이너 매직 아님(head={head[:4].hex()}) — 포장 안 됐을 수 있음")
    if chk.size < min_size:
        chk.notes.append(f"크기 {chk.size}B < {min_size}B — 포장 안 된 정황")

    if original_marker:
        chk.marker_checked = True
        chk.plaintext_exposed = _marker_in_content(p, data, original_marker, chk)
        if chk.plaintext_exposed:
            chk.notes.append(f"⚠️ 평문 마커 '{original_marker}' 가 내용에 노출됨 — 암호화 안 됨(결함)")

    chk.ok = (
        chk.is_container
        and chk.size >= min_size
        and not (chk.marker_checked and chk.plaintext_exposed)
    )
    log.info("DRM 아티팩트 검증: %s", chk.to_dict())
    return chk


def _bytes_has(blob: bytes, marker: str) -> bool:
    return (marker.encode("utf-8", "ignore") in blob
            or marker.encode("utf-16-le", "ignore") in blob)


def _marker_in_content(path: Path, data: bytes, marker: str, chk: "DrmArtifactCheck") -> bool:
    """마커가 문서 **내용**에 평문으로 있나. zip 컨테이너는 항목명(=파일명)을 제외하고
    각 항목의 **압축 해제된 내용**만 검사한다(파일명 오탐 방지). 항목이 암호화돼 못 읽으면
    노출 아님으로 본다(못 읽음 = 평문 아님)."""
    import zipfile

    if not zipfile.is_zipfile(path):
        # 컨테이너가 아니면 원본 그대로일 수 있으니 전체를 본다.
        return _bytes_has(data, marker)
    try:
        with zipfile.ZipFile(path) as zf:
            for info in zf.infolist():
                if info.is_dir():
                    continue
                try:
                    content = zf.read(info)          # 암호화면 여기서 예외 → 못 읽음(노출 아님)
                except Exception:
                    chk.notes.append(f"항목 '{info.filename}' 읽기 불가(암호화 정황) — 평문 아님")
                    continue
                if _bytes_has(content, marker):
                    chk.notes.append(f"항목 '{info.filename}' 내용에 마커 노출")
                    return True
    except Exception as exc:
        chk.notes.append(f"zip 검사 실패({exc}) — 전체 바이트로 폴백")
        return _bytes_has(data, marker)
    return False
