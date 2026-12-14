"""Тестирование с наблюдением (камера + экран) — АО «Интергаз Центральная Азия».

Запуск:  python app.py      (порт 5000, пароль проверяющего — переменная ADMIN_PASSWORD, по умолчанию admin)
"""
import base64
import copy
import random
import json
import os
import re
import secrets
import shutil
import sqlite3
import threading
import time
import uuid
from datetime import datetime
from functools import wraps

from flask import (Flask, abort, jsonify, redirect, render_template, request,
                   send_file, send_from_directory, session, url_for)
from flask_sock import Sock

import excel_io
import rating

BASE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(BASE, "data")
SNAPS = os.path.join(DATA, "snaps")
IMAGES = os.path.join(DATA, "images")
DB_PATH = os.path.join(DATA, "proctor2.db")
DEMO_QUESTIONS = os.path.join(BASE, "questions.xlsx")
for d in (SNAPS, IMAGES):
    os.makedirs(d, exist_ok=True)

COMPANY = "АО «Интергаз Центральная Азия»"
BRANCHES = ["Центральный аппарат", "УМГ «Уральск»", "УМГ «Актобе»", "УМГ «Алматы»", "УМГ «Актау»",
            "УМГ «Атырау»", "УМГ «Тараз»", "УМГ «Шымкент»", "УМГ «Кызылорда»", "УМГ «Караганда»",
            "УМГ «Костанай»", "ИТЦ", "Другое"]
ADMIN_PASSWORD = os.environ.get("ADMIN_PASSWORD", "admin")
# Список STUN/TURN-серверов для видео. Для внутренней сети ДИТиС может указать свой TURN.
ICE_SERVERS = json.loads(os.environ.get("ICE_SERVERS", '[{"urls": "stun:stun.l.google.com:19302"}]'))
STAGE_TYPES = {"choice": "Тест с вариантами", "situation": "Ситуационные задания", "blitz": "Блиц"}
PAUSE_NAMES = {
    "hidden": "ушёл с вкладки теста", "blur": "переключился на другое окно",
    "fullscreen": "вышел из полноэкранного режима", "screen": "остановлен показ экрана",
    "camera": "отключена камера", "reload": "страница обновлена, ждём камеру и экран",
    "disconnect": "потеряна связь со страницей работника",
}

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 30 * 1024 * 1024
secret_file = os.path.join(DATA, "secret.key")
if not os.path.exists(secret_file):
    with open(secret_file, "w") as f:
        f.write(secrets.token_hex(32))
app.secret_key = open(secret_file).read().strip()
sock = Sock(app)


@app.context_processor
def inject_company():
    return {"COMPANY": COMPANY}


LOCK = threading.RLock()

# ---------------------------------------------------------------- база данных
CON = sqlite3.connect(DB_PATH, check_same_thread=False)
CON.row_factory = sqlite3.Row


def init_db():
    with LOCK:
        CON.executescript("""
        CREATE TABLE IF NOT EXISTS tests(
            id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT, token TEXT UNIQUE, created_at REAL, updated_at REAL,
            config_json TEXT, is_open INTEGER DEFAULT 1, status TEXT DEFAULT 'draft');
        CREATE TABLE IF NOT EXISTS sessions(
            id INTEGER PRIMARY KEY AUTOINCREMENT, token TEXT UNIQUE, test_id INTEGER, preview INTEGER DEFAULT 0,
            fio TEXT, branch TEXT, position TEXT, created_at REAL, config_json TEXT,
            status TEXT DEFAULT 'setup', stage_index INTEGER DEFAULT 0, item_index INTEGER DEFAULT 0,
            deadline REAL, remaining REAL, paused INTEGER DEFAULT 0, pause_reason TEXT, blocked INTEGER DEFAULT 0,
            reload_count INTEGER DEFAULT 0, joined INTEGER DEFAULT 0, consent_at REAL,
            grade_comment TEXT, finished_at REAL);
        CREATE TABLE IF NOT EXISTS answers(
            session_id INTEGER, stage INTEGER, qid TEXT, answer TEXT, score REAL, ts REAL,
            PRIMARY KEY(session_id, stage, qid));
        CREATE TABLE IF NOT EXISTS events(
            id INTEGER PRIMARY KEY AUTOINCREMENT, session_id INTEGER, ts REAL, kind TEXT, text TEXT,
            source TEXT, comment TEXT, cam_file TEXT, screen_file TEXT, snap_deleted INTEGER DEFAULT 0);
        CREATE TABLE IF NOT EXISTS branch_staff(year INTEGER, branch TEXT, staff INTEGER, PRIMARY KEY(year, branch));
        """)
        cols = [r["name"] for r in CON.execute("PRAGMA table_info(sessions)")]
        if "annulled" not in cols:
            CON.execute("ALTER TABLE sessions ADD COLUMN annulled INTEGER DEFAULT 0")
        CON.commit()


def q1(sql, args=()):
    with LOCK:
        return CON.execute(sql, args).fetchone()


def qa(sql, args=()):
    with LOCK:
        return CON.execute(sql, args).fetchall()


def exe(sql, args=()):
    with LOCK:
        cur = CON.execute(sql, args)
        CON.commit()
        return cur.lastrowid


def now():
    return time.time()


# ---------------------------------------------------------------- конфигурация теста
def new_id(prefix):
    return prefix + uuid.uuid4().hex[:8]


def _num(v, default, lo, hi):
    try:
        return max(lo, min(hi, float(str(v).replace(",", "."))))
    except (TypeError, ValueError):
        return default


def normalize_config(cfg):
    """Привести конфигурацию из редактора к единому виду (без проверки полноты)."""
    out = {"reload_limit": int(_num(cfg.get("reload_limit", 2), 2, 0, 50)),
           "rating_coef": round(_num(cfg.get("rating_coef", 1), 1.0, 0.0, 10.0), 2),
           "shuffle": bool(cfg.get("shuffle", True)), "stages": []}
    for st in (cfg.get("stages") or [])[:20]:
        t = st.get("type") if st.get("type") in STAGE_TYPES else "choice"
        stage = {"id": str(st.get("id") or new_id("st")), "type": t,
                 "title": " ".join(str(st.get("title") or "").split())[:120] or STAGE_TYPES[t], "items": []}
        if t in ("choice", "situation"):
            stage["minutes"] = _num(st.get("minutes", 0), 0.0, 0.0, 600.0)
        if t == "blitz":
            stage["seconds"] = int(_num(st.get("seconds", 15), 15, 3, 600))
        if t == "situation":
            fields = [" ".join(str(x).split())[:80] for x in (st.get("fields") or []) if str(x).strip()]
            stage["fields"] = fields[:6] or ["Ответ"]
        for it in (st.get("items") or [])[:300]:
            item = {"id": str(it.get("id") or new_id("q")), "text": str(it.get("text") or "").strip()[:3000],
                    "image": str(it.get("image") or "").strip()[:500]}
            if t == "situation":
                item["max"] = _num(it.get("max", 5), 5.0, 0.0, 1000.0)
            else:
                opts = [str(o).strip()[:500] for o in (it.get("options") or [])][:6]
                item["options"] = opts
                item["multi"] = bool(it.get("multi"))
                item["correct"] = sorted({int(c) for c in (it.get("correct") or [])
                                          if str(c).isdigit() and int(c) < len(opts)})
                item["scoring"] = "partial" if it.get("scoring") == "partial" else "all"
                item["points"] = _num(it.get("points", 1), 1.0, 0.0, 100.0)
            stage["items"].append(item)
        out["stages"].append(stage)
    return out


