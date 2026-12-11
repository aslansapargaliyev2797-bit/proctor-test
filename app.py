"""Трёхэтапное тестирование с наблюдением (камера + экран) — АО «Интергаз Центральная Азия».

Запуск:  python app.py      (порт 5000, пароль проверяющего — переменная ADMIN_PASSWORD, по умолчанию admin)
"""
import base64
import io
import json
import os
import secrets
import shutil
import sqlite3
import threading
import time
from datetime import datetime
from functools import wraps

from flask import (Flask, abort, jsonify, redirect, render_template, request,
                   send_file, send_from_directory, session, url_for)
from flask_sock import Sock
from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font, PatternFill

BASE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(BASE, "data")
SNAPS = os.path.join(DATA, "snaps")
TEST_FILES = os.path.join(DATA, "tests")
DB_PATH = os.path.join(DATA, "proctor.db")
DEFAULT_QUESTIONS = os.path.join(BASE, "questions.xlsx")
for d in (SNAPS, TEST_FILES):
    os.makedirs(d, exist_ok=True)

COMPANY = "АО «Интергаз Центральная Азия»"
BRANCHES = ["Центральный аппарат", "УМГ «Уральск»", "УМГ «Актобе»", "УМГ «Алматы»", "УМГ «Актау»",
            "УМГ «Атырау»", "УМГ «Тараз»", "УМГ «Шымкент»", "УМГ «Кызылорда»", "УМГ «Караганда»",
            "УМГ «Костанай»", "ИТЦ", "Другое"]
ADMIN_PASSWORD = os.environ.get("ADMIN_PASSWORD", "admin")
# Список STUN/TURN-серверов для видео. Для внутренней сети ДИТиС может указать свой TURN.
ICE_SERVERS = json.loads(os.environ.get("ICE_SERVERS", '[{"urls": "stun:stun.l.google.com:19302"}]'))

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 20 * 1024 * 1024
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
STAGE_NAMES = {1: "Классический тест", 2: "Ситуационный тест", 3: "Блиц"}
STATUS_NAMES = {
    "new": "Нет согласия", "setup": "Включает камеру и экран",
    "wait1": "Готов к этапу 1", "stage1": "Этап 1 идёт",
    "wait2": "Готов к этапу 2", "stage2": "Этап 2 идёт",
    "wait3": "Готов к этапу 3", "stage3": "Этап 3 идёт", "done": "Завершён",
}
PAUSE_NAMES = {
    "hidden": "ушёл с вкладки теста", "blur": "переключился на другое окно",
    "fullscreen": "вышел из полноэкранного режима", "screen": "остановлен показ экрана",
    "camera": "отключена камера", "reload": "страница обновлена, ждём камеру и экран",
    "disconnect": "потеряна связь со страницей работника",
}


# ---------------------------------------------------------------- база данных
CON = sqlite3.connect(DB_PATH, check_same_thread=False)
CON.row_factory = sqlite3.Row


def init_db():
    with LOCK:
        CON.executescript("""
        CREATE TABLE IF NOT EXISTS tests(
            id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT, token TEXT UNIQUE, created_at REAL,
            questions_json TEXT, stage1_seconds INTEGER, blitz_seconds INTEGER, reload_limit INTEGER,
            is_open INTEGER DEFAULT 1);
        CREATE TABLE IF NOT EXISTS sessions(
            id INTEGER PRIMARY KEY AUTOINCREMENT, token TEXT UNIQUE, fio TEXT, branch TEXT, position TEXT,
            created_at REAL, questions_json TEXT, status TEXT DEFAULT 'new',
            stage1_seconds INTEGER, blitz_seconds INTEGER, reload_limit INTEGER,
            deadline REAL, remaining REAL, blitz_index INTEGER DEFAULT 0,
            paused INTEGER DEFAULT 0, pause_reason TEXT, blocked INTEGER DEFAULT 0,
            reload_count INTEGER DEFAULT 0, joined INTEGER DEFAULT 0,
            consent_at REAL, s1_timeout INTEGER DEFAULT 0,
            stage2_score REAL, stage2_comment TEXT, finished_at REAL, test_id INTEGER);
        CREATE TABLE IF NOT EXISTS answers(
            session_id INTEGER, stage INTEGER, qid TEXT, answer TEXT, correct INTEGER, ts REAL,
            PRIMARY KEY(session_id, stage, qid));
        CREATE TABLE IF NOT EXISTS events(
            id INTEGER PRIMARY KEY AUTOINCREMENT, session_id INTEGER, ts REAL, kind TEXT, text TEXT,
            source TEXT, comment TEXT, cam_file TEXT, screen_file TEXT);
        """)
        cols = [r["name"] for r in CON.execute("PRAGMA table_info(sessions)")]
        if "test_id" not in cols:  # база от первой демо-версии
            CON.execute("ALTER TABLE sessions ADD COLUMN test_id INTEGER")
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


