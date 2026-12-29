"""클립보드 읽기와 쓰기 (글자만)."""
import time


def _open():
    """다른 프로그램이 클립보드를 쓰는 중이면 잠시 기다렸다가 다시 연다."""
    import pywintypes
    import win32clipboard
    for attempt in range(20):
        try:
            win32clipboard.OpenClipboard()
            return win32clipboard
        except pywintypes.error:
            if attempt == 19:
                raise
            time.sleep(0.1)


def change_number() -> int:
    """클립보드가 바뀔 때마다 커지는 번호. 복사가 실제로 됐는지 확인할 때 쓴다."""
    import win32clipboard
    return win32clipboard.GetClipboardSequenceNumber()


def read_text() -> str:
    board = _open()
    try:
        if not board.IsClipboardFormatAvailable(board.CF_UNICODETEXT):
            return ""
        return board.GetClipboardData(board.CF_UNICODETEXT) or ""
    finally:
        board.CloseClipboard()


def write_text(text: str) -> None:
    board = _open()
    try:
        board.EmptyClipboard()
        board.SetClipboardText(text, board.CF_UNICODETEXT)
    finally:
        board.CloseClipboard()