def validate_config(cfg):
    """Список ошибок: (этап, вопрос, текст). Пустой список — тест готов к созданию."""
    errs = []
    if not cfg["stages"]:
        errs.append((None, None, "Добавьте хотя бы один этап"))
    for si, st in enumerate(cfg["stages"]):
        if not st["items"]:
            errs.append((si, None, "В этапе нет ни одного вопроса или задания"))
        for qi, it in enumerate(st["items"]):
            if not it["text"] and not it["image"]:
                errs.append((si, qi, "Нет текста вопроса"))
            if st["type"] == "situation":
                if it["max"] <= 0:
                    errs.append((si, qi, "Максимальный балл должен быть больше нуля"))
                continue
            filled = [o for o in it["options"] if o]
            if len(filled) < 2 or len(filled) != len(it["options"]):
                errs.append((si, qi, "Нужно минимум 2 варианта ответа, пустых вариантов быть не должно"))
            if not it["correct"]:
                errs.append((si, qi, "Отметьте правильный ответ"))
            elif not it["multi"] and len(it["correct"]) != 1:
                errs.append((si, qi, "Отмечено несколько правильных — включите «Несколько правильных ответов»"))
            if it["points"] <= 0:
                errs.append((si, qi, "Балл за вопрос должен быть больше нуля"))
    return errs


def shuffle_config(cfg):
    """Перемешать порядок вопросов и вариантов ответа (для каждого работника свой порядок)."""
    cfg = copy.deepcopy(cfg)
    for st in cfg["stages"]:
        if st["type"] == "situation":
            continue
        random.shuffle(st["items"])
        for it in st["items"]:
            perm = list(range(len(it["options"])))
            random.shuffle(perm)
            it["options"] = [it["options"][p] for p in perm]
            it["correct"] = sorted(perm.index(c) for c in it["correct"])
    return cfg


def demo_config():
    return normalize_config(excel_io.import_workbook(DEMO_QUESTIONS, new_id))


# ---------------------------------------------------------------- подсчёт баллов
def item_score(item, answer):
    """Балл за вопрос с вариантами. answer — список номеров выбранных вариантов."""
    chosen = set(answer or [])
    corr = set(item["correct"])
    if not chosen:
        return 0.0
    if not item.get("multi") or item.get("scoring") != "partial":
        return float(item["points"]) if chosen == corr else 0.0
    hits = len(chosen & corr)
    wrong = len(chosen - corr)
    return round(float(item["points"]) * max(0.0, (hits - wrong) / len(corr)), 2)


def stage_max(st):
    return sum(it["max"] if st["type"] == "situation" else it["points"] for it in st["items"])


def session_scores(s):
    """[{score, max, graded}] по этапам + итог."""
    cfg = json.loads(s["config_json"])
    rows = qa("SELECT stage, qid, score FROM answers WHERE session_id=?", (s["id"],))
    sc = {(r["stage"], r["qid"]): r["score"] for r in rows}
    out = []
    for i, st in enumerate(cfg["stages"]):
        vals = [sc.get((i, it["id"])) for it in st["items"]]
        graded = all(v is not None for v in vals) if st["type"] == "situation" else True
        out.append({"title": st["title"], "type": st["type"], "score": round(sum(v or 0 for v in vals), 2),
                    "max": round(stage_max(st), 2), "graded": graded})
    total = round(sum(x["score"] for x in out), 2)
    total_max = round(sum(x["max"] for x in out), 2)
    return out, total, total_max


# ---------------------------------------------------------------- картинки
IMG_MAGIC = {b"\xff\xd8\xff": "jpg", b"\x89PNG": "png", b"GIF8": "gif", b"RIFF": "webp"}


def save_image(fileobj):
    """Сохранить картинку вопроса. С библиотекой Pillow — уменьшить до 1600 px и сжать в JPG,
    без неё — сохранить как есть (лишь бы это была картинка)."""
    try:
        from PIL import Image, ImageOps
    except ImportError:
        raw = fileobj.read()
        ext = next((e for m, e in IMG_MAGIC.items() if raw.startswith(m)), None)
        if not ext:
            raise ValueError("Это не картинка. Подойдут JPG и PNG.")
        if len(raw) > 8 * 1024 * 1024:
            raise ValueError("Картинка больше 8 МБ — уменьшите её перед загрузкой.")
        name = f"{uuid.uuid4().hex}.{ext}"
        with open(os.path.join(IMAGES, name), "wb") as f:
            f.write(raw)
        return "/media/" + name
    try:
        im = Image.open(fileobj)
        im = ImageOps.exif_transpose(im)
        im.load()
    except Exception:
        raise ValueError("Это не картинка или файл повреждён. Подойдут JPG и PNG.")
    if im.mode in ("RGBA", "LA", "P"):
        im = im.convert("RGBA")
        bg = Image.new("RGB", im.size, "white")
        bg.paste(im, mask=im.split()[-1])
        im = bg
    else:
        im = im.convert("RGB")
    im.thumbnail((1600, 1600))
    name = uuid.uuid4().hex + ".jpg"
    im.save(os.path.join(IMAGES, name), "JPEG", quality=85)
    return "/media/" + name


MEDIA_RE = re.compile(r"/media/([0-9a-f]{32}\.(?:jpg|png|gif|webp))")


def gc_images(min_age=7200):
    """Удалить загруженные картинки, на которые не ссылается ни один тест и ни один участник.
    Свежие (моложе min_age) не трогаем: их могли только что загрузить в ещё не сохранённый тест."""
    used = set()
    for r in qa("SELECT config_json FROM tests"):
        used.update(MEDIA_RE.findall(r["config_json"] or ""))
    for r in qa("SELECT config_json FROM sessions"):
        used.update(MEDIA_RE.findall(r["config_json"] or ""))
    for name in os.listdir(IMAGES):
        p = os.path.join(IMAGES, name)
        if name not in used and now() - os.path.getmtime(p) > min_age:
            try:
                os.remove(p)
            except OSError:
                pass


@app.route("/media/<name>")
def media(name):
    if not re.fullmatch(r"[0-9a-f]{32}\.(?:jpg|png|gif|webp)", name):
        abort(404)
    return send_from_directory(IMAGES, name, max_age=86400)


# ---------------------------------------------------------------- WebSocket-комнаты
ROOMS = {}     # session_id -> {"examinee": set(ws), "examiner": {ws: pid}}
WS_LOCKS = {}


def ws_send(ws, msg):
    lk = WS_LOCKS.setdefault(id(ws), threading.Lock())
    try:
        with lk:
            ws.send(json.dumps(msg))
    except Exception:
        pass


def room(sid):
    with LOCK:
        return ROOMS.setdefault(sid, {"examinee": set(), "examiner": {}})


def broadcast(sid, role, msg):
    for w in list(room(sid)[role]):
        ws_send(w, msg)


def notify(sid):
    broadcast(sid, "examinee", {"type": "state"})
    broadcast(sid, "examiner", {"type": "update", "sid": sid})


