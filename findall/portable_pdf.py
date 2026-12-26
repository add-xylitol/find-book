"""Portable fallback for the optional CoreText renderer. Only takes plain paragraphs."""

from reportlab.lib.colors import HexColor
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.cidfonts import UnicodeCIDFont
from reportlab.pdfgen import canvas
from reportlab.lib.utils import simpleSplit
from reportlab.lib.textsplit import wordSplit
from threading import Lock

_fonts = Lock()


def write(doc, path):
    with _fonts:
        if "STSong-Light" not in pdfmetrics.getRegisteredFontNames():
            pdfmetrics.registerFont(UnicodeCIDFont("STSong-Light"))
    pdf = canvas.Canvas(str(path), pagesize=(504, 720), pageCompression=1)
    pdf.setTitle(doc["title"])
    pdf.setAuthor(doc["author"])
    pages = 0

    def page():
        nonlocal pages
        if pages:
            pdf.showPage()
        pages += 1
        pdf.setFillColor(HexColor("#786b55"))
        pdf.setFont("Helvetica", 10)
        pdf.drawString(44, 32, "FIND BOOK    /    THE READING ROOM")
        pdf.drawRightString(460, 32, str(pages))
        pdf.setFillColor(HexColor("#2e2822"))
        return 665

    def paragraph(y, text, size, gap):
        if not text:
            return y
        face = "Times-Roman" if text.isascii() else "STSong-Light"
        for line in simpleSplit(text, face, size, 416):
            pieces = (
                wordSplit(line, 416, face, size)
                if pdfmetrics.stringWidth(line, face, size) > 416
                else [(0, line)]
            )
            for _, piece in pieces:
                if y < 62:
                    y = page()
                pdf.setFont(face, size)
                pdf.drawString(44, y, piece)
                y -= size * 1.65
        return y - gap

    y = page() - 128
    y = paragraph(y, doc["title"], 26, 18)
    y = paragraph(y, doc["author"], 16, 23)
    paragraph(y, doc["ref"], 10, 12)
    y = 0
    for chapter in doc["chapters"]:
        if chapter.get("long") or y < 150:
            y = page()
        y = paragraph(y, chapter["name"], 17, 10)
        for text in chapter["body"]:
            y = paragraph(y, text, 13, 8)
    pdf.save()
    return pages
