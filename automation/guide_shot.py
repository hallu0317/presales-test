"""매뉴얼용 캡처: 필요한 창과 메뉴만 오려내고, 누를 곳에 빨간 테두리를 그린다.

바탕화면이나 뒤에 있는 다른 창은 흰색으로 지운다. 영역은 (왼쪽, 위, 오른쪽, 아래) 화면 좌표이며,
모두 실제 창과 UI 요소에서 읽은 값이다. (좌표를 추측하지 않는다)
"""
import ctypes
import re
import time
from ctypes import wintypes
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageGrab, ImageOps

import config
from automation import drives, uia
from automation.ui_inspect import MENU_CLASS, visible_windows

WINDOW_SIZE = (1000, 680)   # 탐색기와 Edge 창을 이 크기로 맞춰 글자가 잘 보이게 한다.
WINDOW_PLACE = (40, 30)
MARGIN = 20                 # 그림 바깥쪽 흰 여백
PAD = 12                    # 오려낼 때 내용 주위에 남기는 간격
RED, LINE = (226, 32, 32), 2
TITLE_SIZE, TITLE_GAP = 18, 30    # 그림 위에 적는 위치와 이름의 글자 크기, 줄 간격
HIGHLIGHT = getattr(config, "CAPTURE_HIGHLIGHT", True)  # False면 빨간 테두리를 그리지 않는다.


# --- 영역 계산 ---
def rect_of(element) -> tuple:
    """UI 요소 또는 컨트롤의 창 번호가 차지하는 영역."""
    if isinstance(element, int):
        import win32gui
        return win32gui.GetWindowRect(element)
    r = element.rectangle()
    return r.left, r.top, r.right, r.bottom


def window_rect(handle: int) -> tuple:
    """창의 보이는 테두리. (Windows가 창 둘레에 두는 투명한 여백은 뺀다)"""
    r = wintypes.RECT()
    if ctypes.windll.dwmapi.DwmGetWindowAttribute(wintypes.HWND(handle), 9, ctypes.byref(r), ctypes.sizeof(r)):
        import win32gui
        return win32gui.GetWindowRect(handle)
    # 테두리 1픽셀은 뒤의 바탕화면이 비치므로 뺀다.
    return r.left + 1, r.top + 1, r.right - 1, r.bottom - 1


def union(rects) -> tuple:
    left, top, right, bottom = zip(*rects)
    return min(left), min(top), max(right), max(bottom)


def overlap(a, b):
    """두 영역이 겹치는 부분. 겹치지 않으면 None."""
    box = max(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), min(a[3], b[3])
    return box if box[0] < box[2] and box[1] < box[3] else None


def grow(box, size: int) -> tuple:
    return box[0] - size, box[1] - size, box[2] + size, box[3] + size


def menu_rects() -> list[tuple]:
    return [window_rect(w["handle"]) for w in visible_windows() if w["class"] == MENU_CLASS]


# --- 창 정리 ---
def resize(handle: int) -> None:
    """창을 캡처하기 좋은 크기와 위치로 옮긴다."""
    import win32con
    import win32gui
    win32gui.ShowWindow(handle, win32con.SW_RESTORE)
    win32gui.SetWindowPos(handle, 0, *WINDOW_PLACE, *WINDOW_SIZE, win32con.SWP_NOZORDER | win32con.SWP_NOACTIVATE)


def in_front(handle: int) -> bool:
    """맨 앞 창이 이 창이거나, 이 창에 딸린 팝업인지 확인한다.

    바탕화면과 작업 표시줄도 탐색기와 같은 프로그램이므로, 프로그램이 같은지로는 판단하지 않는다.
    """
    import win32gui
    front = win32gui.GetForegroundWindow()
    if not front:
        return False
    owner = 3   # GA_ROOTOWNER: 팝업을 띄운 맨 처음 창
    return front == handle or win32gui.GetAncestor(front, owner) == win32gui.GetAncestor(handle, owner)