def presence(sid):
    r = room(sid)
    msg = {"type": "presence", "examinee": bool(r["examinee"]), "examiner": bool(r["examiner"])}
    broadcast(sid, "examinee", msg)
    broadcast(sid, "examiner", msg)


def online(sid):
    return bool(room(sid)["examinee"])


def public_base():
    """Публичный адрес туннеля (если запущен через start.sh), иначе пусто."""
    try:
        with open(os.path.join(DATA, "public_url.txt")) as f:
            return f.read().strip()
    except OSError:
        return ""


# ---------------------------------------------------------------- ход теста
def sess_by_token(token):
    s = q1("SELECT * FROM sessions WHERE token=?", (token,))
    if not s:
        abort(404)
    return s


def sess_by_id(sid):
    s = q1("SELECT * FROM sessions WHERE id=?", (sid,))
    if not s:
        abort(404)
    return s


def test_by_id(tid):
    t = q1("SELECT * FROM tests WHERE id=?", (tid,))
    if not t:
        abort(404)
    return t


def cfg_of(s):
    return json.loads(s["config_json"])


def running(s):
    return s["status"] in ("wait", "run")


def add_event(sid, kind, text, source="auto", comment=None, cam=None, screen=None):
    eid = exe("INSERT INTO events(session_id, ts, kind, text, source, comment) VALUES(?,?,?,?,?,?)",
              (sid, now(), kind, text, source, comment))
    for key, data in (("cam_file", cam), ("screen_file", screen)):
        if data and data.startswith("data:image"):
            raw = base64.b64decode(data.split(",", 1)[1])
            d = os.path.join(SNAPS, str(sid))
            os.makedirs(d, exist_ok=True)
            name = f"{eid}_{key[:-5]}.jpg"
            with open(os.path.join(d, name), "wb") as f:
                f.write(raw)
            exe(f"UPDATE events SET {key}=? WHERE id=?", (name, eid))
    return eid


def stage_title(s, i):
    st = cfg_of(s)["stages"]
    return f"этап {i + 1} «{st[i]['title']}»" if i < len(st) else f"этап {i + 1}"


def finish_stage(s, timeout=False, by="работником"):
    cfg = cfg_of(s)
    i = s["stage_index"]
    add_event(s["id"], "stage", f"Завершён {stage_title(s, i)}" + (" по истечении времени" if timeout else f" {by}"),
              source="system")
    if i + 1 < len(cfg["stages"]):
        exe("UPDATE sessions SET status='wait', stage_index=?, item_index=0, deadline=NULL, remaining=NULL "
            "WHERE id=?", (i + 1, s["id"]))
    else:
        exe("UPDATE sessions SET status='done', deadline=NULL, remaining=NULL, paused=0, finished_at=? WHERE id=?",
            (now(), s["id"]))
        add_event(s["id"], "stage", "Тест завершён", source="system")


def blitz_advance(s):
    st = cfg_of(s)["stages"][s["stage_index"]]
    nxt = s["item_index"] + 1
    if nxt >= len(st["items"]):
        finish_stage(s, by="— пройдены все вопросы")
    else:
        exe("UPDATE sessions SET item_index=?, deadline=? WHERE id=?", (nxt, now() + st["seconds"], s["id"]))


def tick(sid):
    """Проверить таймеры на сервере. Возвращает свежую запись сессии."""
    changed = False
    with LOCK:
        for _ in range(2000):
            s = sess_by_id(sid)
            if s["status"] != "run" or s["paused"] or s["blocked"] or not s["deadline"] or now() < s["deadline"]:
                break
            st = cfg_of(s)["stages"][s["stage_index"]]
            if st["type"] == "blitz":
                q = st["items"][s["item_index"]]
                exe("INSERT OR IGNORE INTO answers VALUES(?,?,?,?,?,?)",
                    (sid, s["stage_index"], q["id"], "[]", 0.0, now()))
                blitz_advance(s)
            else:
                finish_stage(s, timeout=True)
            changed = True
        s = sess_by_id(sid)
    if changed:
        notify(sid)
    return s


def do_pause(sid, reason):
    with LOCK:
        s = sess_by_id(sid)
        if s["paused"]:
            if reason in ("screen", "camera", "reload") and s["pause_reason"] != reason:
                exe("UPDATE sessions SET pause_reason=? WHERE id=?", (reason, sid))
            return False
        rem = max(0.0, s["deadline"] - now()) if s["deadline"] else None
        exe("UPDATE sessions SET paused=1, pause_reason=?, remaining=?, deadline=NULL WHERE id=?",
            (reason, rem, sid))
    notify(sid)
    return True


def do_resume(sid):
    with LOCK:
        s = sess_by_id(sid)
        if not s["paused"] or s["blocked"]:
            return False
        dl = now() + s["remaining"] if s["remaining"] is not None else None
        exe("UPDATE sessions SET paused=0, pause_reason=NULL, remaining=NULL, deadline=? WHERE id=?", (dl, sid))
    notify(sid)
    return True


def start_stage(s, i, by="Проверяющий начал"):
    if s["status"] != "wait" or s["stage_index"] != i:
        return False
    st = cfg_of(s)["stages"][i]
    if st["type"] == "blitz":
        dl = now() + st["seconds"]
    else:
        dl = now() + st["minutes"] * 60 if st.get("minutes") else None
    with LOCK:
        exe("UPDATE sessions SET status='run', item_index=0, deadline=? WHERE id=?", (dl, s["id"]))
        if s["paused"] and dl:  # время на паузе не идёт
            exe("UPDATE sessions SET remaining=?, deadline=NULL WHERE id=?", (dl - now(), s["id"]))
    add_event(s["id"], "stage", f"{by} {stage_title(s, i)}", source="system")
    notify(s["id"])
    return True


def remaining_of(s):
    if s["deadline"]:
        return max(0, s["deadline"] - now())
    return s["remaining"]


def public_item(it, stype):
    d = {"id": it["id"], "text": it["text"], "image": it["image"]}
    if stype != "situation":
        d["options"] = it["options"]
        d["multi"] = it.get("multi", False)
    return d


def public_state(s):
    """Состояние для страницы работника (без правильных ответов)."""
    cfg = cfg_of(s)
    t = q1("SELECT name FROM tests WHERE id=?", (s["test_id"],))
    i = s["stage_index"]
    stages = [{"title": st["title"], "type": st["type"], "count": len(st["items"]), "minutes": st.get("minutes", 0),
               "seconds": st.get("seconds", 0), "fields": st.get("fields", [])} for st in cfg["stages"]]
    out = {"status": s["status"], "stage_index": i, "stages": stages, "fio": s["fio"],
           "test_name": t["name"] if t else "", "preview": bool(s["preview"]), "paused": bool(s["paused"]),
           "pause_reason": s["pause_reason"], "blocked": bool(s["blocked"]), "reload_count": s["reload_count"],
           "reload_limit": cfg["reload_limit"], "ice": ICE_SERVERS, "remaining": remaining_of(s)}
    if s["status"] == "run":
        st = cfg["stages"][i]
        ans = {r["qid"]: json.loads(r["answer"]) for r in
               qa("SELECT qid, answer FROM answers WHERE session_id=? AND stage=?", (s["id"], i)) if r["answer"]}
        if st["type"] == "blitz":
            q = st["items"][s["item_index"]]
            out["blitz"] = {"index": s["item_index"], "total": len(st["items"]), "item": public_item(q, "blitz")}
        else:
            out["items"] = [public_item(it, st["type"]) for it in st["items"]]
            out["answers"] = ans
    elif s["status"] == "done":
        out["result"] = session_scores(s)
        try:
            out["rating"] = my_rating(s)
        except Exception:  # рейтинг — дополнительная информация, тест от него не зависит
            out["rating"] = None
    return out


