"""보고서에 바로 넣는 화면캡처 금지 증빙 그림: 시도 하나를 보여 주는 카드와, 전체를 한 장에 모은 요약표.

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
EMPTY = "문서가 열려 있지만 처음부터 캡처에서\n제외되어 화면을 담을 수 없음"


@dataclass
class Attempt:
    """캡처 시도 한 번. 영역은 모두 after 그림 안의 좌표이다."""
    document: str           # 엑셀
    file: str
    method: str             # Win+Shift+S
    verdict: str            # BLOCKED, SHOWN, UNCLEAR
    short: str              # 요약표에 넣는 짧은 설명
    detail: str
    time: str               # 시도한 시각
    before: Image.Image | None      # 문서가 보일 때의 화면. 처음부터 캡처에서 제외되었으면 None
    before_time: str
    after: Image.Image      # 캡처를 시도했을 때의 화면
    window: tuple           # 문서 창의 자리
    alert: tuple | None = None
    hidden: bool = False    # 문서 창이 캡처에서 제외되었는지
    title: str = ""         # 열려 있는 문서 창의 제목 (창에서 읽은 값)
    program: str = ""       # 문서를 연 프로그램의 이름과 번호
    extra: list = field(default_factory=list)       # 함께 담을 다른 영역 (캡처 도구 모음)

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


def marks_of(a: Attempt) -> list[tuple]:
    """결과 화면에서 볼 곳. 막힌 이유(가려진 자리, 알림) 또는 그대로 보이는 문서를 가리킨다."""
    if a.verdict == SHOWN:
        return [(a.window, "문서가 그대로 보임", COLORS[SHOWN], False)]
    if a.verdict == UNCLEAR:
        return [(a.window, "직접 확인 필요", COLORS[UNCLEAR], True)]
    marks = [(a.window, "문서가 가려진 자리", COLORS[BLOCKED], True)] if a.hidden else []
    return marks + ([(a.alert, "", COLORS[BLOCKED], False)] if a.alert else [])


def card(a: Attempt, info: str) -> Image.Image:
    """시도 하나의 증빙. info: 계정, 정책 등 모든 카드에 같은 내용"""
    width, pad, half = 1600, 32, (1600 - 3 * 32) // 2
    size, scene = (half, 560), a.scene()
    page = Image.new("RGB", (width, 956), "white")
    draw = ImageDraw.Draw(page)
    color = COLORS[a.verdict]
    draw.rectangle((0, 0, width, 96), fill=color)
    draw.text((pad, 48), f"{a.document} · {a.method}", font=font(36, True), fill="white", anchor="lm")
    draw.text((width - pad, 48), a.verdict, font=font(42, True), fill="white", anchor="rm")
    draw.text((pad, 112), wrap(f"문서: {a.file}  |  시도: {a.time}  |  {info}", font(20), width - 2 * pad, 1), font=font(20), fill=SOFT)
    heads = (f"1. 캡처를 시도하기 전{f' ({a.before_time})' if a.before else ''}", f"2. {a.method} 실행 결과")
    shots = (screen(a.before, scene, size, missing=a.opened()), screen(a.after, scene, size, marks_of(a), above=a.above()))
    for n, (head, shot) in enumerate(zip(heads, shots)):
        left = pad + n * (half + pad)
        draw.text((left, 156), head, font=font(24, True), fill=INK)
        page.paste(shot, (left, 198))
    draw.multiline_text((pad, 780), wrap(f"결과: {a.detail}", font(24), width - 2 * pad), font=font(24), fill=INK, spacing=8)
    draw.text((pad, 912), NOTE, font=font(17), fill=SOFT)
    draw.rectangle((0, 0, width - 1, page.height - 1), outline=LINE)
    return page


def sheet(attempts: list[Attempt], methods, title: str, lines: list[str]) -> Image.Image:
    """문서마다 한 줄, 캡처 방법마다 한 칸인 요약표. lines: 제목 아래에 적을 계정, 정책, 시각"""
    documents = list(dict.fromkeys(a.document for a in attempts))
    pad, name, cell, shot, row = 32, 150, 470, (450, 270), 370
    width, top = 2 * pad + name + cell * (len(methods) + 1), 128 + 34 * len(lines) + 100
    page = Image.new("RGB", (width, top + row * len(documents) + 60), "white")
    draw = ImageDraw.Draw(page)
    draw.text((pad, 28), title, font=font(40, True), fill=INK)
    for n, line in enumerate(lines):
        draw.text((pad, 96 + 34 * n), line, font=font(22), fill=SOFT)
    x = pad
    for verdict in COLORS:
        count = sum(a.verdict == verdict for a in attempts)
        if count:
            text = f"{verdict} {count}건"
            draw.text((x, top - 98), text, font=font(28, True), fill=COLORS[verdict])
            x += font(28, True).getlength(text) + 40
    draw.rectangle((pad, top - 48, width - pad, top - 4), fill=PAPER)
    for n, head in enumerate(["문서를 연 모습", *methods]):
        draw.text((pad + name + cell * n, top - 26), head, font=font(22, True), fill=INK, anchor="lm")
    for r, document in enumerate(documents):
        y = top + row * r + 12
        mine = {a.method: a for a in attempts if a.document == document}
        draw.text((pad + 8, y + 8), document, font=font(24, True), fill=INK)
        first = next((a for a in mine.values() if a.before), next(iter(mine.values())))
        page.paste(screen(first.before, overlap(grow(first.window, 24), (0, 0, *first.after.size)), shot, text_size=18,
                          missing=wrap_lines(first.opened(), font(18), shot[0] - 20)), (pad + name, y))
        for n, method in enumerate(methods, start=1):
            left, a = pad + name + cell * n, mine.get(method)
            if a is None:
                draw.text((left, y + 8), "실행하지 않음", font=font(20), fill=SOFT)
                continue
            page.paste(screen(a.after, a.scene(), shot, marks_of(a), 18, above=a.above()), (left, y))
            draw.rectangle((left, y, left + shot[0] - 1, y + shot[1] - 1), outline=COLORS[a.verdict], width=4)
            draw.text((left, y + shot[1] + 8), a.verdict, font=font(24, True), fill=COLORS[a.verdict])
            draw.text((left, y + shot[1] + 42), wrap(a.short, font(18), shot[0], 1), font=font(18), fill=SOFT)
        draw.line((pad, y + row - 14, width - pad, y + row - 14), fill=LINE)
    draw.text((pad, page.height - 42), NOTE, font=font(18), fill=SOFT)
    draw.rectangle((0, 0, width - 1, page.height - 1), outline=LINE)
    return page
