"""Импорт и экспорт вопросов и результатов в Excel."""
import io
import json
import re

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font, PatternFill

HEAD_FONT = Font(bold=True, color="FFFFFF")
HEAD_FILL = PatternFill("solid", fgColor="1F4E78")
TYPE_BY_NAME = {"тест с вариантами": "choice", "тест": "choice", "ситуационные задания": "situation",
                "ситуационный": "situation", "ситуация": "situation", "блиц": "blitz"}
DEFAULT_FIELDS = ["Выявленные нарушения", "Необходимые действия", "Безопасная организация работ"]


def _sheet(ws, header, rows, widths):
    ws.append(header)
    for c in ws[1]:
        c.font, c.fill = HEAD_FONT, HEAD_FILL
        c.alignment = Alignment(wrap_text=True, vertical="center")
    for r in rows:
        ws.append(r)
    for i, w in enumerate(widths):
        ws.column_dimensions[ws.cell(1, i + 1).column_letter].width = w
    for row in ws.iter_rows(min_row=2):
        for c in row:
            c.alignment = Alignment(wrap_text=True, vertical="top")
    ws.freeze_panes = "A2"


def _rows(ws):
    out = []
    for row in ws.iter_rows(min_row=2, values_only=True):
        if row and any(v not in (None, "") for v in row):
            out.append(["" if v is None else str(v).strip() for v in row])
    return out


def _num(v, default):
    try:
        return float(str(v).replace(",", "."))
    except (TypeError, ValueError):
        return default


def _image(v):
    v = (v or "").strip()
    if v and not v.startswith(("http", "/")):
        return "/static/img/" + v
    return v


def _letter_index(v):
    v = v.strip().upper().replace("А", "A").replace("В", "B").replace("С", "C")
    return "ABCDEF".index(v) if v in list("ABCDEF") else None


# ---------------------------------------------------------------- импорт
def import_workbook(path, new_id):
    wb = load_workbook(path, data_only=True)
    names = wb.sheetnames
    if "QUESTIONS_STAGE1" in names:
        return _import_pilot(wb, new_id)
    if "Этапы" in names:
        return _import_new(wb, new_id)
    raise ValueError("не найден лист «Этапы» (формат приложения) или листы QUESTIONS_STAGE1–3 (формат пилота)")


def _choice_items(rows, new_id, letters):
    items = []
    for r in rows:
        r += [""] * (7 - len(r))
        _, text, *opts = r[:6]
        right = _letter_index(r[6]) if letters else None
        if not text:
            continue
        opts = [o for o in opts if o]
        items.append({"id": new_id("q"), "text": text, "image": "", "options": opts, "multi": False,
                      "correct": [right] if right is not None and right < len(opts) else [],
                      "scoring": "all", "points": 1})
    return items


def _import_pilot(wb, new_id):
    stages = []
    if "QUESTIONS_STAGE1" in wb.sheetnames:
        stages.append({"id": new_id("st"), "type": "choice", "title": "Классический тест", "minutes": 20,
                       "items": _choice_items(_rows(wb["QUESTIONS_STAGE1"]), new_id, True)})
    if "QUESTIONS_STAGE2" in wb.sheetnames:
        items = []
        for r in _rows(wb["QUESTIONS_STAGE2"]):
            r += [""] * (3 - len(r))
            if r[2]:
                items.append({"id": new_id("q"), "text": r[2], "image": _image(r[1]), "max": 5})
        stages.append({"id": new_id("st"), "type": "situation", "title": "Ситуационный тест", "minutes": 15,
                       "fields": list(DEFAULT_FIELDS), "items": items})
    if "QUESTIONS_STAGE3" in wb.sheetnames:
        stages.append({"id": new_id("st"), "type": "blitz", "title": "Блиц", "seconds": 15,
                       "items": _choice_items(_rows(wb["QUESTIONS_STAGE3"]), new_id, True)})
    return {"reload_limit": 2, "stages": stages}


def _import_new(wb, new_id):
    stages = []
    for n, r in enumerate(_rows(wb["Этапы"]), start=1):
        r += [""] * (6 - len(r))
        _, title, fmt, minutes, seconds, fields = r[:6]
        t = TYPE_BY_NAME.get(fmt.lower().strip())
        if not t:
            raise ValueError(f"лист «Этапы», строка {n + 1}: формат должен быть «Тест с вариантами», "
                             f"«Ситуационные задания» или «Блиц»")
        sheet = f"Этап {n}"
        if sheet not in wb.sheetnames:
            raise ValueError(f"нет листа «{sheet}»")
        st = {"id": new_id("st"), "type": t, "title": title or fmt, "items": []}
        if t == "blitz":
            st["seconds"] = int(_num(seconds, 15))
        else:
            st["minutes"] = _num(minutes, 0)
        if t == "situation":
            st["fields"] = [x.strip() for x in fields.split(";") if x.strip()] or list(DEFAULT_FIELDS)
            for q in _rows(wb[sheet]):
                q += [""] * (3 - len(q))
                if q[0] or q[1]:
                    st["items"].append({"id": new_id("q"), "text": q[0], "image": _image(q[1]), "max": _num(q[2], 5)})
        else:
            for i, q in enumerate(_rows(wb[sheet]), start=2):
                q += [""] * (11 - len(q))
                text, img = q[0], q[1]
                opts = [o for o in q[2:8] if o]
                corr = [int(x) - 1 for x in re.findall(r"\d+", q[8]) if 0 < int(x) <= len(opts)]
                partial = "част" in q[10].lower()
                if text or img:
                    st["items"].append({"id": new_id("q"), "text": text, "image": _image(img), "options": opts,
                                        "correct": sorted(set(corr)), "multi": len(set(corr)) > 1 or partial,
                                        "scoring": "partial" if partial else "all", "points": _num(q[9], 1)})
        stages.append(st)
    return {"reload_limit": 2, "stages": stages}