def session_brief(s):
    scores, total, total_max = session_scores(s)
    ev = qa("SELECT ts FROM events WHERE session_id=? AND kind IN ('violation','manual','reload') ORDER BY id DESC",
            (s["id"],))
    cfg = cfg_of(s)
    i = s["stage_index"]
    cur = cfg["stages"][i] if i < len(cfg["stages"]) else None
    answered = q1("SELECT COUNT(*) n FROM answers WHERE session_id=? AND stage=? AND answer NOT IN ('', '[]', '{}')",
                  (s["id"], i))["n"]
    return {"id": s["id"], "fio": s["fio"], "branch": s["branch"], "position": s["position"],
            "created": datetime.fromtimestamp(s["created_at"]).strftime("%d.%m.%Y %H:%M"),
            "status": s["status"], "stage_index": i, "stage_title": cur["title"] if cur else "",
            "stage_type": cur["type"] if cur else "", "stage_count": len(cfg["stages"]),
            "items_in_stage": len(cur["items"]) if cur else 0, "item_index": s["item_index"], "answered": answered,
            "online": online(s["id"]), "paused": bool(s["paused"]),
            "pause_name": PAUSE_NAMES.get(s["pause_reason"], s["pause_reason"]), "blocked": bool(s["blocked"]),
            "scores": scores, "total": total, "total_max": total_max,
            "ungraded": s["status"] == "done" and any(not x["graded"] for x in scores),
            "violations": len(ev), "last_violation": ev[0]["ts"] if ev else None, "remaining": remaining_of(s),
            "reload_count": s["reload_count"], "reload_limit": cfg["reload_limit"],
            "annulled": bool(s["annulled"])}


def status_text(b):
    if b.get("annulled"):
        return "Результат аннулирован"
    if b["status"] == "setup":
        return "Включает камеру и экран"
    if b["status"] == "done":
        return "Завершён"
    n = b["stage_index"] + 1
    return f"Готов к этапу {n}" if b["status"] == "wait" else f"Этап {n} идёт"


# ---------------------------------------------------------------- страницы работника
@app.route("/")
def index():
    return redirect(url_for("admin_home"))


@app.route("/favicon.ico")
def favicon():
    return ("", 204)


@app.route("/test/<ttoken>")
def register_page(ttoken):
    t = q1("SELECT * FROM tests WHERE token=?", (ttoken,))
    if not t or t["status"] != "published":
        abort(404)
    return render_template("register.html", test=t, branches=BRANCHES)


@app.post("/api/test/<ttoken>/register")
def api_register(ttoken):
    t = q1("SELECT * FROM tests WHERE token=?", (ttoken,))
    if not t or t["status"] != "published":
        abort(404)
    if not t["is_open"]:
        return jsonify(error="Регистрация на этот тест закрыта. Обратитесь к проверяющему."), 403
    data = request.get_json(force=True)
    fio = " ".join((data.get("fio") or "").split())
    branch = (data.get("branch") or "").strip()
    position = " ".join((data.get("position") or "").split())
    if len(fio) < 5 or not branch or not position:
        return jsonify(error="Заполните ФИО полностью, филиал и должность"), 400
    if not data.get("consent"):
        return jsonify(error="Нужно согласие на обработку персональных данных"), 400
    token = secrets.token_urlsafe(9)
    cfg = json.loads(t["config_json"])
    if cfg.get("shuffle", True):
        cfg = shuffle_config(cfg)
    sid = exe("INSERT INTO sessions(token, test_id, fio, branch, position, created_at, config_json, consent_at) "
              "VALUES(?,?,?,?,?,?,?,?)", (token, t["id"], fio[:150], branch[:100], position[:150], now(),
                                          json.dumps(cfg, ensure_ascii=False), now()))
    add_event(sid, "stage", "Работник зарегистрировался и дал согласие на обработку персональных данных",
              source="system")
    return jsonify(token=token)


@app.route("/t/<token>")
def examinee_page(token):
    s = sess_by_token(token)
    t = q1("SELECT token FROM tests WHERE id=?", (s["test_id"],))
    return render_template("examinee.html", token=token, test_token=t["token"] if t else "")


def token_api(f):
    @wraps(f)
    def w(token, *a, **kw):
        s = sess_by_token(token)
        return f(tick(s["id"]), *a, **kw)
    return w


@app.post("/api/t/<token>/join")
@token_api
def api_join(s):
    sid = s["id"]
    if running(s) and not s["preview"]:
        if s["joined"]:
            exe("UPDATE sessions SET reload_count=reload_count+1 WHERE id=?", (sid,))
            s = sess_by_id(sid)
            lim = cfg_of(s)["reload_limit"]
            txt = f"Страница обновлена или открыта заново ({s['reload_count']}-й раз"
            txt += f", лимит {lim})" if lim else ", без лимита)"
            add_event(sid, "reload", txt)
            if lim and s["reload_count"] > lim:
                exe("UPDATE sessions SET blocked=1 WHERE id=?", (sid,))
                add_event(sid, "violation", "Превышен лимит обновлений страницы — тест заблокирован до решения "
                                            "проверяющего")
        do_pause(sid, "reload")
    exe("UPDATE sessions SET joined=1 WHERE id=?", (sid,))
    notify(sid)
    return jsonify(public_state(tick(sid)))


@app.get("/api/t/<token>/state")
@token_api
def api_state(s):
    return jsonify(public_state(s))


@app.post("/api/t/<token>/ready")
@token_api
def api_ready(s):
    """Камера, экран и полноэкранный режим включены."""
    if s["status"] == "setup":
        exe("UPDATE sessions SET status='wait', stage_index=0 WHERE id=?", (s["id"],))
        add_event(s["id"], "stage", "Камера и показ экрана включены, работник готов к этапу 1", source="system")
    elif s["paused"]:
        if do_resume(s["id"]):
            add_event(s["id"], "info", "Камера, экран и полноэкранный режим снова включены, тест продолжен",
                      source="system")
    notify(s["id"])
    return jsonify(public_state(sess_by_id(s["id"])))


@app.post("/api/t/<token>/self_start")
@token_api
def api_self_start(s):
    """Только для просмотра «глазами работника»: этап запускается без проверяющего."""
    if not s["preview"]:
        abort(403)
    start_stage(s, s["stage_index"], by="Просмотр: начат")
    return jsonify(public_state(tick(s["id"])))


@app.post("/api/t/<token>/pause")
@token_api
def api_pause(s):
    data = request.get_json(force=True)
    reason = data.get("reason", "blur")
    if running(s) and not s["preview"]:
        if do_pause(s["id"], reason):
            add_event(s["id"], "violation", "Пауза: " + PAUSE_NAMES.get(reason, reason),
                      cam=data.get("cam"), screen=data.get("screen"))
            notify(s["id"])
    return jsonify(public_state(sess_by_id(s["id"])))