# ---------------------------------------------------------------- вопросы (Excel)
def _rows(ws):
    out = []
    for row in ws.iter_rows(min_row=2, values_only=True):
        if row and any(v not in (None, "") for v in row):
            out.append(["" if v is None else str(v).strip() for v in row])
    return out


def parse_questions(path):
    wb = load_workbook(path, data_only=True)
    need = ["QUESTIONS_STAGE1", "QUESTIONS_STAGE2", "QUESTIONS_STAGE3"]
    miss = [n for n in need if n not in wb.sheetnames]
    if miss:
        raise ValueError("в файле нет листов: " + ", ".join(miss))
    res, errors = {}, []
    for st, name in ((1, "QUESTIONS_STAGE1"), (3, "QUESTIONS_STAGE3")):
        items = []
        for i, r in enumerate(_rows(wb[name]), start=2):
            r += [""] * (7 - len(r))
            qid, text, a, b, c, d, right = r[:7]
            right = right.upper().replace("А", "A").replace("В", "B").replace("С", "C")
            if not text:
                continue
            if right not in ("A", "B", "C", "D"):
                errors.append(f"{name}, строка {i}: правильный ответ должен быть A, B, C или D")
                continue
            items.append({"id": qid or f"{st}-{i}", "text": text, "options": {"A": a, "B": b, "C": c, "D": d},
                          "right": right})
        res[str(st)] = items
    items = []
    for i, r in enumerate(_rows(wb["QUESTIONS_STAGE2"]), start=2):
        r += [""] * (3 - len(r))
        qid, img, text = r[:3]
        if not text:
            continue
        if img and not img.startswith("http"):
            img = "/static/img/" + img
        items.append({"id": qid or f"2-{i}", "image": img, "text": text})
    res["2"] = items
    for st in ("1", "2", "3"):
        if not res[st]:
            errors.append(f"этап {st}: нет ни одного вопроса")
    if errors:
        raise ValueError("; ".join(errors))
    return res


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
    """Сообщить обеим сторонам, что состояние сессии изменилось."""
    broadcast(sid, "examinee", {"type": "state"})
    broadcast(sid, "examiner", {"type": "update", "sid": sid})


def presence(sid):
    r = room(sid)
    msg = {"type": "presence", "examinee": bool(r["examinee"]), "examiner": bool(r["examiner"])}
    broadcast(sid, "examinee", msg)
    broadcast(sid, "examiner", msg)


def public_base():
    """Публичный адрес туннеля (если запущен через start.sh), иначе пусто — тогда берётся адрес из браузера."""
    try:
        with open(os.path.join(DATA, "public_url.txt")) as f:
            return f.read().strip()
    except OSError:
        return ""


def online(sid):
    return bool(room(sid)["examinee"])


# ---------------------------------------------------------------- логика сессии
def now():
    return time.time()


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


def score_stage(s, stage):
    qs = json.loads(s["questions_json"])[str(stage)]
    ans = {r["qid"]: r for r in qa("SELECT * FROM answers WHERE session_id=? AND stage=?", (s["id"], stage))}
    correct = sum(1 for q in qs if ans.get(q["id"]) and ans[q["id"]]["correct"])
    return correct, len(qs)


def finish_stage1(s, timeout=False):
    exe("UPDATE sessions SET status='wait2', deadline=NULL, remaining=NULL, s1_timeout=? WHERE id=?",
        (1 if timeout else 0, s["id"]))
    add_event(s["id"], "stage", "Этап 1 завершён" + (" по истечении времени" if timeout else " работником"),
              source="system")


