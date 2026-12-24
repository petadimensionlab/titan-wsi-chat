"""Editable documents and structured tables for the allowlisted slide summary."""
import csv
from html import escape
from io import BytesIO, StringIO

from docx import Document
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Mm, Pt, RGBColor
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from reportlab.lib.colors import HexColor
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.cidfonts import UnicodeCIDFont
from reportlab.platypus import Paragraph, SimpleDocTemplate

from chat_local import METRICS, _context
from exports import report_scenes, scenes
import report_session

FORMATS = {
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "csv": "text/csv",
    "pdf": "application/pdf",
}
TITLE = "TITAN 研究レポート"
INK = "102D41"
TEAL = "08746C"
PDF_FONT = "HeiseiKakuGo-W5"
pdfmetrics.registerFont(UnicodeCIDFont(PDF_FONT))


def rows(rec, analysis, demo):
    """Include one metric per row and retain unrounded numeric values."""
    ctx = _context(rec, analysis)
    titan = ctx["TITAN"]
    yield "区分", "項目", "項目キー", "値", "単位"
    yield "レポート", "利用区分", "report_type", "合成デモ" if demo else "研究用", ""
    if ref := ctx.get("reference"):
        yield "出典", "データ", "dataset", "PanNuke fold1 Lung · Gamper et al. 2019, 2020 / RationAI · CC BY-NC-SA 4.0", ""
        yield "出典", "行（0始まり）", "row", ref["row"], ""
        for key, title in (("tile_counts","画像全体"), ("roi_counts","選択範囲")):
            for name, value in ref.get(key, {}).items():
                yield "参照核", title, key+"_"+name, value, "個"
        for axis, value in zip("xywh", ref.get("roi_xywh", [])):
            yield "参照核", "矩形", "roi_"+axis, value, "px"
    if "n_patches" in titan:
        yield "TITAN", "解析パッチ数", "n_patches", titan["n_patches"], "枚"
    if "pred" in titan:
        yield "TITAN", "予測クラス", "pred", titan["pred"], ""
    for name, score in titan.get("scores", {}).items():
        yield "TITAN", f"{name} の予測スコア", f"score_{name}", score, ""
    for source, group in (("conch", "CONCH"), ("tissue", "組織クラスタ")):
        for key, value in ctx.get(source, {}).items():
            label = "腫瘍・上皮" if source == "tissue" and key == "frac_tumor" else METRICS[key][0]
            unit = "µm" if key.endswith("_um") else "比率（0～1）"
            yield group, label, key, value, unit
    if nuclei := ctx.get("nuclei"):
        group = "小型濃染核の探索"
        tumor = nuclei["mode"] == "tumor"
        yield group, "解析範囲", "mode", "推定腫瘍パッチ" if tumor else "指定した範囲", ""
        for key, label, unit in (
            ("regions", "解析したパッチ数" if tumor else "解析した範囲数", "枚" if tumor else "件"),
            ("total_patches", "推定腫瘍パッチ総数", "枚"),
            ("count", "候補数", "個"),
            ("area_mm2", "背景を含む解析面積", "mm²"),
            ("density", "候補密度", "個/mm²"),
        ):
            if nuclei[key] is not None:
                yield group, label, key, nuclei[key], unit
        for axis, label, value in zip("xywh", ("X", "Y", "幅", "高さ"), analysis.get("roi") or ()):
            yield group, "ROI " + label, "roi_" + axis, value, "px"
        for axis, value in zip("xy", analysis.get("mpp", ())):
            yield group, "画素サイズ " + axis.upper(), "mpp_" + axis, value, "µm/px"
        yield group, "一部抽出", "sampled", nuclei["sampled"], ""
    for title, lines in scenes(rec, analysis):
        if title == "結果を読むときの注意":
            for line in lines:
                yield title, "注意事項", "", line, ""


def spreadsheet(data, output, session):
    book = Workbook()
    book.properties.title = TITLE
    book.properties.creator = "TITAN"
    sheet = book.active
    sheet.title = "研究指標"
    for row in data:
        sheet.append(row)
    format_sheet(sheet, (24, 45, 31, 56, 16))
    overview = book.create_sheet("セッション概要")
    overview.append(("ブラウザーに記録した操作",))
    for line in report_session.summary(session):
        overview.append((line,))
    format_sheet(overview, (72,))
    history = book.create_sheet("セッション履歴")
    history.append(report_session.HEADERS)
    for row in report_session.rows(session):
        history.append(row)
    format_sheet(history, (29, 27, 23, 17, 17, 12, 13, 13, 13, 13, 13, 23, 25, 18, 15, 42))
    book.save(output)


def format_sheet(sheet, widths):
    sheet.freeze_panes = "A2"
    sheet.auto_filter.ref = sheet.dimensions
    for index, width in enumerate(widths, 1):
        sheet.column_dimensions[get_column_letter(index)].width = width
    for row in sheet.iter_rows():
        header = row[0].row == 1
        background = TEAL if header else "EEF7F6" if row[0].row % 2 == 0 else "FFFFFF"
        for cell in row:
            cell.fill = PatternFill("solid", fgColor=background)
            cell.font = Font(name="Yu Gothic", size=11, bold=header, color="FFFFFF" if header else INK)
            cell.alignment = Alignment(vertical="center")
        sheet.row_dimensions[row[0].row].height = 20