@app.post("/api/t/<token>/event")
@token_api
def api_event(s):
    data = request.get_json(force=True)
    if not s["preview"]:
        add_event(s["id"], data.get("kind", "violation"), data.get("text", "")[:300],
                  cam=data.get("cam"), screen=data.get("screen"))
        notify(s["id"])
    return jsonify(ok=True)


@app.post("/api/t/<token>/bye")
def api_bye(token):
    s = sess_by_token(token)
    if running(s) and not s["preview"]:
        add_event(s["id"], "info", "Страница теста закрыта или обновляется")
        notify(s["id"])
    return ("", 204)


@app.post("/api/t/<token>/answer")
@token_api
def api_answer(s):
    data = request.get_json(force=True)
    stage, qid, ans = int(data["stage"]), str(data["qid"]), data.get("answer")
    if s["paused"] or s["blocked"] or s["status"] != "run" or s["stage_index"] != stage:
        return jsonify(error="Сейчас ответ не принимается", state=public_state(s)), 409
    st = cfg_of(s)["stages"][stage]
    items = {it["id"]: it for it in st["items"]}
    if qid not in items:
        abort(400)
    if st["type"] == "blitz" and st["items"][s["item_index"]]["id"] != qid:
        return jsonify(error="Время на этот вопрос истекло", state=public_state(s)), 409
    if st["type"] == "situation":
        ans = {str(k)[:80]: str(v)[:5000] for k, v in (ans or {}).items()}
        prev = q1("SELECT score FROM answers WHERE session_id=? AND stage=? AND qid=?", (s["id"], stage, qid))
        exe("INSERT OR REPLACE INTO answers VALUES(?,?,?,?,?,?)",
            (s["id"], stage, qid, json.dumps(ans, ensure_ascii=False), prev["score"] if prev else None, now()))
    else:
        it = items[qid]
        if not isinstance(ans, list):
            ans = [] if ans in (None, "") else [ans]
        ans = sorted({int(a) for a in ans if str(a).isdigit() and int(a) < len(it["options"])})
        if not it.get("multi"):
            ans = ans[:1]
        exe("INSERT OR REPLACE INTO answers VALUES(?,?,?,?,?,?)",
            (s["id"], stage, qid, json.dumps(ans), item_score(it, ans), now()))
        if st["type"] == "blitz":
            blitz_advance(sess_by_id(s["id"]))
    notify(s["id"])
    return jsonify(public_state(tick(s["id"])))


@app.post("/api/t/<token>/finish")
@token_api
def api_finish(s):
    stage = int(request.get_json(force=True)["stage"])
    if s["status"] == "run" and s["stage_index"] == stage and not s["paused"]:
        if cfg_of(s)["stages"][stage]["type"] != "blitz":
            finish_stage(s)
    notify(s["id"])
    return jsonify(public_state(sess_by_id(s["id"])))


# ---------------------------------------------------------------- проверяющий: вход и страницы
def admin_required(f):
    @wraps(f)
    def w(*a, **kw):
        if not session.get("admin"):
            if request.path.startswith("/admin/api"):
                abort(401)
            return redirect(url_for("admin_login", next=request.path))
        return f(*a, **kw)
    return w


@app.route("/admin/login", methods=["GET", "POST"])
def admin_login():
    err = None
    if request.method == "POST":
        if secrets.compare_digest(request.form.get("password", ""), ADMIN_PASSWORD):
            session["admin"] = True
            session.permanent = True
            nxt = request.args.get("next", "")
            return redirect(nxt if nxt.startswith("/admin") else url_for("admin_home"))
        err = "Неверный пароль"
    return render_template("login.html", error=err)


@app.route("/admin/logout")
def admin_logout():
    session.clear()
    return redirect(url_for("admin_login"))


@app.route("/admin")
@admin_required
def admin_home():
    return render_template("admin.html")


@app.route("/admin/edit/<int:tid>")
@admin_required
def admin_edit_page(tid):
    test_by_id(tid)
    return render_template("editor.html", tid=tid)


@app.route("/admin/test/<int:tid>")
@admin_required
def admin_test_page(tid):
    t = test_by_id(tid)
    if t["status"] != "published":
        return redirect(url_for("admin_edit_page", tid=tid))
    return render_template("test.html", tid=tid)


@app.route("/admin/s/<int:sid>")
@admin_required
def admin_session_page(sid):
    sess_by_id(sid)
    return render_template("session.html", sid=sid)


# ---------------------------------------------------------------- проверяющий: тесты и конструктор
def test_counts(tid):
    rows = qa("SELECT id, status FROM sessions WHERE test_id=? AND preview=0", (tid,))
    return {"total": len(rows), "done": sum(1 for r in rows if r["status"] == "done"),
            "online": sum(1 for r in rows if online(r["id"]))}


@app.get("/admin/api/tests")
@admin_required
def admin_tests():
    out = []
    for t in qa("SELECT * FROM tests ORDER BY id DESC"):
        cfg = json.loads(t["config_json"])
        d = {"id": t["id"], "name": t["name"], "status": t["status"], "is_open": bool(t["is_open"]),
             "created": datetime.fromtimestamp(t["created_at"]).strftime("%d.%m.%Y %H:%M"),
             "link": url_for("register_page", ttoken=t["token"]),
             "stages": [f"{st['title']} — {len(st['items'])}" for st in cfg["stages"]]}
        d.update(test_counts(t["id"]))
        out.append(d)
    return jsonify(tests=out, base=public_base())


@app.post("/admin/api/tests")
@admin_required
def admin_create_test():
    data = request.get_json(force=True)
    pilot = data.get("template") == "pilot"
    cfg = demo_config() if pilot else {"reload_limit": 2, "stages": []}
    tid = exe("INSERT INTO tests(name, token, created_at, updated_at, config_json, status) VALUES(?,?,?,?,?,?)",
              ("Новый тест", secrets.token_urlsafe(7), now(), now(), json.dumps(cfg, ensure_ascii=False), "draft"))
    return jsonify(id=tid)


@app.get("/admin/api/test/<int:tid>/config")
@admin_required
def admin_get_config(tid):
    t = test_by_id(tid)
    return jsonify(id=t["id"], name=t["name"], status=t["status"], config=json.loads(t["config_json"]),
                   participants=test_counts(tid)["total"], types=STAGE_TYPES)


@app.post("/admin/api/test/<int:tid>/config")
@admin_required
def admin_save_config(tid):
    """Сохранить из конструктора. mode: draft — черновик, publish — создать тест / сохранить изменения."""
    t = test_by_id(tid)
    data = request.get_json(force=True)
    name = " ".join((data.get("name") or "").split())[:200]
    cfg = normalize_config(data.get("config") or {})
    mode = data.get("mode", "draft")
    if not name:
        return jsonify(error="Укажите название теста", errors=[]), 400
    publish = mode == "publish" or t["status"] == "published"
    if publish:
        errs = validate_config(cfg)
        if errs:
            return jsonify(error="Не сохранено: исправьте места, отмеченные красным",
                           errors=[{"stage": a, "item": b, "text": c} for a, b, c in errs]), 400
    exe("UPDATE tests SET name=?, config_json=?, updated_at=?, status=? WHERE id=?",
        (name, json.dumps(cfg, ensure_ascii=False), now(), "published" if publish else "draft", tid))
    gc_images()
    return jsonify(ok=True, status="published" if publish else "draft", config=cfg)