# ---------------------------------------------------------------- экспорт вопросов
def export_workbook(cfg, types):
    wb = Workbook()
    ws = wb.active
    ws.title = "Этапы"
    rows = []
    for n, st in enumerate(cfg["stages"], start=1):
        rows.append([n, st["title"], types[st["type"]], st.get("minutes", "") if st["type"] != "blitz" else "",
                     st.get("seconds", "") if st["type"] == "blitz" else "",
                     "; ".join(st.get("fields", [])) if st["type"] == "situation" else ""])
    _sheet(ws, ["№", "Название этапа", "Формат (Тест с вариантами / Ситуационные задания / Блиц)",
                "Минут на этап (0 — без ограничения)", "Секунд на вопрос (для блица)",
                "Поля ответа (для ситуационных, через ;)"], rows, [5, 28, 30, 16, 16, 50])
    for n, st in enumerate(cfg["stages"], start=1):
        sh = wb.create_sheet(f"Этап {n}")
        if st["type"] == "situation":
            _sheet(sh, ["Задание", "Картинка (ссылка)", "Макс. балл"],
                   [[it["text"], it["image"], it["max"]] for it in st["items"]], [70, 45, 12])
        else:
            data = []
            for it in st["items"]:
                opts = (it["options"] + [""] * 6)[:6]
                data.append([it["text"], it["image"], *opts, ", ".join(str(c + 1) for c in it["correct"]),
                             it["points"], "частично" if it.get("scoring") == "partial" else "всё или ничего"])
            _sheet(sh, ["Вопрос", "Картинка (ссылка)", "Вариант 1", "Вариант 2", "Вариант 3", "Вариант 4",
                        "Вариант 5", "Вариант 6", "Правильные (номера через запятую)", "Баллы",
                        "Подсчёт (всё или ничего / частично)"], data, [50, 30, 22, 22, 22, 22, 22, 22, 16, 8, 18])
    bio = io.BytesIO()
    wb.save(bio)
    bio.seek(0)
    return bio


# ---------------------------------------------------------------- экспорт результатов
def _fmt(x):
    return int(x) if float(x).is_integer() else round(x, 2)


def export_results(rows, fmt_ts):
    wb = Workbook()
    max_stages = max([len(r["scores"]) for r in rows] or [0])
    res, ans_rows, ev_rows = [], [], []
    kinds = {"violation": "Нарушение (авто)", "manual": "Нарушение (проверяющий)", "reload": "Обновление страницы",
             "stage": "Ход теста", "info": "Информация"}
    for r in rows:
        line = [r["id"], r["test_name"], r["fio"], r["branch"], r["position"], fmt_ts(r["created_ts"]),
                r["status_text"]]
        for i in range(max_stages):
            if i < len(r["scores"]):
                sc = r["scores"][i]
                line.append(f"{_fmt(sc['score'])} из {_fmt(sc['max'])}" + ("" if sc["graded"] else " (не оценено)"))
            else:
                line.append("")
        line += [_fmt(r["total"]), _fmt(r["total_max"]), r["violations"], r["reload_count"], r["grade_comment"]]
        res.append(line)
        cfg = r["config"]
        for si, st in enumerate(cfg["stages"]):
            for qi, it in enumerate(st["items"], start=1):
                a = r["answers"].get((si, it["id"]))
                if st["type"] == "situation":
                    v = json.loads(a["answer"]) if a and a["answer"] else {}
                    txt = "\n".join(f"{k}: {v.get(k, '')}" for k in st.get("fields", []))
                    right = f"макс. {_fmt(it['max'])}"
                else:
                    chosen = json.loads(a["answer"]) if a and a["answer"] else []
                    txt = "; ".join(f"{c + 1}) {it['options'][c]}" for c in chosen if c < len(it["options"])) \
                        or "нет ответа"
                    right = "; ".join(f"{c + 1}) {it['options'][c]}" for c in it["correct"])
                score = "" if not a or a["score"] is None else _fmt(a["score"])
                ans_rows.append([r["id"], r["fio"], f"{si + 1}. {st['title']}", qi, it["text"], txt, right, score,
                                 fmt_ts(a["ts"]) if a else ""])
        for e in r["events"]:
            snap = "есть" if e["cam_file"] or e["screen_file"] else ("удалён" if e.get("snap_deleted") else "")
            ev_rows.append([r["id"], r["fio"], fmt_ts(e["ts"]), kinds.get(e["kind"], e["kind"]), e["text"],
                            e["comment"] or "", snap])
    ws = wb.active
    ws.title = "Результаты"
    _sheet(ws, ["№", "Тест", "ФИО", "Филиал", "Должность", "Дата", "Статус"]
           + [f"Этап {i + 1}" for i in range(max_stages)]
           + ["ИТОГО", "Макс.", "Нарушений", "Обновлений страницы", "Комментарий проверяющего"],
           res, [5, 26, 30, 18, 20, 18, 18] + [14] * max_stages + [9, 9, 11, 12, 40])
    ws.auto_filter.ref = ws.dimensions
    _sheet(wb.create_sheet("Ответы"), ["№", "ФИО", "Этап", "№ вопроса", "Вопрос", "Ответ", "Правильный ответ",
                                       "Балл", "Время"], ans_rows, [6, 28, 22, 9, 50, 45, 35, 8, 18])
    _sheet(wb.create_sheet("Журнал"), ["№", "ФИО", "Время", "Тип", "Событие", "Комментарий", "Снимок"],
           ev_rows, [6, 28, 18, 22, 55, 35, 8])
    bio = io.BytesIO()
    wb.save(bio)
    bio.seek(0)
    return bio
