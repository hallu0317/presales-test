"""작업 표시줄을 뺀 화면 전체를 덮는 흰 창. 스크린 워터마크가 잘 보이게 하는 배경으로 쓴다.

다른 창들의 맨 위로 올리지만 '항상 위' 창으로 두지는 않는다. 그러면 워터마크까지 가릴 수 있다.
"""
import threading

CLASS_NAME = "CloudocTestWhiteScreen"


class WhiteScreen:
    """with WhiteScreen() as handle: 형태로 쓴다. 창은 따로 만든 스레드에서 돌아가 테스트를 기다리게 하지 않는다."""

    def __init__(self):
        self.handle = 0
        self.ready = threading.Event()
        self.thread = threading.Thread(target=self._run, daemon=True)

    def __enter__(self) -> int:
        self.thread.start()
        if not self.ready.wait(5) or not self.handle:
            raise RuntimeError("흰 배경 창을 만들지 못함")
        return self.handle

    def __exit__(self, *_):
        import win32con
        import win32gui
        win32gui.PostMessage(self.handle, win32con.WM_CLOSE, 0, 0)
        self.thread.join(5)

    def put_behind(self, window: int) -> None:
        """window 바로 뒤로 옮긴다. 그 사이에 있던 다른 창은 모두 가려진다."""
        import win32con
        import win32gui
        win32gui.SetWindowPos(self.handle, window, 0, 0, 0, 0, win32con.SWP_NOMOVE | win32con.SWP_NOSIZE | win32con.SWP_NOACTIVATE)

    def _run(self):
        import win32api
        import win32con
        import win32gui

        def destroyed(*_):
            win32gui.PostQuitMessage(0)
            return 0

        kind = win32gui.WNDCLASS()
        kind.lpszClassName, kind.hInstance = CLASS_NAME, win32api.GetModuleHandle(None)
        kind.hbrBackground = win32gui.GetStockObject(win32con.WHITE_BRUSH)
        kind.lpfnWndProc = {win32con.WM_DESTROY: destroyed}
        try:
            atom = win32gui.RegisterClass(kind)
            left, top, right, bottom = win32api.GetMonitorInfo(win32api.MonitorFromPoint((0, 0)))["Work"]     # 주 모니터
            self.handle = win32gui.CreateWindowEx(
                win32con.WS_EX_TOOLWINDOW | win32con.WS_EX_NOACTIVATE, atom, "흰 배경", win32con.WS_POPUP,
                left, top, right - left, bottom - top, 0, 0, kind.hInstance, None)
            # 잠깐 '항상 위'로 올렸다 풀면, 마우스나 활성 창을 건드리지 않고 보통 창들의 맨 위에 놓인다.
            flags = win32con.SWP_NOMOVE | win32con.SWP_NOSIZE | win32con.SWP_NOACTIVATE | win32con.SWP_SHOWWINDOW
            for place in (win32con.HWND_TOPMOST, win32con.HWND_NOTOPMOST):
                win32gui.SetWindowPos(self.handle, place, 0, 0, 0, 0, flags)
            win32gui.UpdateWindow(self.handle)
        finally:
            self.ready.set()
        win32gui.PumpMessages()
        win32gui.UnregisterClass(atom, kind.hInstance)