def word(pages, output, demo, session):
    doc = Document()
    doc.core_properties.title = TITLE
    doc.core_properties.author = "TITAN"
    section = doc.sections[0]
    section.page_width = Mm(210)
    section.page_height = Mm(297)
    section.top_margin = section.bottom_margin = Mm(21)
    section.left_margin = section.right_margin = Mm(24)
    for name, size, leading, color, bold, before, after in (
        ("Normal", 11, 16, INK, False, 0, 3),
        ("Subtitle", 10, 15, TEAL, True, 0, 6),
        ("Title", 24, 32, INK, True, 0, 13),
        ("Heading 1", 14, 20, TEAL, True, 10, 5),
    ):
        style = doc.styles[name]
        style.font.name = "Yu Gothic"
        fonts = style.element.get_or_add_rPr().rFonts
        fonts.set(qn("w:eastAsia"), "Yu Gothic")
        for attribute in ("asciiTheme", "hAnsiTheme", "eastAsiaTheme", "cstheme"):
            fonts.attrib.pop(qn(f"w:{attribute}"), None)
        style.font.size = Pt(size)
        style.font.color.rgb = RGBColor.from_string(color)
        style.font.bold = bold
        style.font.italic = False
        language = OxmlElement("w:lang")
        language.set(qn("w:eastAsia"), "ja-JP")
        style.element.get_or_add_rPr().append(language)
        style.paragraph_format.space_before = Pt(before)
        style.paragraph_format.space_after = Pt(after)
        style.paragraph_format.line_spacing = Pt(leading)
    for border in doc.styles["Title"].element.xpath("./w:pPr/w:pBdr/w:bottom"):
        border.set(qn("w:val"), "nil")
    doc.add_paragraph("合成デモ" if demo else "研究用", style="Subtitle")
    doc.add_paragraph(TITLE, style="Title")
    for title, lines in pages:
        doc.add_heading(title, level=1)
        for line in lines:
            doc.add_paragraph(line)
    doc.add_heading("タブの操作履歴", level=1)
    for line in report_session.summary(session):
        doc.add_paragraph(line)
    if session:
        doc.add_paragraph("ブラウザーに記録した操作と集計値")
        table = doc.add_table(rows=1, cols=4)
        table.style = "Table Grid"
        header = table.rows[0]
        header._tr.get_or_add_trPr().append(OxmlElement("w:tblHeader"))
        for cell, name in zip(header.cells, ("日時（UTC）", "操作", "スライド", "範囲・結果")):
            cell.text = name
        for event in session:
            values = (event["time"][:19].replace("T", " "), report_session.EVENTS[event["event"]],
                      str(event.get("slide", "")), report_session.detail(event))
            row = table.add_row()
            row._tr.get_or_add_trPr().append(OxmlElement("w:cantSplit"))
            for cell, value in zip(row.cells, values):
                cell.text = value
    doc.save(output)


def pdf(pages, output, demo):
    styles = {
        name: ParagraphStyle(name, fontName=PDF_FONT, fontSize=size, leading=leading,
                             textColor=HexColor("#" + color), wordWrap="CJK",
                             spaceBefore=before, spaceAfter=after, keepWithNext=keep)
        for name, size, leading, color, before, after, keep in (
            ("kicker", 10, 15, TEAL, 0, 7, True),
            ("title", 24, 31, INK, 0, 15, True),
            ("heading", 14, 20, TEAL, 10, 4, True),
            ("body", 11, 16, INK, 0, 2, False),
        )
    }
    story = [Paragraph("合成デモ" if demo else "研究用", styles["kicker"]),
             Paragraph(TITLE, styles["title"])]
    for title, lines in pages:
        story.append(Paragraph(escape(title), styles["heading"]))
        story.extend(Paragraph(escape(line), styles["body"]) for line in lines)
    doc = SimpleDocTemplate(output, pagesize=A4, title=TITLE, author="TITAN",
                            leftMargin=62, rightMargin=62, topMargin=55, bottomMargin=55)
    doc.build(story)


def render(kind, rec, analysis, demo, *, session=()):
    if kind not in FORMATS:
        raise ValueError("ファイル形式を確認してください。")
    if kind == "csv":
        output = StringIO(newline="")
        csv.writer(output).writerows(rows(rec, analysis, demo))
        return output.getvalue().encode("utf-8-sig")
    output = BytesIO()
    if kind == "xlsx":
        spreadsheet(rows(rec, analysis, demo), output, session)
    elif kind == "docx":
        word(report_scenes(rec, analysis), output, demo, session)
    else:
        pdf(scenes(rec, analysis), output, demo)
    return output.getvalue()