def blitz_advance(s):
    """Перейти к следующему вопросу блица (или завершить тест)."""
    qs = json.loads(s["questions_json"])["3"]
    nxt = (s["blitz_index"] or 0) + 1
    if nxt >= len(qs):
        exe("UPDATE sessions SET status='done', deadline=NULL, remaining=NULL, paused=0, blitz_index=?, "
            "finished_at=? WHERE id=?", (nxt, now(), s["id"]))
        add_event(s["id"], "stage", "Тест завершён", source="system")
    else:
        exe("UPDATE sessions SET blitz_index=?, deadline=? WHERE id=?", (nxt, now() + s["blitz_seconds"], s["id"]))


def tick(sid):
    """Проверить таймеры на сервере. Возвращает свежую запись сессии."""
    changed = False
    with LOCK:
        for _ in range(1000):
            s = sess_by_id(sid)
            if s["paused"] or s["blocked"] or not s["deadline"] or now() < s["deadline"]:
                break
            if s["status"] == "stage1":
                finish_stage1(s, timeout=True)
            elif s["status"] == "stage3":
                q = json.loads(s["questions_json"])["3"][s["blitz_index"]]
                exe("INSERT OR IGNORE INTO answers VALUES(?,?,?,?,?,?)", (sid, 3, q["id"], "", 0, now()))
                blitz_advance(s)
            else:
                break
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


def start_stage(s, n):
    """Проверяющий запускает этап n. Возвращает True, если этап начат."""
    if s["status"] != f"wait{n}":
        return False
    sid = s["id"]
    with LOCK:
        if n == 1:
            exe("UPDATE sessions SET status='stage1', deadline=? WHERE id=?", (now() + s["stage1_seconds"], sid))
        elif n == 2:
            exe("UPDATE sessions SET status='stage2', deadline=NULL WHERE id=?", (sid,))
        else:
            exe("UPDATE sessions SET status='stage3', blitz_index=0, deadline=? WHERE id=?",
                (now() + s["blitz_seconds"], sid))
        if s["paused"]:  # время на паузе не идёт
            exe("UPDATE sessions SET remaining=deadline-?, deadline=NULL WHERE id=? AND deadline IS NOT NULL",
                (now(), sid))
    add_event(sid, "stage", f"Проверяющий начал этап {n} «{STAGE_NAMES[n]}»", source="system")
    notify(sid)
    return True


def remaining_of(s):
    if s["deadline"]:
        return max(0, s["deadline"] - now())
    return s["remaining"]


def public_state(s):
    """Состояние для страницы работника (без правильных ответов)."""
    qs = json.loads(s["questions_json"])
    st = s["status"]
    t = q1("SELECT name FROM tests WHERE id=?", (s["test_id"],)) if s["test_id"] else None
    out = {"status": st, "fio": s["fio"], "test_name": t["name"] if t else "", "paused": bool(s["paused"]),
           "pause_reason": s["pause_reason"], "blocked": bool(s["blocked"]), "reload_count": s["reload_count"],
           "reload_limit": s["reload_limit"], "counts": {k: len(v) for k, v in qs.items()},
           "stage1_minutes": round(s["stage1_seconds"] / 60, 1), "blitz_seconds": s["blitz_seconds"],
           "ice": ICE_SERVERS, "remaining": remaining_of(s)}
    stage_no = int(st[-1]) if st[-1].isdigit() else 0
    ans = {r["qid"]: r["answer"] for r in qa("SELECT qid, answer FROM answers WHERE session_id=? AND stage=?",
                                              (s["id"], stage_no))}
    if st == "stage1":
        out["questions"] = [{"id": q["id"], "text": q["text"], "options": q["options"]} for q in qs["1"]]
        out["answers"] = ans
    elif st == "stage2":
        out["questions"] = qs["2"]
        out["answers"] = {k: json.loads(v) if v else {} for k, v in ans.items()}
    elif st == "stage3":
        i = s["blitz_index"]
        q = qs["3"][i]
        out["blitz"] = {"index": i, "total": len(qs["3"]),
                        "question": {"id": q["id"], "text": q["text"], "options": q["options"]}}
    elif st == "done":
        c1, t1 = score_stage(s, 1)
        c3, t3 = score_stage(s, 3)
        out["result"] = {"s1": [c1, t1], "s3": [c3, t3], "s2": s["stage2_score"]}
    return out


