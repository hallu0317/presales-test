"""보고서에 바로 넣는 화면캡처 금지 증빙 그림. 문서를 연 모습과 캡처 방법별 결과를 한 장에 모은다.

실제 캡처를 그대로 쓰고 자르거나 줄이기만 한다. 테두리와 이름표는 설명을 위해 그 위에 그린 표시이며, 그림 아래에 그렇게 적는다.
"""
import os
from dataclasses import dataclass, field
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from automation.guide_shot import grow, overlap, union

BLOCKED, SHOWN, UNCLEAR = "차단됨", "차단되지 않음", "확인 필요"
COLORS = {BLOCKED: (27, 127, 59), SHOWN: (198, 40, 40), UNCLEAR: (178, 106, 0)}
INK, SOFT, LINE, PAPER = (31, 41, 51), (82, 96, 109), (208, 213, 219), (243, 245, 247)
NOTE = "화면 그림은 실제 캡처입니다. 색 테두리와 이름표는 설명을 위해 그린 표시입니다."
DRAWN_NOTE = "'문서를 연 모습'은 실제 캡처가 아니라 창 제목과 문서 내용으로 그린 그림입니다. 다른 그림은 실제 캡처이며, 색 테두리와 이름표는 그린 표시입니다."
DRAWN = "그린 그림 (실제 캡처 아님)"
EMPTY = "문서가 열려 있지만 처음부터 캡처에서\n제외되어 화면을 담을 수 없음"


@dataclass
class Attempt:
    """캡처 시도 한 번. 영역은 모두 after 그림 안의 좌표이다."""
    document: str           # 엑셀
    file: str
    method: str             # Win+Shift+S. 결과 칸의 제목으로도 쓴다.
    verdict: str            # BLOCKED, SHOWN, UNCLEAR
    short: str              # 그림 아래에 넣는 짧은 설명
    time: str               # 시도한 시각
    before: Image.Image | None      # 문서가 보일 때의 화면. 처음부터 캡처에서 제외되었으면 None
    after: Image.Image      # 캡처를 시도했을 때의 화면
    window: tuple           # 문서 창의 자리
    alert: tuple | None = None
    hidden: bool = False    # 문서 창이 캡처에서 제외되었는지
    title: str = ""         # 열려 있는 문서 창의 제목 (창에서 읽은 값)
    program: str = ""       # 문서를 연 프로그램의 이름과 번호
    extra: list = field(default_factory=list)       # 함께 담을 다른 영역 (캡처 도구)
    extra_name: str = ""     # extra에 붙일 이름표. 문서가 차단되면 캡처 도구 창도 검게 찍힐 수 있어 무엇인지 적는다.
    text: str = ""          # 파일에서 읽은 문서 내용. 화면을 찍을 수 없을 때 문서의 모습을 그리는 데 쓴다.

    def opened(self) -> str:
        """문서가 보이는 화면이 없을 때 대신 적는, 열려 있다는 근거."""
        return f"{EMPTY}\n\n열린 창: {self.title}\n프로그램: {self.program}"

    def above(self) -> list[tuple]:
        return [*([self.alert] if self.alert else []), *self.extra]

    def scene(self) -> tuple:
        """문서, 알림 창, 캡처 도구가 모두 들어가는 범위."""
        return overlap(grow(union([self.window, *self.above()]), 24), (0, 0, *self.after.size))


def font(size: int, bold: bool = False):
    path = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts" / ("malgunbd.ttf" if bold else "malgun.ttf")
    try:
        return ImageFont.truetype(str(path), size)
    except OSError:
        return ImageFont.load_default(size)


def wrap(text: str, kind, width: int, limit: int = 3) -> str:
    """width에 맞게 줄을 나눈다. limit줄을 넘으면 줄임표로 끝낸다."""
    lines, line = [], ""
    for char in " ".join(text.split()):
        if kind.getlength(line + char) > width:
            cut = line.rfind(" ")
            head, line = (line[:cut], line[cut + 1:]) if cut > len(line) // 2 else (line, "")
            lines.append(head)
        line += char
    lines.append(line)
    if len(lines) > limit:
        lines = lines[:limit]
        lines[-1] = lines[-1][:-1] + "…"
    return "\n".join(lines)


