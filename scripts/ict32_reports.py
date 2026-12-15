"""Build the ICT report set using ReportLab 5.1.3 and PyMuPDF."""
from pathlib import Path
import re

import pymupdf
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen.canvas import Canvas
from reportlab.lib.colors import HexColor

ROOT = Path(__file__).resolve().parents[1] / "docs/ICT-3.2"
OUT = ROOT / "参赛材料包"
OUT.mkdir(exist_ok=True)
for face, name in [("body", "msyh"), ("bold", "msyhbd")]:
    pdfmetrics.registerFont(TTFont(face, "C:/Windows/Fonts/" + name + ".ttc"))
ink, teal, gray = "#102C40", "#006C65", "#395165"
links = [("原年报  P.128", "2025-04-26/1223329277"), ("修订年报  P.128", "2026-04-30/1225266738"),
         ("更正公告  P.02", "2026-04-30/1225266670")]


def render(title, pages):
    path = OUT / (title.replace(" ", "_") + "_ICT_3.2.pdf")
    c = Canvas(str(path), pagesize=(595, 842), invariant=True)
    c.setTitle("天序明衡  |  " + title)
    c.setAuthor("TemisGuard")

    def line(x, y, s, size, color=ink, face="body"):
        if x + pdfmetrics.stringWidth(s, face, size) > 561:
            raise ValueError(s)
        c.setFillColor(HexColor(color))
        c.setFont(face, size)
        c.drawString(x, 842-y, s)

    def wrap(x, y, s, size, width, color, lead):
        row = ""
        for token in re.findall(r"[a-zA-Z0-9_.,/]+|.", s):
            if pdfmetrics.stringWidth(row+token, "body", size) > width and token not in "，。：、；”？）":
                line(x, y, row, size, color)
                y += lead
                row = ""
            row += token
        line(x, y, row, size, color)
        return y

    for i, page in enumerate(pages, 1):
        heading, intro, *blocks, note = page.strip().splitlines()
        if len(blocks) != 6:
            raise ValueError(heading)
        c.bookmarkPage(str(i))
        c.addOutlineEntry(heading, str(i))
        c.setFillColor(HexColor(ink))
        c.rect(0, 778, 595, 64, fill=1, stroke=0)
        line(42, 40, "天序明衡    /    TEMISGUARD", 12, "#FFFFFF", "bold")
        line(354, 40, title + "    ·    ICT 3.2", 10, "#A9E1D8")
        line(42, 123, heading, 23, ink, "bold")
        if wrap(43, 161, intro, 13, 503, teal, 22) > 207:
            raise ValueError(intro)
        for j in range(3):
            y = 242 + j*137
            c.setStrokeColor(HexColor("#CDDCDC"))
            c.line(42, 842-y+24, 551, 842-y+24)
            line(43, y, f"{i}.{j+1}", 11, teal, "bold")
            line(88, y, blocks[2*j][4:], 14, ink, "bold")
            if wrap(88, y+27, blocks[2*j+1], 11.5, 457, gray, 19) > y+87:
                raise ValueError(heading)
        c.setFillColor(HexColor("#E7F5F1"))
        c.rect(42, 123, 510, 76, fill=1, stroke=0)
        wrap(57, 674, note[2:], 11, 474, teal, 19)
        line(43, 757, "公开依据", 9, gray)
        for n, (label, slug) in enumerate(links):
            x = 118 + 131*n
            line(x, 757, label, 9, teal, "bold")
            c.linkURL("https://static.cninfo.com.cn/finalpage/" + slug + ".PDF",
                      (x, 80, x+100, 98), relative=0)
        line(43, 805, "688439     /     财报更正与历史判断复核", 9, gray)
        line(493, 805, f"0{i}   /   0{len(pages)}", 10, teal, "bold")
        c.showPage()
    c.save()
    with pymupdf.open(path) as pdf:
        for p, source in zip(pdf, pages, strict=True):
            text = "".join(p.get_text().split())
            for row in source.strip().splitlines():
                if "".join(row.lstrip("#> ").split()) not in text:
                    raise ValueError(row)
            if len(p.get_links()) != 3:
                raise ValueError(path)
            p.get_pixmap(matrix=pymupdf.Matrix(.55, .55))
        print(path.name, len(pdf))


if __name__ == "__main__":
    for doc in re.split("^# ", (ROOT / "报告底稿.md").read_text(encoding="utf8"), flags=re.M)[1:]:
        title, *pages = re.split("^## ", doc, flags=re.M)
        render(title.strip(), pages)
