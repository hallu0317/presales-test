"""보고서에 바로 넣는 탐색기 복사 차단 증빙 그림. 방법마다 실제 화면과 확인한 결과를 한 장에 모은다.

실제 캡처를 그대로 쓰고 자르거나 줄이기만 한다. 테두리와 이름표는 그 위에 그린 표시이며, 그림 아래에 그렇게 적는다.
"""
from dataclasses import dataclass

from PIL import Image, ImageDraw

from automation.guide_shot import grow, overlap, union
from automation.proof_card import BLOCKED, COLORS, INK, LINE, NOTE, PAPER, SHOWN, SOFT, font, screen, tag, wrap

SOURCE, TARGET = (30, 94, 168), (90, 70, 150)       # 복사할 항목과 붙여 넣을 곳의 색. 판정의 색과 겹치지 않게 한다.
WIDTH, PAD, BAR, FOOT = 1800, 32, 56, 112
TAG, TAG_HEIGHT = 20, 38     # 이름표의 글자 크기와 높이


@dataclass
class Attempt:
    """복사 시도 한 번. 영역은 모두 shot 안의 좌표이다."""
    method: str
    verdict: str            # proof_card의 BLOCKED, SHOWN, UNCLEAR
    popup_text: str
    time: str
    shot: Image.Image       # 시도한 직후의 실제 화면
    source: tuple           # 원본 폴더 창
    target: tuple           # 대상 폴더 창
    items: tuple | None     # 원본 창에서 고른 항목들의 자리
    popup: tuple | None     # 차단 팝업의 자리
    names: list             # 복사하려고 한 항목
    arrived: list           # 대상 폴더에 생긴 항목

    def scene(self) -> tuple:
        parts = [self.source, self.target, *([self.popup] if self.popup else [])]
        left, top, right, bottom = grow(union(parts), 16)
        return overlap((left, top - TAG_HEIGHT, right, bottom), (0, 0, *self.shot.size))      # 위쪽은 창의 이름표 자리

    def marks(self) -> list[tuple]:
        """(영역, 이름표, 색)"""
        marks = [(self.items, f"① 복사할 항목 {len(self.names)}개", SOURCE)] if self.items else []
        marks.append((self.target, "② 붙여 넣을 곳", TARGET))
        if self.popup:
            marks.append((self.popup, "③ 팝업", COLORS[self.verdict]))
        return marks

    def picture(self, size: tuple) -> Image.Image:
        """화면에 테두리를 그린 그림. 이름표는 파일 이름과 팝업의 글자를 가리지 않게 테두리의 바깥 위쪽에 붙인다."""
        scene = self.scene()
        page = screen(self.shot, scene, size, [(area, "", color, False) for area, _, color in self.marks()])
        draw, scale = ImageDraw.Draw(page), size[0] / (scene[2] - scene[0])
        for area, name, color in self.marks():
            tag(draw, ((area[0] - scene[0]) * scale - 1, max(0, (area[1] - scene[1]) * scale - TAG_HEIGHT)), name, color, TAG)
        return page


def sheet(attempts: list[Attempt], title: str, lines: list[str]) -> Image.Image:
    """방법마다 위에서 아래로 한 칸씩. 제목 줄에 판정, 아래에 팝업 문구와 대상 폴더에 생긴 파일을 적는다."""
    inner, top = WIDTH - 2 * PAD, 100 + 34 * len(lines) + 70
    heights = [round(inner * (s[3] - s[1]) / (s[2] - s[0])) for s in (a.scene() for a in attempts)]
    page = Image.new("RGB", (WIDTH, top + sum(BAR + h + FOOT + 28 for h in heights) + 40), "white")
    draw = ImageDraw.Draw(page)
    draw.text((PAD, 28), title, font=font(40, True), fill=INK)
    for n, line in enumerate(lines):
        draw.text((PAD, 92 + 34 * n), wrap(line, font(22), inner, 1), font=font(22), fill=SOFT)
    x = PAD
    for verdict, color in COLORS.items():
        count = sum(a.verdict == verdict for a in attempts)
        if count:
            text = f"{verdict} {count}건"
            draw.text((x, top - 62), text, font=font(30, True), fill=color)
            x += font(30, True).getlength(text) + 40
    y = top
    for a, height in zip(attempts, heights):
        color, bottom = COLORS[a.verdict], y + BAR + height + FOOT
        draw.rectangle((PAD, y + BAR + height, WIDTH - PAD, bottom), fill=PAPER)
        page.paste(a.picture((inner, height)), (PAD, y + BAR))
        draw.rectangle((PAD, y, WIDTH - PAD, y + BAR), fill=color)
        draw.text((PAD + 16, y + BAR // 2), a.method, font=font(27, True), fill="white", anchor="lm")
        draw.text((WIDTH - PAD - 16, y + BAR // 2), a.verdict, font=font(30, True), fill="white", anchor="rm")
        rows = [("팝업", a.popup_text or "뜨지 않음", INK),
                ("대상 폴더에 생긴 항목", ", ".join(a.arrived) or "없음 (복사되지 않음)", COLORS[SHOWN if a.arrived else BLOCKED])]
        for n, (name, value, ink) in enumerate(rows):
            line = y + BAR + height + 16 + 42 * n
            draw.text((PAD + 16, line), name, font=font(22, True), fill=SOFT)
            draw.text((PAD + 270, line), wrap(value, font(22), inner - 420, 1), font=font(22, True), fill=ink)
        draw.text((WIDTH - PAD - 16, y + BAR + height + 16), a.time, font=font(20), fill=SOFT, anchor="ra")
        draw.rectangle((PAD, y, WIDTH - PAD, bottom), outline=color, width=4)
        y = bottom + 28
    draw.text((PAD, page.height - 38), NOTE, font=font(17), fill=SOFT)
    draw.rectangle((0, 0, WIDTH - 1, page.height - 1), outline=LINE)
    return page