def wrap_lines(text: str, kind, width: int) -> str:
    """줄마다 따로 wrap한다."""
    return "\n".join(wrap(line, kind, width, 2) for line in text.split("\n"))


def fit(image: Image.Image, size: tuple) -> tuple[Image.Image, float]:
    scale = min(size[0] / image.width, size[1] / image.height)
    return image.resize((max(1, round(image.width * scale)), max(1, round(image.height * scale))), Image.LANCZOS), scale


def tag(draw, place: tuple, text: str, color: tuple, size: int) -> None:
    kind = font(size, True)
    box = draw.textbbox(place, text, font=kind)
    pad = size // 3
    draw.rectangle((place[0], place[1], box[2] + 2 * pad, box[3] + 2 * pad), fill=color)
    draw.text((place[0] + pad, place[1] + pad // 2), text, font=kind, fill="white")


def dashed(draw, box: tuple, color: tuple, width: int = 3, dash: int = 12) -> None:
    left, top, right, bottom = box
    for x in range(int(left), int(right), dash * 2):
        for y in (top, bottom):
            draw.line((x, y, min(x + dash, right), y), fill=color, width=width)
    for y in range(int(top), int(bottom), dash * 2):
        for x in (left, right):
            draw.line((x, y, x, min(y + dash, bottom)), fill=color, width=width)


def screen(shot: Image.Image | None, scene: tuple, size: tuple, marks=(), text_size: int = 20, missing: str = EMPTY,
           above=()) -> Image.Image:
    """화면을 scene만큼 잘라 size 안에 맞춘 그림. marks: (영역, 이름표, 색, 점선 여부). above: 점선이 가리지 않게 할 영역"""
    page = Image.new("RGB", size, PAPER)
    draw = ImageDraw.Draw(page)
    if shot is None:
        draw.multiline_text((size[0] / 2, size[1] / 2), missing, font=font(text_size), fill=SOFT, anchor="mm", align="center", spacing=8)
    else:
        small, scale = fit(shot.convert("RGB").crop(scene), size)
        left, top = (size[0] - small.width) // 2, (size[1] - small.height) // 2
        page.paste(small, (left, top))
        for area, name, color, broken in marks:
            box = [left + (area[0] - scene[0]) * scale, top + (area[1] - scene[1]) * scale,
                   left + (area[2] - scene[0]) * scale, top + (area[3] - scene[1]) * scale]
            if broken:
                dashed(draw, box, color)
                for part in filter(None, (overlap(p, scene) for p in above)):       # 알림 창의 글자 위로 점선이 지나가지 않게 한다.
                    place = [round((v - scene[n % 2]) * scale) for n, v in enumerate(part)]
                    page.paste(small.crop(place), (left + place[0], top + place[1]))
            else:
                draw.rectangle(box, outline=color, width=3)
            if name:
                tag(draw, (box[0], box[1]), name, color, text_size)
    draw.rectangle((0, 0, size[0] - 1, size[1] - 1), outline=LINE)
    return page


def drawn(a: Attempt, size: tuple) -> Image.Image:
    """화면을 찍을 수 없는 문서의 모습을 창 제목과 내용으로 그린 그림. 실제 캡처로 보이지 않게 이름표를 붙인다."""
    page = Image.new("RGB", size, (222, 226, 230))
    draw = ImageDraw.Draw(page)
    draw.rectangle((0, 0, size[0], 40), fill="white")
    draw.text((16, 20), wrap(a.title, font(18), size[0] - 32, 1), font=font(18), fill=INK, anchor="lm")
    left, right = size[0] // 8, size[0] * 7 // 8
    draw.rectangle((left, 64, right, size[1]), fill="white", outline=LINE)
    lines = "\n".join(wrap(line, font(24), right - left - 80, 2) for line in a.text.strip().split("\n")[:5])
    draw.multiline_text((left + 40, 110), lines, font=font(24), fill=INK, spacing=10)
    kind = font(18, True)
    tag(draw, (size[0] - kind.getlength(DRAWN) - 26, size[1] - 48), DRAWN, SOFT, 18)
    return page


def marks_of(a: Attempt) -> list[tuple]:
    """결과 화면에서 볼 곳. 막힌 이유(가려진 자리, 알림) 또는 그대로 보이는 문서를 가리킨다."""
    tools = [(box, a.extra_name, SOFT, False) for box in a.extra if a.extra_name]
    if a.verdict == SHOWN:
        return tools + [(a.window, "문서가 그대로 보임", COLORS[SHOWN], False)]
    if a.verdict == UNCLEAR:
        return tools + [(a.window, "직접 확인 필요", COLORS[UNCLEAR], True)]
    marks = [(a.window, "문서가 가려진 자리", COLORS[BLOCKED], True)] if a.hidden else []
    return marks + tools + ([(a.alert, "", COLORS[BLOCKED], False)] if a.alert else [])


def sheet(attempts: list[Attempt], methods, title: str, lines: list[str]) -> Image.Image:
    """문서마다 한 묶음. 문서를 연 모습과 캡처 방법별 결과를 두 칸씩 놓는다. lines: 제목 아래에 적을 문서, 계정, 정책, 시각"""
    documents = list(dict.fromkeys(a.document for a in attempts))
    pad, bar, shot = 32, 50, (652, 430)
    rows = (len(methods) + 2) // 2
    row, head = bar + shot[1] + 60, 44 if len(documents) > 1 else 0
    width, top = 3 * pad + 2 * shot[0], 100 + 34 * len(lines) + 60
    page = Image.new("RGB", (width, top + len(documents) * (head + rows * row) + 44), "white")
    draw = ImageDraw.Draw(page)
    draw.text((pad, 28), title, font=font(40, True), fill=INK)
    for n, line in enumerate(lines):
        draw.text((pad, 92 + 34 * n), wrap(line, font(22), width - 2 * pad, 1), font=font(22), fill=SOFT)
    x = pad
    for verdict in COLORS:
        count = sum(a.verdict == verdict for a in attempts)
        if count:
            text = f"{verdict} {count}건"
            draw.text((x, top - 58), text, font=font(28, True), fill=COLORS[verdict])
            x += font(28, True).getlength(text) + 40
    note = NOTE
    for d, document in enumerate(documents):
        y = top + d * (head + rows * row)
        mine = {a.method: a for a in attempts if a.document == document}
        first = next((a for a in mine.values() if a.before), next(iter(mine.values())))
        if head:
            draw.text((pad, y), first.file, font=font(26, True), fill=INK)
        for n, method in enumerate(["문서를 연 모습", *methods]):
            left, line = pad + n % 2 * (shot[0] + pad), y + head + n // 2 * row
            a = mine.get(method)
            color = COLORS[a.verdict] if a else SOFT
            draw.rectangle((left, line, left + shot[0] - 1, line + bar), fill=color)
            draw.text((left + 14, line + bar // 2), method, font=font(24, True), fill="white", anchor="lm")
            if n == 0 and first.before is None and first.text.strip():
                picture = drawn(first, shot)
                note = DRAWN_NOTE
                draw.text((left, line + bar + shot[1] + 8), "처음부터 캡처가 차단되어 실제 화면은 찍을 수 없음", font=font(20), fill=INK)
            elif n == 0:
                picture = screen(first.before, overlap(grow(first.window, 24), (0, 0, *first.after.size)), shot,
                                 missing=wrap_lines(first.opened(), font(20), shot[0] - 20))
            elif a is None:
                picture = screen(None, (), shot, missing="실행하지 않음")
            else:
                picture = screen(a.after, a.scene(), shot, marks_of(a), above=a.above())
                draw.text((left + shot[0] - 14, line + bar // 2), a.verdict, font=font(28, True), fill="white", anchor="rm")
                draw.text((left, line + bar + shot[1] + 8), f"{a.short} ({a.time[11:]})", font=font(20), fill=INK)
            page.paste(picture, (left, line + bar))
            draw.rectangle((left, line, left + shot[0] - 1, line + bar + shot[1] - 1), outline=color, width=4)
    draw.text((pad, page.height - 38), note, font=font(17), fill=SOFT)
    draw.rectangle((0, 0, width - 1, page.height - 1), outline=LINE)
    return page