@app.post("/admin/api/image")
@admin_required
def admin_upload_image():
    f = request.files.get("file")
    if not f:
        return jsonify(error="Файл не выбран"), 400
    try:
        url = save_image(f.stream)
    except ValueError as e:
        return jsonify(error=str(e)), 400
    return jsonify(url=url)


@app.post("/admin/api/import-excel")
@admin_required
def admin_import_excel():
    f = request.files.get("file")
    if not f:
        return jsonify(error="Файл не выбран"), 400
    tmp = os.path.join(DATA, f"import_{uuid.uuid4().hex}.xlsx")
    f.save(tmp)
    try:
        cfg = excel_io.import_workbook(tmp, new_id)
    except Exception as e:  # noqa
        return jsonify(error=f"Файл не принят: {e}"), 400
    finally:
        os.remove(tmp)
    return jsonify(config=normalize_config(cfg))


@app.get("/admin/test/<int:tid>/questions.xlsx")
@admin_required
def admin_export_questions(tid):
    t = test_by_id(tid)
    bio = excel_io.export_workbook(json.loads(t["config_json"]), STAGE_TYPES)
    return send_file(bio, as_attachment=True, download_name=f"voprosy_test_{t['id']}.xlsx")


@app.post("/admin/api/test/<int:tid>/copy")
@admin_required
def admin_copy_test(tid):
    t = test_by_id(tid)
    nid = exe("INSERT INTO tests(name, token, created_at, updated_at, config_json, status) VALUES(?,?,?,?,?,?)",
              (("Копия: " + t["name"])[:200], secrets.token_urlsafe(7), now(), now(), t["config_json"], "draft"))
    return jsonify(id=nid)


def delete_session_files(sid):
    shutil.rmtree(os.path.join(SNAPS, str(sid)), ignore_errors=True)


def delete_sessions(where, args):
    for r in qa(f"SELECT id FROM sessions WHERE {where}", args):
        exe("DELETE FROM answers WHERE session_id=?", (r["id"],))
        exe("DELETE FROM events WHERE session_id=?", (r["id"],))
        exe("DELETE FROM sessions WHERE id=?", (r["id"],))
        delete_session_files(r["id"])
        broadcast(r["id"], "examinee", {"type": "state"})


@app.post("/admin/api/test/<int:tid>/delete")
@admin_required
def admin_delete_test(tid):
    t = test_by_id(tid)
    data = request.get_json(force=True)
    n = test_counts(tid)["total"]
    if n and (data.get("confirm") or "").strip() != t["name"].strip():
        return jsonify(error="Для удаления впишите точное название теста"), 400
    delete_sessions("test_id=?", (tid,))
    exe("DELETE FROM tests WHERE id=?", (tid,))
    gc_images(min_age=0)
    return jsonify(ok=True)


@app.post("/admin/api/test/<int:tid>/preview")
@admin_required
def admin_preview(tid):
    t = test_by_id(tid)
    cfg = normalize_config(json.loads(t["config_json"]))
    if not cfg["stages"] or any(not st["items"] for st in cfg["stages"]):
        return jsonify(error="Сначала добавьте этапы и вопросы и сохраните тест"), 400
    delete_sessions("preview=1 AND created_at<?", (now() - 6 * 3600,))
    token = secrets.token_urlsafe(9)
    exe("INSERT INTO sessions(token, test_id, preview, fio, branch, position, created_at, config_json, status) "
        "VALUES(?,?,?,?,?,?,?,?,?)", (token, tid, 1, "Просмотр глазами работника", "", "", now(),
                                      json.dumps(cfg, ensure_ascii=False), "wait"))
    return jsonify(url=url_for("examinee_page", token=token))


@app.get("/admin/api/test/<int:tid>")
@admin_required
def admin_test(tid):
    t = test_by_id(tid)
    sess = [tick(r["id"]) for r in qa("SELECT id FROM sessions WHERE test_id=? AND preview=0 ORDER BY id", (tid,))]
    briefs = []
    for s in sess:
        b = session_brief(s)
        b["status_text"] = status_text(b)
        briefs.append(b)
    ids = [s["id"] for s in sess]
    feed, snaps = [], 0
    if ids:
        marks = ",".join("?" * len(ids))
        for e in qa(f"SELECT e.*, s.fio FROM events e JOIN sessions s ON s.id=e.session_id WHERE e.session_id "
                    f"IN ({marks}) AND e.kind IN ('violation','manual','reload') ORDER BY e.id DESC LIMIT 50", ids):
            feed.append(dict(e))
        snaps = q1(f"SELECT COUNT(*) n FROM events WHERE session_id IN ({marks}) AND "
                   f"(cam_file IS NOT NULL OR screen_file IS NOT NULL)", ids)["n"]
    cfg = json.loads(t["config_json"])
    n = len(cfg["stages"])
    ready = [sum(1 for b in briefs if b["status"] == "wait" and b["stage_index"] == i) for i in range(n)]
    runs = [sum(1 for b in briefs if b["status"] == "run" and b["stage_index"] == i) for i in range(n)]
    return jsonify(test={"id": t["id"], "name": t["name"], "is_open": bool(t["is_open"]),
                         "link": url_for("register_page", ttoken=t["token"]),
                         "stages": [{"title": st["title"], "type": st["type"], "count": len(st["items"]),
                                     "max": stage_max(st)} for st in cfg["stages"]]},
                   sessions=briefs, feed=feed, ready=ready, running=runs, snaps=snaps, ice=ICE_SERVERS, now=now(),
                   base=public_base())


@app.post("/admin/api/test/<int:tid>/action")
@admin_required
def admin_test_action(tid):
    test_by_id(tid)
    data = request.get_json(force=True)
    act = data.get("action")
    if act == "start_all":
        i = int(data["stage"])
        started = 0
        for r in qa("SELECT id FROM sessions WHERE test_id=? AND preview=0 AND status='wait' AND stage_index=?",
                    (tid, i)):
            if start_stage(tick(r["id"]), i):
                started += 1
        return jsonify(ok=True, started=started)
    if act in ("open", "close"):
        exe("UPDATE tests SET is_open=? WHERE id=?", (1 if act == "open" else 0, tid))
        return jsonify(ok=True)
    if act == "delete_snaps":
        if (data.get("confirm") or "").strip().upper() != "УДАЛИТЬ":
            return jsonify(error="Для подтверждения впишите слово УДАЛИТЬ"), 400
        cnt = 0
        for r in qa("SELECT id FROM sessions WHERE test_id=?", (tid,)):
            cnt += q1("SELECT COUNT(*) n FROM events WHERE session_id=? AND (cam_file IS NOT NULL OR screen_file IS "
                      "NOT NULL)", (r["id"],))["n"]
            exe("UPDATE events SET cam_file=NULL, screen_file=NULL, snap_deleted=1 WHERE session_id=? AND "
                "(cam_file IS NOT NULL OR screen_file IS NOT NULL)", (r["id"],))
            delete_session_files(r["id"])
            notify(r["id"])
        return jsonify(ok=True, deleted=cnt)
    abort(400)


