"""Протокол тестирования в Word (.docx)."""
import io
from datetime import datetime

from docx import Document
from docx.enum.section import WD_ORIENT
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Pt, RGBColor

TYPE_NAMES = {"choice": "тест с вариантами ответа", "situation": "ситуационные задания", "blitz": "блиц"}
FONT = "Times New Roman"


def _fmt(x):
    return str(int(x)) if float(x).is_integer() else f"{x:.2f}".rstrip("0").rstrip(".").replace(".", ",")


def _para(doc, text="", bold=False, size=12, align=None, space_after=6, italic=False):
    p = doc.add_paragraph()
    if align is not None:
        p.alignment = align
    p.paragraph_format.space_after = Pt(space_after)
    p.paragraph_format.space_before = Pt(0)
    if text:
        r = p.add_run(text)
        r.bold, r.italic = bold, italic
        r.font.size = Pt(size)
    return p


def _cell(cell, text, bold=False, size=10, align=WD_ALIGN_PARAGRAPH.LEFT, shade=None):
    cell.text = ""
    p = cell.paragraphs[0]
    p.alignment = align
    p.paragraph_format.space_after = Pt(0)
    r = p.add_run(text)
    r.bold = bold
    r.font.size = Pt(size)
    if shade:
        tcpr = cell._tc.get_or_add_tcPr()
        shd = OxmlElement("w:shd")
        shd.set(qn("w:val"), "clear")
        shd.set(qn("w:color"), "auto")
        shd.set(qn("w:fill"), shade)
        tcpr.append(shd)


def _repeat_header(row):
    trpr = row._tr.get_or_add_trPr()
    h = OxmlElement("w:tblHeader")
    h.set(qn("w:val"), "true")
    trpr.append(h)


def _fixed_widths(tbl, widths_cm):
    """Фиксированная ширина колонок (иначе Word/LibreOffice делят ширину поровну)."""
    tblpr = tbl._tbl.tblPr
    lay = OxmlElement("w:tblLayout")
    lay.set(qn("w:type"), "fixed")
    tblpr.append(lay)
    grid = tbl._tbl.tblGrid
    for j, gc in enumerate(grid.findall(qn("w:gridCol"))):
        gc.set(qn("w:w"), str(int(Cm(widths_cm[j]).twips)))
    for j, col in enumerate(tbl.columns):
        col.width = Cm(widths_cm[j])


def _dates(rows):
    ds = sorted({datetime.fromtimestamp(r["created_ts"]).date() for r in rows})
    if not ds:
        return "—"
    if len(ds) == 1 or ds[0] == ds[-1]:
        return ds[0].strftime("%d.%m.%Y")
    return f"{ds[0]:%d.%m.%Y} — {ds[-1]:%d.%m.%Y}"