def bring_to_front(handle: int) -> None:
    for _ in range(5):      # 방금 닫힌 창 때문에 바로 앞으로 오지 않을 수 있어 잠깐 다시 시도한다.
        if in_front(handle):
            break
        uia.window(handle).set_focus()
        time.sleep(0.3)
    if not in_front(handle):
        raise RuntimeError("대상 창이 다른 창에 가려져 있음")
    # 마우스를 화면 오른쪽 끝으로 치워 말풍선이나 강조 표시가 캡처에 남지 않게 한다.
    user32 = ctypes.windll.user32
    user32.SetCursorPos(user32.GetSystemMetrics(0) - 2, user32.GetSystemMetrics(1) // 2)


# --- 그림 만들기 ---
def save(path: Path, areas, marks=(), crop=None, title=()) -> None:
    """areas(창과 메뉴)만 남긴 그림을 저장한다. crop이 있으면 그 범위로 자른다. title: 그림 위에 적을 (항목, 내용)"""
    areas = [a for a in areas if a[2] - a[0] > 10 and a[3] - a[1] > 10]
    if not areas:
        raise RuntimeError("캡처할 창이 없음")
    user32 = ctypes.windll.user32
    origin = user32.GetSystemMetrics(76), user32.GetSystemMetrics(77)  # 모니터가 여러 대일 때의 왼쪽 위
    screen = ImageGrab.grab(all_screens=True)
    whole = (*origin, origin[0] + screen.width, origin[1] + screen.height)
    box = overlap(crop or union(areas), whole)
    if not box:
        raise RuntimeError("캡처할 영역이 화면 밖에 있음")
    image = Image.new("RGB", (box[2] - box[0], box[3] - box[1]), "white")
    for area in areas:
        part = overlap(area, box)
        if part:
            piece = screen.crop((part[0] - origin[0], part[1] - origin[1], part[2] - origin[0], part[3] - origin[1]))
            image.paste(piece, (part[0] - box[0], part[1] - box[1]))
    draw = ImageDraw.Draw(image)
    for mark in marks if HIGHLIGHT else ():
        part = overlap(grow(mark, 3), box)
        if part:
            draw.rectangle((part[0] - box[0], part[1] - box[1], part[2] - box[0] - 1, part[3] - box[1] - 1),
                           outline=RED, width=LINE)
    image = ImageOps.expand(image, 1, (208, 213, 219))
    path.parent.mkdir(parents=True, exist_ok=True)
    with_title(ImageOps.expand(image, MARGIN, "white"), title).save(path)


def with_title(image: Image.Image, title) -> Image.Image:
    """캡처를 건드리지 않고 그 위쪽 여백에 위치와 이름을 크게 적는다. 화면의 작은 글자를 읽지 않아도 알 수 있게 한다."""
    if not title:
        return image
    from automation.proof_card import INK, SOFT, font, wrap      # proof_card도 이 파일을 쓴다.
    bold, plain = font(TITLE_SIZE, True), font(TITLE_SIZE)
    left = MARGIN + round(max(plain.getlength(name) for name, _ in title)) + 16
    lines = [(name, wrap(text, bold, image.width - left - MARGIN, 3)) for name, text in title]
    height = MARGIN + sum(TITLE_GAP * (text.count("\n") + 1) for _, text in lines)
    page = Image.new("RGB", (image.width, image.height + height - MARGIN // 2), "white")
    page.paste(image, (0, page.height - image.height))
    draw, y = ImageDraw.Draw(page), MARGIN
    for name, text in lines:
        draw.text((MARGIN, y), name, font=plain, fill=SOFT)
        for line in text.split("\n"):
            draw.text((left, y), line, font=bold, fill=INK)
            y += TITLE_GAP
    return page


# --- 화면별 범위 ---
def find_row(rows, path: Path):
    """탐색기 목록에서 path의 줄. (확장자를 숨긴 경우도 허용)"""
    return uia.only([r for r in rows if uia.name_of(r) in (path.name, path.stem)])


def explorer_rows(items) -> list:
    return [i for i in items if i.element_info.control_type == "ListItem" and i.element_info.class_name == "UIItem"]


def name_rect(row, path: Path) -> tuple:
    """줄 전체가 아니라 아이콘부터 파일 이름 글자까지의 영역."""
    names = [c for c in row.children() if c.element_info.automation_id == "System.ItemNameDisplay"]
    name = rect_of(names[0]) if names else rect_of(row)
    left = min(name[0], rect_of(row)[0])
    # 이름 칸은 글자보다 넓으므로, 줄 높이로 어림한 아이콘과 글자의 폭만큼만 두른다.
    height = name[3] - name[1]
    width = int(height * (1.4 + sum(0.36 if c.isascii() else 0.62 for c in path.name)))
    return left, name[1], min(name[2], left + width), name[3]


def menu_x(crumbs, name: tuple, row: tuple) -> int | None:
    """우클릭할 가로 위치. 메뉴는 누른 곳의 오른쪽에 열리므로, 이름과 경로의 오른쪽을 눌러야 둘 다 보인다.

    같은 줄 안에 그럴 자리가 없으면 None.
    """
    x = max(name[2], crumbs[2] if crumbs else 0) + PAD
    return x if x < row[2] - PAD else None


def menu_x_of(handle: int, row, path: Path) -> int | None:
    return menu_x(address_crumbs(uia.elements(handle), path.drive), name_rect(row, path), rect_of(row))


def place_title(path: Path, files=()) -> list[tuple]:
    """그림 위에 적을 위치와 이름. 예: [("위치", "부서문서함 (Y:) > 자동화도구테스트"), ("폴더", "공유폴더")]"""
    box = drives.box_of(path)
    where = " > ".join([f"{box} ({path.drive})" if box else path.drive, *path.parent.parts[1:]])
    return [("위치", where), ("폴더" if not files and path.is_dir() else "파일", ", ".join(p.name for p in files or [path]))]


def row_icon(handle: int, path: Path):
    """탐색기 목록에서 path의 아이콘 부분 그림. 줄을 찾지 못하거나 창이 가려져 있으면 None."""
    import win32gui
    row = find_row(explorer_rows(uia.elements(handle)), path)
    if not row:
        return None
    left, top, _right, bottom = name_rect(row, path)
    box = left, top, left + int((bottom - top) * 1.3), bottom
    # 다른 창이 덮고 있으면 그 창의 그림을 아이콘으로 잘못 읽게 된다.
    def shown():
        return all(win32gui.GetAncestor(win32gui.WindowFromPoint(p), 2) == handle for p in (box[:2], (box[2], box[3] - 1)))
    if not shown():
        return None
    icon = ImageGrab.grab(box, all_screens=True)
    return icon if shown() else None


def icon_changed(before, after) -> bool:
    """두 아이콘이 다른 그림인지 비교한다. 선택 표시처럼 옅은 배경색 차이는 무시한다."""
    if before is None or after is None or before.size != after.size:
        return False
    colors = ImageChops.difference(before.convert("RGB"), after.convert("RGB")).getdata()
    return sum(max(c) > 70 for c in colors) >= 12


def explorer_view(handle: int, path: Path, menu_marks=(), files=()) -> dict:
    """탐색기의 주소와 파일 목록만 남기는 범위. 리본 메뉴와 왼쪽 폴더 목록은 뺀다.

    files: 여러 파일을 표시할 때의 경로 목록. 없으면 path 하나만 표시한다.
    menu_marks: 우클릭 메뉴에서 누를 항목의 영역. 있으면 메뉴까지 담는다.
    """
    frame = window_rect(handle)
    items = uia.elements(handle)
    lists = [i for i in items if i.element_info.class_name == "UIItemsView"]
    rows = explorer_rows(items)
    crumbs = address_crumbs(items, path.drive)
    marks, menus = [], menu_rects() if menu_marks else []
    if crumbs:
        marks.append(crumbs)
    found = [(find_row(rows, p), p) for p in files or [path]]
    names = [name_rect(row, p) for row, p in found if row]
    if names:
        marks.append(union(names))
    if not lists or not crumbs:  # 구조가 다른 탐색기는 창 전체를 담는다.
        return {"areas": [frame, *menus], "marks": [*marks, *menu_marks], "crop": None, "title": place_title(path, files)}
    left = min(crumbs[0], rect_of(lists[0])[0]) - PAD
    seen = [rect_of(r) for r in rows] or [rect_of(lists[0])]
    right, bottom = max(r[2] for r in seen), max(r[3] for r in seen)
    if menus:
        # 긴 메뉴는 누를 항목의 조금 아래까지만 담는다.
        right = max(right, *(m[2] for m in menus))
        bottom = max(bottom, *(m[3] + 60 for m in menu_marks))
        menus = [(m[0], m[1], m[2], min(m[3], bottom + PAD)) for m in menus]
    crop = (left, crumbs[1] - PAD, right + PAD, bottom + PAD)
    # 주소가 파일 목록보다 왼쪽에서 시작하면 왼쪽 폴더 목록의 끝부분이 함께 잘려 나오므로, 목록 아래쪽은 목록부터만 남긴다.
    files_left, files_top = rect_of(lists[0])[:2]
    shown = [(frame[0], frame[1], frame[2], files_top), (max(frame[0], files_left), files_top, frame[2], frame[3])]
    return {"areas": [*shown, *menus], "marks": [*marks, *menu_marks], "crop": crop, "title": place_title(path, files)}


def address_crumbs(items, drive: str):
    """주소 표시줄에서 드라이브 이름부터 현재 폴더까지의 영역. 찾지 못하면 None."""
    for bar in items:
        info = bar.element_info
        if info.control_type == "ToolBar" and info.automation_id == "1001" and re.match(r"(주소|Address):", uia.name_of(bar)):
            parts = uia.elements(bar, "SplitButton", "Button", "MenuItem")     # 마지막 폴더는 MenuItem일 때가 있다.
        elif info.automation_id == "PART_BreadcrumbBar" or info.class_name.endswith("BreadcrumbBar"):  # Windows 11
            parts = uia.elements(bar, "SplitButton", "Button", "ListItem", "Text")
        else:
            continue
        starts = [rect_of(p)[0] for p in parts if drive and f"({drive.upper()})" in uia.name_of(p).upper()]
        shown = [rect_of(p) for p in parts if not starts or rect_of(p)[0] >= min(starts)]
        return union(shown) if shown else rect_of(bar)
    return None


def content_view(handle: int, *elements) -> dict:
    """안내 화면(예: 복사 완료)의 그림과 글자, 버튼만 남기는 범위."""
    box = grow(union(rect_of(e) for e in elements if e), 2 * PAD)
    return {"areas": [window_rect(handle)], "crop": overlap(box, window_rect(handle))}


def edge_view(handle: int, page, others=()) -> dict:
    """Edge의 주소창과 페이지 내용. 내용이 없는 아래쪽은 자른다. others: 함께 담을 요소나 창의 영역."""
    frame = window_rect(handle)
    shown = [rect_of(e) for e in uia.elements(page, "Text", "Button", "Hyperlink", "Edit", "Image")] if page else []
    others = [o for o in others if overlap(o, frame)]
    inside = [r for r in [*shown, *others] if overlap(r, frame)]   # 알림창이 떠 있으면 페이지는 읽히지 않는다.
    if not inside:
        return {"areas": [frame], "crop": None}
    bottom = min(frame[3], max(r[3] for r in inside) + 3 * PAD)
    return {"areas": [frame], "crop": (frame[0], frame[1], frame[2], bottom)}


def current_view():
    """지금 보고 있는 창과 열린 메뉴. 이 프로그램의 창만 떠 있으면 None. (기능 모니터링용)"""
    import win32gui
    front = win32gui.GetForegroundWindow()
    areas = [window_rect(w["handle"]) for w in visible_windows() if w["handle"] == front and w["class"] != MENU_CLASS]
    if not areas or win32gui.GetClassName(front) in ("Progman", "WorkerW", "Shell_TrayWnd"):
        areas = []
    areas += menu_rects()
    return {"areas": areas} if areas else None