@app.get("/admin/api/test/<int:tid>/snaps-size")
@admin_required
def admin_snaps_size(tid):
    total, files = 0, 0
    for r in qa("SELECT id FROM sessions WHERE test_id=?", (tid,)):
        d = os.path.join(SNAPS, str(r["id"]))
        if os.path.isdir(d):
            for n in os.listdir(d):
                total += os.path.getsize(os.path.join(d, n))
                files += 1
    return jsonify(files=files, mb=round(total / 1024 / 1024, 1))


# ---------------------------------------------------------------- проверяющий: участник
def admin_state(s):
    d = session_brief(s)
    d["status_text"] = status_text(d)
    cfg = cfg_of(s)
    t = q1("SELECT id, name FROM tests WHERE id=?", (s["test_id"],))
    d["test"] = dict(t) if t else None
    d["grade_comment"] = s["grade_comment"] or ""
    ans = {(r["stage"], r["qid"]): r for r in qa("SELECT * FROM answers WHERE session_id=?", (s["id"],))}
    sit = []
    for i, st in enumerate(cfg["stages"]):
        if st["type"] != "situation":
            continue
        items = []
        for it in st["items"]:
            a = ans.get((i, it["id"]))
            items.append({"id": it["id"], "text": it["text"], "image": it["image"], "max": it["max"],
                          "answer": json.loads(a["answer"]) if a and a["answer"] else {},
                          "score": a["score"] if a else None})
        sit.append({"stage": i, "title": st["title"], "fields": st["fields"], "items": items})
    d["situation"] = sit
    d["stages"] = [{"title": st["title"], "type": st["type"]} for st in cfg["stages"]]
    d["events"] = [dict(e) for e in qa("SELECT * FROM events WHERE session_id=? ORDER BY id DESC", (s["id"],))]
    d["ice"] = ICE_SERVERS
    return d


@app.get("/admin/api/session/<int:sid>")
@admin_required
def admin_session(sid):
    return jsonify(admin_state(tick(sid)))


@app.post("/admin/api/session/<int:sid>/action")
@admin_required
def admin_action(sid):
    s = tick(sid)
    data = request.get_json(force=True)
    act = data.get("action")
    if act == "start":
        if not start_stage(s, int(data["stage"])):
            return jsonify(error="Этап нельзя начать: работник ещё не готов к нему"), 409
    elif act == "unblock":
        exe("UPDATE sessions SET blocked=0 WHERE id=?", (sid,))
        add_event(sid, "info", "Проверяющий разрешил продолжить тест", source="examiner")
    elif act == "manual":
        add_event(sid, "manual", "Нарушение зафиксировано проверяющим", source="examiner",
                  comment=(data.get("comment") or "")[:500], cam=data.get("cam"), screen=data.get("screen"))
    elif act == "grade":
        cfg = cfg_of(s)
        for g in data.get("grades", []):
            i, qid, val = int(g["stage"]), str(g["qid"]), g.get("score")
            st = cfg["stages"][i]
            it = next((x for x in st["items"] if x["id"] == qid), None)
            if st["type"] != "situation" or not it:
                continue
            if val in ("", None):
                sc = None
            else:
                try:
                    sc = float(str(val).replace(",", "."))
                except ValueError:
                    return jsonify(error="Балл должен быть числом"), 400
                if not 0 <= sc <= it["max"]:
                    return jsonify(error=f"Балл за задание — от 0 до {it['max']:g}"), 400
            row = q1("SELECT answer FROM answers WHERE session_id=? AND stage=? AND qid=?", (sid, i, qid))
            exe("INSERT OR REPLACE INTO answers VALUES(?,?,?,?,?,?)",
                (sid, i, qid, row["answer"] if row else "", sc, now()))
        exe("UPDATE sessions SET grade_comment=? WHERE id=?", ((data.get("comment") or "")[:2000], sid))
    elif act == "finish":
        exe("UPDATE sessions SET status='done', deadline=NULL, remaining=NULL, paused=0, finished_at=? WHERE id=?",
            (now(), sid))
        add_event(sid, "stage", "Проверяющий досрочно завершил тест", source="examiner",
                  comment=(data.get("comment") or "")[:500])
    elif act in ("annul", "unannul"):
        exe("UPDATE sessions SET annulled=? WHERE id=?", (1 if act == "annul" else 0, sid))
        add_event(sid, "manual" if act == "annul" else "info",
                  "Результат аннулирован проверяющим (0 очков в рейтинг)" if act == "annul"
                  else "Аннулирование результата отменено", source="examiner",
                  comment=(data.get("comment") or "")[:500])
    elif act == "delete":
        delete_sessions("id=?", (sid,))
        broadcast(sid, "examiner", {"type": "update", "sid": sid})
        gc_images()
        return jsonify(ok=True, test_id=s["test_id"])
    else:
        abort(400)
    notify(sid)
    return jsonify(admin_state(tick(sid)))


@app.get("/admin/snap/<int:sid>/<name>")
@admin_required
def admin_snap(sid, name):
    return send_from_directory(os.path.join(SNAPS, str(sid)), name)


# ---------------------------------------------------------------- рейтинг
RATING_BRANCHES = [b for b in BRANCHES if b not in rating.EXCLUDED_BRANCHES]


def rating_inputs():
    tests = {}
    for t in qa("SELECT id, name, config_json FROM tests WHERE status='published'"):
        cfg = json.loads(t["config_json"])
        tests[t["id"]] = {"name": t["name"], "coef": float(cfg.get("rating_coef", 1))}
    attempts = []
    for s in qa("SELECT * FROM sessions WHERE preview=0 AND (status='done' OR annulled=1)"):
        if s["test_id"] not in tests:
            continue
        scores, total, total_max = session_scores(s)
        attempts.append({"session_id": s["id"], "test_id": s["test_id"], "fio": s["fio"], "branch": s["branch"],
                         "ts": s["created_at"], "pct": (total / total_max * 100) if total_max else 0.0,
                         "coef": tests[s["test_id"]]["coef"], "annulled": bool(s["annulled"]),
                         "provisional": any(not x["graded"] for x in scores)})
    return attempts, tests


def staff_for(year):
    return {r["branch"]: r["staff"] for r in qa("SELECT branch, staff FROM branch_staff WHERE year=?", (year,))}


def rating_years():
    ys = {datetime.now().year}
    for r in qa("SELECT created_at FROM sessions WHERE preview=0"):
        ys.add(datetime.fromtimestamp(r["created_at"]).year)
    return sorted(ys, reverse=True)


def rating_for(year):
    attempts, tests = rating_inputs()
    return rating.compute(attempts, staff_for(year), tests, year), attempts