def build(company, test_name, cfg, rows):
    doc = Document()
    st = doc.styles["Normal"]
    st.font.name = FONT
    st.font.size = Pt(12)
    st.element.rPr.rFonts.set(qn("w:eastAsia"), FONT)

    sec = doc.sections[0]
    sec.orientation = WD_ORIENT.LANDSCAPE
    sec.page_width, sec.page_height = Cm(29.7), Cm(21.0)
    for side in ("left_margin", "right_margin"):
        setattr(sec, side, Cm(2))
    sec.top_margin, sec.bottom_margin = Cm(1.5), Cm(1.5)

    stages = cfg["stages"]
    done = [r for r in rows if r["status"] == "done"]
    not_done = [r for r in rows if r["status"] != "done"]
    ungraded = [r for r in done if any(not s["graded"] for s in r["scores"])]
    total_max = sum((s["max"] for s in rows[0]["scores"]), 0) if rows else 0

    _para(doc, company, bold=True, size=12, align=WD_ALIGN_PARAGRAPH.CENTER, space_after=12)
    _para(doc, "ПРОТОКОЛ", bold=True, size=14, align=WD_ALIGN_PARAGRAPH.CENTER, space_after=2)
    _para(doc, "тестирования работников", size=12, align=WD_ALIGN_PARAGRAPH.CENTER, space_after=12)

    p = _para(doc, space_after=2)
    p.add_run("Тест: ").bold = True
    p.add_run(f"«{test_name}»")
    p = _para(doc, space_after=2)
    p.add_run("Дата проведения: ").bold = True
    p.add_run(_dates(rows))
    p = _para(doc, space_after=2)
    p.add_run("Этапы теста: ").bold = True
    p.add_run("; ".join(f"{i + 1}) {s['title']} — {TYPE_NAMES[s['type']]}" for i, s in enumerate(stages)) + ".")
    p = _para(doc, space_after=10)
    p.add_run("Итоги: ").bold = True
    avg = (sum(r["total"] for r in done) / len(done)) if done else 0
    txt = f"зарегистрировалось {len(rows)} чел., завершили тест {len(done)} чел."
    if not_done:
        txt += f", не завершили {len(not_done)} чел."
    if done:
        txt += f" Средний итоговый балл завершивших — {_fmt(round(avg, 2))} из {_fmt(total_max)}."
    if ungraded:
        txt += f" Не выставлена оценка за ситуационные задания: {len(ungraded)} чел."
    p.add_run(txt)

    # таблица результатов
    head = ["№", "ФИО", "Филиал", "Должность"]
    for i, s in enumerate(stages):
        mx = rows[0]["scores"][i]["max"] if rows else 0
        head.append(f"Этап {i + 1}\n{s['title']}\n(макс. {_fmt(mx)})")
    head += [f"Итого\n(макс. {_fmt(total_max)})", "Нару-\nшений", "Примечание"]
    widths = [0.9, 4.8, 3.2, 3.4] + [3.1] * len(stages) + [2.0, 1.5, 3.2]
    avail = 29.7 - 4.0
    k = avail / sum(widths)
    widths = [w * k for w in widths]

    tbl = doc.add_table(rows=1, cols=len(head))
    tbl.style = "Table Grid"
    tbl.alignment = WD_TABLE_ALIGNMENT.CENTER
    tbl.autofit = False
    _fixed_widths(tbl, widths)
    for j, h in enumerate(head):
        c = tbl.rows[0].cells[j]
        c.width = Cm(widths[j])
        _cell(c, h, bold=True, size=9, align=WD_ALIGN_PARAGRAPH.CENTER, shade="D9E2F3")
    _repeat_header(tbl.rows[0])

    for n, r in enumerate(sorted(rows, key=lambda x: x["fio"].lower()), start=1):
        cells = tbl.add_row().cells
        vals = [str(n), r["fio"], r["branch"], r["position"]]
        notes = []
        for s in r["scores"]:
            if s["type"] == "situation" and not s["graded"] and r["status"] == "done":
                vals.append("не оценено")
            else:
                vals.append(_fmt(s["score"]))
        if r["status"] != "done":
            notes.append(f"не завершил(а), остановка: {r['status_text'].lower()}")
        if r["status"] == "done" and any(not s["graded"] for s in r["scores"]):
            notes.append("оценка ситуационных заданий не выставлена")
        vals += [_fmt(r["total"]), str(r["violations"]), "; ".join(notes)]
        for j, v in enumerate(vals):
            cells[j].width = Cm(widths[j])
            al = WD_ALIGN_PARAGRAPH.LEFT if j in (1, 2, 3, len(vals) - 1) else WD_ALIGN_PARAGRAPH.CENTER
            _cell(cells[j], v, size=10, align=al, bold=(j == len(vals) - 3))

    if not rows:
        _para(doc, "Участников нет.", italic=True)

    # подписи — таблица без рамок: должность | подпись | ФИО
    _para(doc, space_after=14)
    sig = doc.add_table(rows=0, cols=3)
    sig.autofit = False
    sw = [6.5, 5.5, 8.0]
    _fixed_widths(sig, sw)
    for role in ("Председатель комиссии", "Член комиссии", "Член комиссии"):
        cells = sig.add_row().cells
        for j, (txt, cap) in enumerate(((role + ":", ""), ("_" * 22, "(подпись)"), ("_" * 34, "(ФИО)"))):
            cells[j].width = Cm(sw[j])
            cp = cells[j].paragraphs[0]
            cp.paragraph_format.space_after = Pt(0)
            cp.paragraph_format.space_before = Pt(10)
            cp.alignment = WD_ALIGN_PARAGRAPH.LEFT if j == 0 else WD_ALIGN_PARAGRAPH.CENTER
            cp.add_run(txt).font.size = Pt(12)
            if cap:
                c2 = cells[j].add_paragraph()
                c2.alignment = WD_ALIGN_PARAGRAPH.CENTER
                c2.paragraph_format.space_after = Pt(0)
                rr = c2.add_run(cap)
                rr.font.size = Pt(8)
                rr.font.color.rgb = RGBColor(0x59, 0x59, 0x59)
    _para(doc, space_after=10)
    _para(doc, f"Протокол сформирован: {datetime.now():%d.%m.%Y %H:%M}", size=9, space_after=0, italic=True)

    bio = io.BytesIO()
    doc.save(bio)
    bio.seek(0)
    return bio
