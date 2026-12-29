"""화면 캡처."""
import re
import time
from pathlib import Path

from PIL import ImageChops, ImageGrab

import config


def safe_name(text: str) -> str:
    """Windows 파일 이름에 쓸 수 없는 문자와 공백을 제거한다."""
    return re.sub(r'[\\/:*?"<>|\s]+', "", text) or "이름없음"


def grab():
    return ImageGrab.grab(all_screens=config.CAPTURE_ALL_SCREENS)


def capture(folder: Path, name: str) -> Path:
    """현재 화면을 '이름.png'로 저장하고 경로를 돌려준다."""
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{name}.png"
    grab().save(path, compress_level=3)  # 캡처가 많아 압축보다 속도를 우선한다.
    return path


def wait_settled(timeout: float = 1.5) -> bool:
    """화면이 더 바뀌지 않을 때까지 기다린다. (고정 대기 대신 사용)

    작게 줄인 화면을 0.15초 간격으로 비교해, 연속으로 같으면 바로 끝낸다.
    로딩 애니메이션처럼 계속 바뀌는 화면은 timeout까지만 기다린다.
    """
    def small():
        return grab().convert("L").resize((192, 108))

    deadline = time.monotonic() + timeout
    try:
        before = small()
        while time.monotonic() < deadline:
            time.sleep(0.15)
            after = small()
            # 밝기 차이가 12를 넘는 점이 5개 이하면 같은 화면으로 본다. (커서 깜박임 무시)
            if sum(ImageChops.difference(before, after).histogram()[13:]) <= 5:
                return True
            before = after
    except OSError:  # 화면이 잠겨 캡처할 수 없는 상태. 캡처 단계에서 따로 기록된다.
        pass
    return False


def is_blank(image) -> bool:
    """화면 전체가 한 가지 색이면 True. (보안 프로그램이 캡처를 막으면 검게 나온다)"""
    return all(low == high for low, high in image.convert("RGB").getextrema())