def session_brief(s):
    c1, t1 = score_stage(s, 1)
    c3, t3 = score_stage(s, 3)
    ev = qa("SELECT kind, ts FROM events WHERE session_id=? AND kind IN ('violation','manual','reload') "
            "ORDER BY id DESC", (s["id"],))
    answered = {r["stage"]: r["n"] for r in qa(
        "SELECT stage, COUNT(*) n FROM answers WHERE session_id=? AND answer<>'' GROUP BY stage", (s["id"],))}
    return {"id": s["id"], "fio": s["fio"], "branch": s["branch"], "position": s["position"],
            "created": datetime.fromtimestamp(s["created_at"]).strftime("%d.%m.%Y %H:%M"),
            "status": s["status"], "status_name": STATUS_NAMES.get(s["status"]), "online": online(s["id"]),
            "paused": bool(s["paused"]), "pause_name": PAUSE_NAMES.get(s["pause_reason"], s["pause_reason"]),
            "blocked": bool(s["blocked"]), "s1": [c1, t1], "s3": [c3, t3], "s2": s["stage2_score"],
            "total": c1 + c3 + (s["stage2_score"] or 0), "violations": len(ev),
            "last_violation": ev[0]["ts"] if ev else None, "answered": answered,
            "blitz_index": s["blitz_index"], "remaining": remaining_of(s), "reload_count": s["reload_count"],
            "reload_limit": s["reload_limit"]}


def admin_state(s):
    qs = json.loads(s["questions_json"])
    d = dict(s)
    d.pop("questions_json")
    d.update(session_brief(s))
    t = q1("SELECT id, name FROM tests WHERE id=?", (s["test_id"],)) if s["test_id"] else None
    d["test"] = dict(t) if t else None
    answers = qa("SELECT * FROM answers WHERE session_id=? AND stage=2", (s["id"],))
    a2 = {a["qid"]: json.loads(a["answer"]) if a["answer"] else {} for a in answers}
    d["stage2"] = [{"id": q["id"], "text": q["text"], "image": q["image"], "answer": a2.get(q["id"], {})}
                   for q in qs["2"]]
    d["counts"] = {k: len(v) for k, v in qs.items()}
    d["events"] = [dict(e) for e in qa("SELECT * FROM events WHERE session_id=? ORDER BY id DESC", (s["id"],))]
    d["ice"] = ICE_SERVERS
    return d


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
    if not t:
        abort(404)
    return render_template("register.html", test=t, branches=BRANCHES)


@app.post("/api/test/<ttoken>/register")
def api_register(ttoken):
    t = q1("SELECT * FROM tests WHERE token=?", (ttoken,))
    if not t:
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
    sid = exe("INSERT INTO sessions(token, fio, branch, position, created_at, questions_json, stage1_seconds, "
              "blitz_seconds, reload_limit, status, consent_at, test_id) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
              (token, fio[:150], branch[:100], position[:150], now(), t["questions_json"], t["stage1_seconds"],
               t["blitz_seconds"], t["reload_limit"], "setup", now(), t["id"]))
    add_event(sid, "stage", "Работник зарегистрировался и дал согласие на обработку персональных данных",
              source="system")
    return jsonify(token=token)


@app.route("/t/<token>")
def examinee_page(token):
    s = sess_by_token(token)
    t = q1("SELECT token FROM tests WHERE id=?", (s["test_id"],)) if s["test_id"] else None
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
    if s["status"] not in ("new", "setup", "done"):
        if s["joined"]:
            exe("UPDATE sessions SET reload_count=reload_count+1 WHERE id=?", (sid,))
            s = sess_by_id(sid)
            lim = s["reload_limit"]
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


@app.post("/api/t/<token>/consent")
@token_api
def api_consent(s):
    if s["status"] == "new":
        exe("UPDATE sessions SET status='setup', consent_at=? WHERE id=?", (now(), s["id"]))
        add_event(s["id"], "stage", "Дано согласие на обработку персональных данных", source="system")
        notify(s["id"])
    return jsonify(public_state(sess_by_id(s["id"])))


@app.post("/api/t/<token>/ready")
@token_api
def api_ready(s):
    """Камера, экран и полноэкранный режим включены."""
    if s["status"] == "setup":
        exe("UPDATE sessions SET status='wait1' WHERE id=?", (s["id"],))
        add_event(s["id"], "stage", "Камера и показ экрана включены, работник готов к этапу 1", source="system")
    elif s["paused"]:
        if do_resume(s["id"]):
            add_event(s["id"], "info", "Камера, экран и полноэкранный режим снова включены, тест продолжен",
                      source="system")
    notify(s["id"])
    return jsonify(public_state(sess_by_id(s["id"])))


