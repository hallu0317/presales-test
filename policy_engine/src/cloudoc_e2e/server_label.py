"""접속 주소 → 서버 이름표. 결과·기록 파일 이름(승인권자 점검·정책 원복 기록·정책 기준 …)을 서버마다 가른다.

192.168.x.y 는 짧게 'x.y'(예 200.7), 다른 IP 는 **전체**, 이름 주소면 그대로.
★ 12/22: 전엔 모든 IP 를 끝 두 자리로 줄였다 — PoC·고객사마다 주소가 바뀌면 192.168.1.10 과 172.16.1.10 이 같은
  '1.10' 이 되어, 한 고객사의 정책 원복 기록을 다른 고객사 서버에 쓸 수 있었다. 이름표를 만드는 곳은 모두 이 함수를 쓴다.
"""
from __future__ import annotations

from urllib.parse import urlparse


def label_of(base_url: str, default: str = "server") -> str:
    host = urlparse(base_url or "").hostname or ""
    if not host:
        return default
    parts = host.split(".")
    if len(parts) == 4 and all(p.isdigit() for p in parts) and parts[:2] == ["192", "168"]:
        return ".".join(parts[2:])
    return host
