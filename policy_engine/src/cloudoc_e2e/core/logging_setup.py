from __future__ import annotations

import logging

_CONFIGURED = False


def get_logger(name: str) -> logging.Logger:
    return logging.getLogger(f"cloudoc.{name}")


def configure(level: int = logging.INFO) -> None:
    """pytest 밖에서(스크립트 실행 등) 쓰는 최소 로깅 설정."""
    global _CONFIGURED
    if _CONFIGURED:
        return
    logging.basicConfig(
        level=level,
        format="%(asctime)s %(levelname)-5s %(name)s | %(message)s",
        datefmt="%H:%M:%S",
    )
    _CONFIGURED = True