@app.post("/api/t/<token>/pause")
@token_api
def api_pause(s):
    data = request.get_json(force=True)
    reason = data.get("reason", "blur")
    if s["status"] not in ("new", "setup", "done"):
        if do_pause(s["id"], reason):
            add_event(s["id"], "violation", "Пауза: " + PAUSE_NAMES.get(reason, reason),
                      cam=data.get("cam"), screen=data.get("screen"))
            notify(s["id"])
    return jsonify(public_state(sess_by_id(s["id"])))


@app.post("/api/t/<token>/event")
@token_api
def api_event(s):
    data = request.get_json(force=True)
    add_event(s["id"], data.get("kind", "violation"), data.get("text", "")[:300],
              cam=data.get("cam"), screen=data.get("screen"))
    notify(s["id"])
    return jsonify(ok=True)


@app.post("/api/t/<token>/bye")
def api_bye(token):
    s = sess_by_token(token)
    if s["status"] not in ("new", "setup", "done"):
        add_event(s["id"], "info", "Страница теста закрыта или обновляется")
        notify(s["id"])
    return ("", 204)


@app.post("/api/t/<token>/answer")
@token_api
def api_answer(s):
    data = request.get_json(force=True)
    stage, qid, ans = int(data["stage"]), str(data["qid"]), data.get("answer", "")
    if s["paused"] or s["blocked"] or s["status"] != f"stage{stage}":
        return jsonify(error="Сейчас ответ не принимается", state=public_state(s)), 409
    qs = {q["id"]: q for q in json.loads(s["questions_json"])[str(stage)]}
    if qid not in qs:
        abort(400)
    if stage == 3:
        cur = json.loads(s["questions_json"])["3"][s["blitz_index"]]
        if cur["id"] != qid:
            return jsonify(error="Время на этот вопрос истекло", state=public_state(s)), 409
    correct = None
    if stage in (1, 3):
        correct = 1 if ans == qs[qid]["right"] else 0
    else:
        ans = json.dumps(ans, ensure_ascii=False)
    exe("INSERT OR REPLACE INTO answers VALUES(?,?,?,?,?,?)", (s["id"], stage, qid, ans, correct, now()))
    if stage == 3:
        blitz_advance(sess_by_id(s["id"]))
    notify(s["id"])
    return jsonify(public_state(tick(s["id"])))


@app.post("/api/t/<token>/finish")
@token_api
def api_finish(s):
    stage = int(request.get_json(force=True)["stage"])
    if s["status"] == "stage1" and stage == 1 and not s["paused"]:
        finish_stage1(s)
    elif s["status"] == "stage2" and stage == 2 and not s["paused"]:
        exe("UPDATE sessions SET status='wait3' WHERE id=?", (s["id"],))
        add_event(s["id"], "stage", "Этап 2 завершён работником", source="system")
    notify(s["id"])
    return jsonify(public_state(sess_by_id(s["id"])))


# ---------------------------------------------------------------- проверяющий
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


@app.route("/admin/test/<int:tid>")
@admin_required
def admin_test_page(tid):
    test_by_id(tid)
    return render_template("test.html", tid=tid)


@app.route("/admin/s/<int:sid>")
@admin_required
def admin_session_page(sid):
    sess_by_id(sid)
    return render_template("session.html", sid=sid)


def _parse_settings(data):
    try:
        m = float(str(data.get("stage1_minutes", "20")).replace(",", "."))
        b = int(data.get("blitz_seconds", 15))
        r = int(data.get("reload_limit", 2))
        assert 1 <= m <= 240 and 3 <= b <= 300 and 0 <= r <= 50
    except Exception:
        raise ValueError("проверьте значения: минуты 1–240, секунды 3–300, лимит 0–50")
    return int(m * 60), b, r


def _save_questions_upload(f, dest):
    tmp = dest + ".tmp"
    f.save(tmp)
    try:
        qs = parse_questions(tmp)
    except Exception as e:
        os.remove(tmp)
        raise ValueError(f"файл вопросов не принят: {e}")
    os.replace(tmp, dest)
    return qs