def my_rating(s):
    """Что показать работнику после теста: очки в рейтинг и места."""
    if s["preview"]:
        return None
    year = datetime.fromtimestamp(s["created_at"]).year
    data, attempts = rating_for(year)
    t = next((x for x in data["tests"] if x["id"] == s["test_id"]), None)
    coef = json.loads(test_by_id(s["test_id"])["config_json"]).get("rating_coef", 1) if s["test_id"] else 0
    if not coef:
        return {"counted": False, "reason": "Этот тест не учитывается в рейтинге."}
    key = rating.person_key(s["fio"], s["branch"])
    firsts = {(a["test_id"], rating.person_key(a["fio"], a["branch"])): a
              for a in sorted(attempts, key=lambda a: a["ts"], reverse=True)}
    first = firsts.get((s["test_id"], key))
    if first and first["session_id"] != s["id"]:
        return {"counted": False, "reason": "В рейтинг засчитывается только первая попытка по тесту."}
    me = next((r for r in data["personal"] if r["key"] == key), None)
    br = next((r for r in data["league"] if r["branch"] == s["branch"]), None)
    scores, total, total_max = session_scores(s)
    pts = 0.0 if s["annulled"] else round((total / total_max * 100 if total_max else 0) * float(coef), 2)
    return {"counted": True, "points": pts, "coef": coef, "provisional": any(not x["graded"] for x in scores),
            "place": me["place"] if me else None, "people": len(data["personal"]),
            "branch_place": br["place"] if br else None, "branches": sum(1 for r in data["league"] if r["place"]),
            "year": year, "test_listed": bool(t)}


@app.route("/rating")
def rating_page():
    return render_template("rating.html", years=rating_years())


@app.get("/api/rating")
def api_rating():
    year = request.args.get("year", type=int) or datetime.now().year
    data, _ = rating_for(year)
    for r in data["personal"] + data["breakthrough"]:
        r.pop("key", None)
    data["personal"] = data["personal"][:10]
    data["breakthrough"] = data["breakthrough"][:10]
    data["updated"] = datetime.now().strftime("%d.%m.%Y %H:%M")
    return jsonify(data)


@app.route("/admin/rating")
@admin_required
def admin_rating_page():
    return render_template("staff.html", years=rating_years(), branches=RATING_BRANCHES)


@app.get("/admin/api/staff")
@admin_required
def admin_get_staff():
    year = request.args.get("year", type=int) or datetime.now().year
    return jsonify(year=year, staff=staff_for(year), base=public_base())


@app.post("/admin/api/staff")
@admin_required
def admin_save_staff():
    data = request.get_json(force=True)
    year = int(data.get("year") or datetime.now().year)
    for b, n in (data.get("staff") or {}).items():
        if b not in RATING_BRANCHES:
            continue
        n = int(_num(n, 0, 0, 10000)) if str(n).strip() != "" else 0
        exe("INSERT OR REPLACE INTO branch_staff VALUES(?,?,?)", (year, b, n))
    return jsonify(ok=True)


# ---------------------------------------------------------------- выгрузки
def fmt_ts(ts):
    return datetime.fromtimestamp(ts).strftime("%d.%m.%Y %H:%M:%S") if ts else ""


def collect_results(tid=None):
    tests = {t["id"]: t["name"] for t in qa("SELECT id, name FROM tests")}
    if tid:
        ids = qa("SELECT id FROM sessions WHERE test_id=? AND preview=0 ORDER BY id", (tid,))
    else:
        ids = qa("SELECT id FROM sessions WHERE preview=0 ORDER BY test_id, id")
    out = []
    for r in ids:
        s = tick(r["id"])
        b = session_brief(s)
        b["status_text"] = status_text(b)
        b["test_name"] = tests.get(s["test_id"], "")
        b["created_ts"] = s["created_at"]
        b["finished_ts"] = s["finished_at"]
        b["grade_comment"] = s["grade_comment"] or ""
        b["config"] = cfg_of(s)
        b["answers"] = {(a["stage"], a["qid"]): dict(a) for a in qa("SELECT * FROM answers WHERE session_id=?",
                                                                     (s["id"],))}
        b["events"] = [dict(e) for e in qa("SELECT * FROM events WHERE session_id=? ORDER BY id", (s["id"],))]
        out.append(b)
    return out


@app.get("/admin/export.xlsx")
@admin_required
def admin_export():
    tid = request.args.get("test", type=int)
    bio = excel_io.export_results(collect_results(tid), fmt_ts)
    prefix = f"test_{tid}_" if tid else ""
    return send_file(bio, as_attachment=True, download_name=f"rezultaty_{prefix}{datetime.now():%Y%m%d_%H%M}.xlsx")


@app.get("/admin/test/<int:tid>/protocol.docx")
@admin_required
def admin_protocol(tid):
    t = test_by_id(tid)
    try:
        import protocol
    except ImportError:
        return ("<p style='font:16px sans-serif;padding:20px'>Протокол недоступен: не установлена библиотека "
                "python-docx. Выполните в терминале <b>pip install -r requirements.txt</b> и перезапустите "
                "приложение.</p>", 503)
    bio = protocol.build(COMPANY, t["name"], json.loads(t["config_json"]), collect_results(tid))
    return send_file(bio, as_attachment=True, download_name=f"protokol_test_{tid}_{datetime.now():%Y%m%d}.docx")


# ---------------------------------------------------------------- WebSocket (видео и уведомления)
@sock.route("/ws/examinee/<token>")
def ws_examinee(ws, token):
    s = q1("SELECT id FROM sessions WHERE token=?", (token,))
    if not s:
        return
    sid = s["id"]
    r = room(sid)
    r["examinee"].add(ws)
    presence(sid)
    try:
        while True:
            raw = ws.receive()
            if raw is None:
                break
            msg = json.loads(raw)
            if msg.get("type") == "signal":
                to = msg.get("data", {}).get("to")
                for w, pid in list(r["examiner"].items()):
                    if not to or pid == to:
                        ws_send(w, msg)
            elif msg.get("type") == "ping":
                ws_send(ws, {"type": "pong"})
    except Exception:
        pass
    finally:
        r["examinee"].discard(ws)
        WS_LOCKS.pop(id(ws), None)
        presence(sid)
        if not r["examinee"]:
            # Работник пропал (закрыл страницу, пропала сеть) — останавливаем время
            s = q1("SELECT * FROM sessions WHERE id=?", (sid,))
            if s and running(s) and not s["preview"]:
                if do_pause(sid, "disconnect"):
                    add_event(sid, "info", "Связь со страницей работника потеряна, время остановлено")
                    notify(sid)


@sock.route("/ws/examiner/<int:sid>")
def ws_examiner(ws, sid):
    if not session.get("admin"):
        return
    r = room(sid)
    pid = secrets.token_hex(4)
    r["examiner"][ws] = pid
    ws_send(ws, {"type": "hello", "pid": pid})
    presence(sid)
    try:
        while True:
            raw = ws.receive()
            if raw is None:
                break
            msg = json.loads(raw)
            if msg.get("type") == "signal":
                msg.setdefault("data", {})["from"] = pid
                broadcast(sid, "examinee", msg)
            elif msg.get("type") == "ping":
                ws_send(ws, {"type": "pong"})
    except Exception:
        pass
    finally:
        r["examiner"].pop(ws, None)
        WS_LOCKS.pop(id(ws), None)
        broadcast(sid, "examinee", {"type": "peer-left", "pid": pid})
        presence(sid)


init_db()

if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    print(f"\n  Проверяющий:  http://localhost:{port}/admin   (пароль: {ADMIN_PASSWORD})\n")
    app.run(host="0.0.0.0", port=port, threaded=True, debug=False)
