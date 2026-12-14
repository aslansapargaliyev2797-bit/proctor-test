"""Расчёт рейтинга: лига филиалов, личный зачёт, «Прорыв года».

Правила (согласованы):
- результат теста переводится в 0–100 очков (процент от максимума) и умножается на коэффициент теста;
  тесты с коэффициентом 0 в рейтинг не идут;
- засчитывается только первая попытка работника по каждому тесту (работник = ФИО + филиал);
- аннулированный результат даёт 0 очков;
- лига: по каждому тесту — средние очки сотрудников филиала; филиал допущен, если тест сдали
  не меньше 70% штата службы; очки филиала за год = сумма средних по тестам, где он допущен;
- личный зачёт: сумма очков за год;
- «Прорыв года»: какую часть пути до 100 человек прошёл с первого теста года до последнего
  (нужно минимум 2 теста, при снижении результата в номинацию не попадает).
"""
from collections import defaultdict
from datetime import datetime

COVERAGE = 0.7
EXCLUDED_BRANCHES = {"Другое"}


def person_key(fio, branch):
    f = " ".join((fio or "").lower().replace("ё", "е").split())
    return f + "|" + (branch or "")


def short_fio(fio):
    parts = (fio or "").split()
    if not parts:
        return ""
    return parts[0] + (" " + "".join(p[0].upper() + "." for p in parts[1:3]) if len(parts) > 1 else "")


def first_attempts(attempts, year):
    """attempts: [{test_id, fio, branch, ts, pct, coef, annulled, provisional}] — только завершённые.
    Возвращает первые попытки за указанный год."""
    first = {}
    for a in sorted(attempts, key=lambda x: x["ts"]):
        k = (a["test_id"], person_key(a["fio"], a["branch"]))
        if k not in first:
            first[k] = a
    out = []
    for a in first.values():
        if datetime.fromtimestamp(a["ts"]).year == year and a["coef"] > 0:
            a = dict(a)
            a["points"] = 0.0 if a["annulled"] else round(a["pct"] * a["coef"], 2)
            out.append(a)
    return out


def _league(firsts, staff, test_order):
    by_test_branch = defaultdict(list)
    for a in firsts:
        if a["branch"] in EXCLUDED_BRANCHES:
            continue
        by_test_branch[(a["test_id"], a["branch"])].append(a)
    branches = {b for (_, b) in by_test_branch} | {b for b, n in staff.items() if n}
    rows = []
    for b in branches:
        n_staff = staff.get(b) or 0
        score, admitted_tests, details = 0.0, 0, []
        for tid in test_order:
            group = by_test_branch.get((tid, b), [])
            if not group and not n_staff:
                continue
            avg = round(sum(x["points"] for x in group) / len(group), 2) if group else 0.0
            cov = (len(group) / n_staff) if n_staff else None
            ok = bool(group) and cov is not None and cov >= COVERAGE - 1e-9
            if ok:
                score += avg
                admitted_tests += 1
            details.append({"test_id": tid, "participants": len(group), "staff": n_staff,
                            "coverage": round(cov * 100) if cov is not None else None, "avg": avg, "admitted": ok})
        rows.append({"branch": b, "score": round(score, 2), "staff": n_staff, "admitted_tests": admitted_tests,
                     "tests": details, "participants": len({person_key(x["fio"], x["branch"]) for x in firsts
                                                            if x["branch"] == b})})
    rows.sort(key=lambda r: (r["admitted_tests"] == 0, -r["score"], r["branch"]))
    place = 0
    for r in rows:
        if r["admitted_tests"]:
            place += 1
            r["place"] = place
        else:
            r["place"] = None
    return rows


def _personal(firsts):
    people = defaultdict(list)
    for a in firsts:
        people[person_key(a["fio"], a["branch"])].append(a)
    rows = []
    for lst in people.values():
        lst.sort(key=lambda x: x["ts"])
        last = lst[-1]
        rows.append({"key": person_key(last["fio"], last["branch"]), "name": short_fio(last["fio"]),
                     "branch": last["branch"], "points": round(sum(x["points"] for x in lst), 2), "tests": len(lst),
                     "provisional": any(x["provisional"] for x in lst)})
    rows.sort(key=lambda r: (-r["points"], r["tests"], r["name"]))
    for i, r in enumerate(rows, start=1):
        r["place"] = i
    return rows


def _breakthrough(firsts):
    people = defaultdict(list)
    for a in firsts:
        if not a["annulled"]:
            people[person_key(a["fio"], a["branch"])].append(a)
    rows = []
    for k, lst in people.items():
        if len(lst) < 2:
            continue
        lst.sort(key=lambda x: x["ts"])
        a, b = lst[0]["pct"], lst[-1]["pct"]
        if b <= a or a >= 100:
            continue
        rows.append({"key": k, "name": short_fio(lst[-1]["fio"]), "branch": lst[-1]["branch"], "first": round(a, 1),
                     "last": round(b, 1), "gain": round((b - a) / (100 - a) * 100, 1), "delta": round(b - a, 1),
                     "tests": len(lst)})
    rows.sort(key=lambda r: (-r["gain"], -r["delta"], r["name"]))
    for i, r in enumerate(rows, start=1):
        r["place"] = i
    return rows


def compute(attempts, staff, tests, year):
    """tests: {test_id: {"name", "coef"}}. Возвращает всё для дашборда."""
    firsts = first_attempts(attempts, year)
    started = {}
    for a in firsts:
        started[a["test_id"]] = min(started.get(a["test_id"], a["ts"]), a["ts"])
    order = sorted(started, key=lambda t: started[t])
    league = _league(firsts, staff, order)
    personal = _personal(firsts)
    breakthrough = _breakthrough(firsts)
    # стрелки: места до последнего проведённого теста
    if len(order) > 1:
        last = order[-1]
        prev_f = [a for a in firsts if a["test_id"] != last]
        prev_league = {r["branch"]: r["place"] for r in _league(prev_f, staff, order[:-1])}
        prev_personal = {r["key"]: r["place"] for r in _personal(prev_f)}
        for r in league:
            p = prev_league.get(r["branch"])
            r["move"] = (p - r["place"]) if (p and r["place"]) else None
        for r in personal:
            p = prev_personal.get(r["key"])
            r["move"] = (p - r["place"]) if p else None
    test_list = [{"id": t, "name": tests.get(t, {}).get("name", "—"), "coef": tests.get(t, {}).get("coef", 1),
                  "date": datetime.fromtimestamp(started[t]).strftime("%d.%m.%Y")} for t in order]
    for r in league:
        for d in r["tests"]:
            d["name"] = tests.get(d["test_id"], {}).get("name", "—")
    return {"year": year, "coverage": int(COVERAGE * 100), "tests": test_list, "league": league,
            "personal": personal, "breakthrough": breakthrough}