@app.get("/admin/api/tests")
@admin_required
def admin_tests():
    out = []
    for t in qa("SELECT * FROM tests ORDER BY id DESC"):
        rows = qa("SELECT id, status FROM sessions WHERE test_id=?", (t["id"],))
        qs = json.loads(t["questions_json"])
        out.append({"id": t["id"], "name": t["name"], "is_open": bool(t["is_open"]),
                    "created": datetime.fromtimestamp(t["created_at"]).strftime("%d.%m.%Y %H:%M"),
                    "link": url_for("register_page", ttoken=t["token"]), "total": len(rows),
                    "done": sum(1 for r in rows if r["status"] == "done"),
                    "online": sum(1 for r in rows if online(r["id"])),
                    "counts": {k: len(v) for k, v in qs.items()}})
    return jsonify(tests=out, base=public_base())


@app.post("/admin/api/tests")
@admin_required
def admin_create_test():
    form = request.form
    name = " ".join((form.get("name") or "").split())
    if not name:
        return jsonify(error="Укажите название теста"), 400
    try:
        s1, b, r = _parse_settings(form)
        tid = exe("INSERT INTO tests(name, token, created_at, questions_json, stage1_seconds, blitz_seconds, "
                  "reload_limit) VALUES(?,?,?,?,?,?,?)", (name[:200], secrets.token_urlsafe(7), now(), "{}", s1, b, r))
        dest = os.path.join(TEST_FILES, f"{tid}.xlsx")
        f = request.files.get("file")
        if f and f.filename:
            try:
                qs = _save_questions_upload(f, dest)
            except ValueError:
                exe("DELETE FROM tests WHERE id=?", (tid,))
                raise
        else:
            shutil.copy(DEFAULT_QUESTIONS, dest)
            qs = parse_questions(dest)
        exe("UPDATE tests SET questions_json=? WHERE id=?", (json.dumps(qs, ensure_ascii=False), tid))
    except ValueError as e:
        msg = str(e)
        return jsonify(error=msg[:1].upper() + msg[1:]), 400
    return jsonify(id=tid)


@app.get("/admin/api/test/<int:tid>")
@admin_required
def admin_test(tid):
    t = test_by_id(tid)
    sess = [tick(r["id"]) for r in qa("SELECT id FROM sessions WHERE test_id=? ORDER BY id", (tid,))]
    briefs = [session_brief(s) for s in sess]
    ids = [s["id"] for s in sess]
    feed = []
    if ids:
        marks = ",".join("?" * len(ids))
        for e in qa(f"SELECT e.*, s.fio FROM events e JOIN sessions s ON s.id=e.session_id WHERE e.session_id "
                    f"IN ({marks}) AND e.kind IN ('violation','manual','reload') ORDER BY e.id DESC LIMIT 50", ids):
            feed.append(dict(e))
    qs = json.loads(t["questions_json"])
    ready = {n: sum(1 for b in briefs if b["status"] == f"wait{n}") for n in (1, 2, 3)}
    running = {n: sum(1 for b in briefs if b["status"] == f"stage{n}") for n in (1, 2, 3)}
    return jsonify(test={"id": t["id"], "name": t["name"], "is_open": bool(t["is_open"]),
                         "link": url_for("register_page", ttoken=t["token"]),
                         "stage1_minutes": round(t["stage1_seconds"] / 60, 1), "blitz_seconds": t["blitz_seconds"],
                         "reload_limit": t["reload_limit"], "counts": {k: len(v) for k, v in qs.items()}},
                   sessions=briefs, feed=feed, ready=ready, running=running, ice=ICE_SERVERS, now=now(),
                   base=public_base())


@app.post("/admin/api/test/<int:tid>/action")
@admin_required
def admin_test_action(tid):
    t = test_by_id(tid)
    data = request.get_json(silent=True) or request.form
    act = data.get("action")
    if act == "start_all":
        n = int(data["stage"])
        started = 0
        for r in qa("SELECT id FROM sessions WHERE test_id=? AND status=?", (tid, f"wait{n}")):
            if start_stage(tick(r["id"]), n):
                started += 1
        return jsonify(ok=True, started=started)
    if act in ("open", "close"):
        exe("UPDATE tests SET is_open=? WHERE id=?", (1 if act == "open" else 0, tid))
        return jsonify(ok=True)
    if act == "settings":
        try:
            s1, b, r = _parse_settings(data)
        except ValueError as e:
            msg = str(e)
            return jsonify(error=msg[:1].upper() + msg[1:]), 400
        name = " ".join((data.get("name") or "").split())
        if name:
            exe("UPDATE tests SET name=? WHERE id=?", (name[:200], tid))
        exe("UPDATE tests SET stage1_seconds=?, blitz_seconds=?, reload_limit=? WHERE id=?", (s1, b, r, tid))
        return jsonify(ok=True)
    if act == "questions":
        f = request.files.get("file")
        if not f or not f.filename:
            return jsonify(error="Выберите файл .xlsx"), 400
        try:
            qs = _save_questions_upload(f, os.path.join(TEST_FILES, f"{tid}.xlsx"))
        except ValueError as e:
            msg = str(e)
            return jsonify(error=msg[:1].upper() + msg[1:]), 400
        exe("UPDATE tests SET questions_json=? WHERE id=?", (json.dumps(qs, ensure_ascii=False), tid))
        return jsonify(ok=True, counts={k: len(v) for k, v in qs.items()})
    if act == "delete":
        if q1("SELECT COUNT(*) n FROM sessions WHERE test_id=?", (tid,))["n"]:
            return jsonify(error="В тесте уже есть участники — его можно только закрыть"), 409
        exe("DELETE FROM tests WHERE id=?", (t["id"],))
        return jsonify(ok=True)
    abort(400)


@app.get("/admin/test/<int:tid>/questions.xlsx")
@admin_required
def admin_test_questions(tid):
    t = test_by_id(tid)
    path = os.path.join(TEST_FILES, f"{tid}.xlsx")
    if not os.path.exists(path):
        path = DEFAULT_QUESTIONS
    return send_file(path, as_attachment=True, download_name=f"voprosy_test_{t['id']}.xlsx")


@app.get("/admin/questions-template.xlsx")
@admin_required
def admin_template():
    return send_file(DEFAULT_QUESTIONS, as_attachment=True, download_name="shablon_voprosov.xlsx")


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
    elif act == "stage2":
        sc = data.get("score")
        if sc in ("", None):
            sc = None
        else:
            try:
                sc = float(str(sc).replace(",", "."))
                assert 0 <= sc <= 10
            except Exception:
                return jsonify(error="Балл за этап 2 — от 0 до 10"), 400
        exe("UPDATE sessions SET stage2_score=?, stage2_comment=? WHERE id=?",
            (sc, (data.get("comment") or "")[:2000], sid))
    elif act == "finish":
        exe("UPDATE sessions SET status='done', deadline=NULL, remaining=NULL, paused=0, finished_at=? WHERE id=?",
            (now(), sid))
        add_event(sid, "stage", "Проверяющий досрочно завершил тест", source="examiner",
                  comment=(data.get("comment") or "")[:500])
    elif act == "delete":
        exe("DELETE FROM answers WHERE session_id=?", (sid,))
        exe("DELETE FROM events WHERE session_id=?", (sid,))
        exe("DELETE FROM sessions WHERE id=?", (sid,))
        shutil.rmtree(os.path.join(SNAPS, str(sid)), ignore_errors=True)
        broadcast(sid, "examinee", {"type": "state"})
        broadcast(sid, "examiner", {"type": "update", "sid": sid})
        return jsonify(ok=True, test_id=s["test_id"])
    else:
        abort(400)
    notify(sid)
    return jsonify(admin_state(tick(sid)))


@app.get("/admin/snap/<int:sid>/<name>")
@admin_required
def admin_snap(sid, name):
    return send_from_directory(os.path.join(SNAPS, str(sid)), name)


def fmt_ts(ts):
    return datetime.fromtimestamp(ts).strftime("%d.%m.%Y %H:%M:%S") if ts else ""


@app.get("/admin/export.xlsx")
@admin_required
def admin_export():
    tid = request.args.get("test", type=int)
    wb = Workbook()
    head, fill = Font(bold=True, color="FFFFFF"), PatternFill("solid", fgColor="1F4E78")

    def sheet(ws, header, rows, widths):
        ws.append(header)
        for c in ws[1]:
            c.font, c.fill = head, fill
            c.alignment = Alignment(wrap_text=True, vertical="center")
        for r in rows:
            ws.append(r)
        for i, w in enumerate(widths):
            ws.column_dimensions[ws.cell(1, i + 1).column_letter].width = w
        for row in ws.iter_rows(min_row=2):
            for c in row:
                c.alignment = Alignment(wrap_text=True, vertical="top")
        ws.freeze_panes = "A2"
        ws.auto_filter.ref = ws.dimensions

    tests = {t["id"]: t["name"] for t in qa("SELECT id, name FROM tests")}
    if tid:
        ids = qa("SELECT id FROM sessions WHERE test_id=? ORDER BY id", (tid,))
    else:
        ids = qa("SELECT id FROM sessions ORDER BY id")
    rows, arows, erows = [], [], []
    for r in ids:
        s = tick(r["id"])
        tname = tests.get(s["test_id"], "")
        c1, t1 = score_stage(s, 1)
        c3, t3 = score_stage(s, 3)
        viol = q1("SELECT COUNT(*) n FROM events WHERE session_id=? AND kind IN ('violation','manual','reload')",
                  (s["id"],))["n"]
        rows.append([s["id"], tname, s["fio"], s["branch"], s["position"], fmt_ts(s["created_at"]),
                     STATUS_NAMES.get(s["status"]), c1, t1, s["stage2_score"], c3, t3,
                     c1 + c3 + (s["stage2_score"] or 0), viol, s["reload_count"], s["stage2_comment"] or ""])
        qs = json.loads(s["questions_json"])
        ans = {(a["stage"], a["qid"]): a for a in qa("SELECT * FROM answers WHERE session_id=?", (s["id"],))}
        for st in (1, 2, 3):
            for q in qs[str(st)]:
                a = ans.get((st, q["id"]))
                if st == 2:
                    v = json.loads(a["answer"]) if a and a["answer"] else {}
                    txt = "\n".join(f"{k}: {v.get(k, '')}" for k in ("Нарушения", "Действия", "Организация работ"))
                    arows.append([s["id"], s["fio"], st, q["id"], q["text"], txt, "", "",
                                  fmt_ts(a["ts"]) if a else ""])
                else:
                    given = a["answer"] if a else ""
                    arows.append([s["id"], s["fio"], st, q["id"], q["text"],
                                  f"{given}) {q['options'].get(given, '')}" if given else "нет ответа",
                                  f"{q['right']}) {q['options'][q['right']]}",
                                  "да" if a and a["correct"] else "нет", fmt_ts(a["ts"]) if a else ""])
        for e in qa("SELECT * FROM events WHERE session_id=? ORDER BY id", (s["id"],)):
            erows.append([s["id"], s["fio"], fmt_ts(e["ts"]),
                           {"violation": "Нарушение (авто)", "manual": "Нарушение (проверяющий)",
                            "reload": "Обновление страницы", "stage": "Ход теста", "info": "Информация"}
                           .get(e["kind"], e["kind"]), e["text"], e["comment"] or "",
                           "есть" if e["cam_file"] or e["screen_file"] else ""])
    ws = wb.active
    ws.title = "Результаты"
    sheet(ws, ["№", "Тест", "ФИО", "Филиал", "Должность", "Дата", "Статус", "Этап 1 (балл)", "Этап 1 (всего)",
               "Этап 2 (0–10)", "Этап 3 (балл)", "Этап 3 (всего)", "ИТОГО", "Нарушений", "Обновлений страницы",
               "Комментарий к этапу 2"], rows, [5, 26, 30, 18, 20, 16, 20, 10, 10, 10, 10, 10, 9, 11, 12, 40])
    sheet(wb.create_sheet("Ответы"), ["№", "ФИО", "Этап", "ID", "Вопрос", "Ответ", "Правильный ответ",
                                      "Верно", "Время"], arows, [6, 28, 6, 6, 50, 45, 35, 7, 18])
    sheet(wb.create_sheet("Журнал"), ["№", "ФИО", "Время", "Тип", "Событие", "Комментарий", "Снимок"],
          erows, [6, 28, 18, 22, 55, 35, 8])
    bio = io.BytesIO()
    wb.save(bio)
    bio.seek(0)
    prefix = f"test_{tid}_" if tid else ""
    return send_file(bio, as_attachment=True, download_name=f"rezultaty_{prefix}{datetime.now():%Y%m%d_%H%M}.xlsx")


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
            if s and s["status"] not in ("new", "setup", "done"):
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
