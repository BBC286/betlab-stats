"""BetLab Stats

Chaque matin :
1. récupère les matchs terminés de la veille (API-Football, plan gratuit) et complète l'historique
   des jours manquants (jusqu'à BACKFILL_DAYS jours en arrière) ;
2. récupère les matchs prévus aujourd'hui ;
3. calcule les stats (+0,5 / +1,5 / +2,5 / -3,5 / -4,5 / -5,5 / nuls / les deux marquent)
   par jour, par championnat et par équipe, les tendances 7 et 30 jours, le profil de chaque
   championnat, une estimation de probabilité pour les matchs du jour et des combinés proposés ;
4. écrit data.json, lu par la page index.html (GitHub Pages).

Les scores utilisés sont ceux à 90 minutes (hors prolongations).
Les probabilités sont des estimations statistiques, pas des certitudes : à comparer avec les cotes.
"""
import json, os, sys, glob, time, itertools, urllib.request, urllib.parse
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

API_KEY = os.environ.get("API_FOOTBALL_KEY", "")
TZ = "Europe/Paris"
DONE = {"FT", "AET", "PEN"}
BACKFILL_DAYS = 45          # profondeur d'historique visée (limitée par le plan gratuit)
MAX_CALLS = 90              # sécurité : le plan gratuit autorise ~100 requêtes / jour
TEAM_WINDOW = 60            # jours pris en compte pour les stats d'équipe
MARKETS = [  # clé, libellé, fonction(home, away) -> passé ?
    ("o05", "+0,5 but", lambda h, a: h + a >= 1),
    ("o15", "+1,5 but", lambda h, a: h + a >= 2),
    ("o25", "+2,5 buts", lambda h, a: h + a >= 3),
    ("u35", "−3,5 buts", lambda h, a: h + a <= 3),
    ("u45", "−4,5 buts", lambda h, a: h + a <= 4),
    ("u55", "−5,5 buts", lambda h, a: h + a <= 5),
    ("draw", "Nul", lambda h, a: h == a),
    ("btts", "Les deux marquent", lambda h, a: h > 0 and a > 0),
    ("x1", "1X (1 ou nul)", lambda h, a: h >= a),
    ("x2", "X2 (2 ou nul)", lambda h, a: a >= h),
]
PICK_MARKETS = ["o05", "o15", "u35", "u45", "u55", "x1", "x2"]  # marchés proposés en sélection
calls = 0


def api(day):
    global calls
    calls += 1
    url = f"https://v3.football.api-sports.io/fixtures?date={day}&timezone={urllib.parse.quote(TZ)}"
    req = urllib.request.Request(url, headers={"x-apisports-key": API_KEY})
    with urllib.request.urlopen(req, timeout=60) as r:
        res = json.load(r)
    err = res.get("errors")
    if err:
        raise RuntimeError(json.dumps(err, ensure_ascii=False))
    return res.get("response", [])


# Championnats prioritaires pour les événements (le plan gratuit limite le nombre de requêtes)
TOP_LEAGUES = [39, 140, 135, 78, 61, 2, 3, 848, 62, 94, 88, 144, 203, 40, 136, 79, 141, 179, 197, 207,
               218, 119, 103, 113, 106, 71, 128, 253, 262, 307, 41, 42, 63, 137, 80, 95, 89]
EVENTS_BUDGET = 75   # matchs analysés par jour pour les cartons rouges
RATE_PAUSE = 6.5     # le plan gratuit limite à ~10 requêtes par minute


def api_events(fid):
    """Événements (buts, cartons) d'un match, temps réglementaire uniquement."""
    global calls
    calls += 1
    time.sleep(RATE_PAUSE)
    url = f"https://v3.football.api-sports.io/fixtures/events?fixture={fid}"
    req = urllib.request.Request(url, headers={"x-apisports-key": API_KEY})
    with urllib.request.urlopen(req, timeout=60) as r:
        res = json.load(r)
    if res.get("errors"):
        raise RuntimeError(json.dumps(res["errors"], ensure_ascii=False))
    ev = []
    for e in res.get("response", []):
        t, d = e.get("type"), e.get("detail") or ""
        el = (e.get("time") or {}).get("elapsed")
        if el is None or el > 90:
            continue
        ex = (e.get("time") or {}).get("extra") or 0
        if t == "Goal" and "Missed" not in d:
            ev.append(["G", el, ex, (e.get("team") or {}).get("id"), d])
        elif t == "Card" and ("Red" in d or "Second Yellow" in d):
            ev.append(["R", el, ex, (e.get("team") or {}).get("id"), d])
    return ev


def add_events(ms):
    rank = {lid: i for i, lid in enumerate(TOP_LEAGUES)}
    order = sorted(ms, key=lambda m: rank.get(m["lid"], 999))
    done = 0
    for m in order:
        if done >= EVENTS_BUDGET or calls >= MAX_CALLS - 3:
            break
        try:
            m["ev"] = api_events(m["id"])
        except RuntimeError as e:
            print("Événements non récupérés :", e)
            break
        done += 1
    print(f"Événements récupérés pour {done} matchs.")


def slim(f):
    lg, t = f["league"], f["teams"]
    ft = f["score"]["fulltime"]
    return {"id": f["fixture"]["id"], "time": f["fixture"]["date"][11:16], "status": f["fixture"]["status"]["short"],
            "lid": lg["id"], "league": f'{lg["country"]} - {lg["name"]}',
            "hid": t["home"]["id"], "home": t["home"]["name"], "aid": t["away"]["id"], "away": t["away"]["name"],
            "h": ft.get("home"), "a": ft.get("away")}


def load_day(day):
    p = f"data/matches/{day}.json"
    if os.path.exists(p):
        with open(p, encoding="utf-8") as fh:
            return json.load(fh)
    return None


def save(path, obj):
    if os.path.dirname(path):
        os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(obj, fh, ensure_ascii=False, separators=(",", ":"))


def collect(today):
    """Télécharge les jours manquants (du plus récent au plus ancien) et les matchs du jour."""
    for i in range(1, BACKFILL_DAYS + 1):
        day = (today - timedelta(days=i)).strftime("%Y-%m-%d")
        if load_day(day) is not None and i > 1:
            continue
        if calls >= MAX_CALLS - 1:
            break
        try:
            ms = [slim(f) for f in api(day)]
        except RuntimeError as e:
            # le plan gratuit ne donne accès qu'aux dates proches (veille / jour / lendemain) :
            # l'historique se construit donc jour après jour
            if i == 1:
                raise
            print("Historique plus ancien non accessible :", e)
            break
        done = [m for m in ms if m["status"] in DONE and m["h"] is not None and m["a"] is not None]
        if i == 1:
            try:
                add_events(done)
            except Exception as e:
                print("Événements non récupérés :", e)
        save(f"data/matches/{day}.json", done)
    fx = [slim(f) for f in api(today.strftime("%Y-%m-%d"))]
    return [m for m in fx if m["status"] in {"NS", "TBD"}]


def rates(ms):
    n = len(ms)
    out = {"n": n, "goals": round(sum(m["h"] + m["a"] for m in ms) / n, 2) if n else 0}
    for k, _, fn in MARKETS:
        out[k] = round(sum(fn(m["h"], m["a"]) for m in ms) / n, 4) if n else None
    return out


def red_info(m):
    """Analyse d'un match avec carton rouge (premier rouge du match, temps réglementaire)."""
    ev = m.get("ev")
    if not ev:
        return None
    reds = sorted((e for e in ev if e[0] == "R"), key=lambda e: (e[1], e[2]))
    if not reds:
        return None
    r = reds[0]
    rt = (r[1], r[2])
    red_home = r[3] == m["hid"]
    goals = [e for e in ev if e[0] == "G"]
    before = [g for g in goals if (g[1], g[2]) <= rt]
    after = [g for g in goals if (g[1], g[2]) > rt]
    after_11 = sum(1 for g in after if "Own" not in g[4] and g[3] == (m["aid"] if red_home else m["hid"]))
    after_10 = sum(1 for g in after if "Own" not in g[4] and g[3] == (m["hid"] if red_home else m["aid"]))
    h11 = m["a"] if red_home else m["h"]   # buts de l'équipe à 11
    h10 = m["h"] if red_home else m["a"]   # buts de l'équipe réduite
    res = "win" if h11 > h10 else "draw" if h11 == h10 else "loss"
    bh = sum(1 for g in before if (g[3] == m["hid"]) != ("Own" in g[4]))
    ba = len(before) - bh
    return {"min": r[1], "side": "home" if red_home else "away", "res": res, "after": len(after),
            "after11": after_11, "after10": after_10, "score_at": f"{bh}-{ba}", "final": f'{m["h"]}-{m["a"]}',
            "game": f'{m["home"]} - {m["away"]}', "league": m["league"],
            "team10": m["home"] if red_home else m["away"]}


def red_stats(ms):
    with_ev = [m for m in ms if "ev" in m]
    infos = [x for x in (red_info(m) for m in with_ev) if x]
    n = len(infos)
    out = {"tracked": len(with_ev), "n": n}
    if not n:
        return out
    out.update(
        rate=round(n / len(with_ev), 4),
        win=round(sum(x["res"] == "win" for x in infos) / n, 4),
        draw=round(sum(x["res"] == "draw" for x in infos) / n, 4),
        loss=round(sum(x["res"] == "loss" for x in infos) / n, 4),
        avg_after=round(sum(x["after"] for x in infos) / n, 2),
        goal_after=round(sum(x["after"] >= 1 for x in infos) / n, 4),
        two_after=round(sum(x["after"] >= 2 for x in infos) / n, 4),
        scored11=round(sum(x["after11"] >= 1 for x in infos) / n, 4),
    )
    buckets = []
    for name, a, z in (("0-30e", 0, 30), ("31-60e", 31, 60), ("61-90e", 61, 90)):
        b = [x for x in infos if a <= x["min"] <= z]
        if b:
            buckets.append({"name": name, "n": len(b), "win": round(sum(x["res"] == "win" for x in b) / len(b), 4),
                            "avg_after": round(sum(x["after"] for x in b) / len(b), 2),
                            "goal_after": round(sum(x["after"] >= 1 for x in b) / len(b), 4)})
    out["buckets"] = buckets
    return out


def build(today, fixtures):
    days = {}
    for p in sorted(glob.glob("data/matches/*.json")):
        d = os.path.basename(p)[:-5]
        with open(p, encoding="utf-8") as fh:
            days[d] = json.load(fh)
    dates = sorted(days)
    allm = [dict(m, date=d) for d in dates for m in days[d]]

    def window(n):
        lim = (today - timedelta(days=n)).strftime("%Y-%m-%d")
        return [m for m in allm if m["date"] >= lim]

    def by_league(ms):
        g = {}
        for m in ms:
            g.setdefault(m["league"], []).append(m)
        return sorted(({"name": k, **rates(v)} for k, v in g.items()), key=lambda x: -x["n"])

    # 1. Journées
    daily = {d: {"total": rates(days[d]), "leagues": by_league(days[d]), "red": red_stats(days[d]),
                 "red_list": sorted((x for x in (red_info(m) for m in days[d]) if x), key=lambda x: x["min"])}
             for d in dates}

    # 2. Tendances
    w7, w30 = window(7), window(30)
    trends = {"d7": rates(w7), "d30": rates(w30), "all": rates(allm),
              "red7": red_stats(w7), "red30": red_stats(w30), "red_all": red_stats(allm),
              "series": [{"date": d, **{k: daily[d]["total"][k] for k, _, _ in MARKETS}, "n": daily[d]["total"]["n"]} for d in dates[-30:]]}

    # 3. Profils des championnats (30 jours, au moins 12 matchs)
    profiles = []
    for L in by_league(w30):
        if L["n"] < 12:
            continue
        tips = []
        if L["goals"] >= 3.0 and L["o15"] >= 0.82:
            tips.append("Profil offensif : +1,5 but souvent solide")
        if L["goals"] <= 2.4 and L["u35"] >= 0.80:
            tips.append("Profil fermé : −3,5 / −4,5 buts à privilégier")
        if L["u45"] >= 0.95:
            tips.append("−4,5 buts passe très souvent")
        if L["draw"] >= 0.32:
            tips.append("Beaucoup de nuls : éviter les victoires sèches")
        if L["x1"] >= 0.80:
            tips.append("L'équipe à domicile perd rarement (1X)")
        if not tips:
            tips.append("Profil moyen, pas de tendance marquée")
        profiles.append({**L, "tips": tips})

    # 4. Stats d'équipes (domicile / extérieur) sur TEAM_WINDOW jours
    wt = window(TEAM_WINDOW)
    home, away = {}, {}
    for m in wt:
        home.setdefault(m["hid"], []).append(m)
        away.setdefault(m["aid"], []).append(m)
    league30 = {L["name"]: L for L in by_league(wt)}
    glob_r = rates(wt)

    def est(k, hm, am, lg):
        """Probabilité estimée : moyenne des taux domicile/extérieur, lissée vers le championnat."""
        fn = dict((kk, f) for kk, _, f in MARKETS)[k]
        prior = (lg or glob_r).get(k) or glob_r.get(k) or 0.5
        w = 6  # poids du championnat (en nombre de matchs fictifs)
        ph = (sum(fn(m["h"], m["a"]) for m in hm) + w * prior) / (len(hm) + w)
        pa = (sum(fn(m["h"], m["a"]) for m in am) + w * prior) / (len(am) + w)
        return (ph + pa) / 2

    teams = []
    for tid, hm in home.items():
        am = away.get(tid, [])
        ms = hm + am
        if len(ms) < 4:
            continue
        name = hm[0]["home"]
        teams.append({"name": name, "league": hm[0]["league"], **rates(ms)})
    teams.sort(key=lambda x: -x["n"])

    # 5. Matchs du jour : probabilités estimées
    picks = []
    games = []
    for f in fixtures:
        hm, am = home.get(f["hid"], []), away.get(f["aid"], [])
        if len(hm) < 3 or len(am) < 3:
            continue
        lg = league30.get(f["league"])
        probs = {k: round(est(k, hm, am, lg), 4) for k in PICK_MARKETS}
        g = {"id": f["id"], "time": f["time"], "league": f["league"], "home": f["home"], "away": f["away"],
             "nh": len(hm), "na": len(am), "p": probs}
        games.append(g)
        for k in PICK_MARKETS:
            p = probs[k]
            if 0.70 <= p <= 0.97:
                picks.append({"gid": f["id"], "market": k, "p": p, "fair": round(1 / p, 3)})
    label = {k: l for k, l, _ in MARKETS}
    # garder la meilleure sélection par match, puis les plus solides
    best = {}
    for pk in sorted(picks, key=lambda x: -x["p"]):
        best.setdefault(pk["gid"], []).append(pk)
    gmap = {g["id"]: g for g in games}
    top = sorted((v[0] for v in best.values()), key=lambda x: -x["p"])[:40]
    for pk in top:
        g = gmap[pk["gid"]]
        pk.update(label=label[pk["market"]], game=f'{g["home"]} - {g["away"]}', league=g["league"], time=g["time"])

    # 6. Combinés proposés : 2 ou 3 sélections de matchs différents, cote juste combinée entre 1,45 et 1,60
    #    (la cote réelle du bookmaker est plus basse que la cote juste : ~1,40 visé)
    pool = [p for p in top if p["fair"] >= 1.06][:25]
    combos = []
    for r in (2, 3):
        for c in itertools.combinations(pool, r):
            fair = 1.0
            prob = 1.0
            for p in c:
                fair *= p["fair"]
                prob *= p["p"]
            if 1.45 <= fair <= 1.60:
                combos.append({"legs": [{k: p[k] for k in ("game", "league", "time", "label", "p", "fair")} for p in c],
                               "p": round(prob, 4), "fair": round(fair, 3)})
    combos.sort(key=lambda x: (-x["p"], len(x["legs"])))
    seen, final = set(), []
    for c in combos:  # éviter de réutiliser la même sélection dans tous les combinés
        key = tuple(l["game"] for l in c["legs"])
        if any(k in seen for k in key):
            continue
        final.append(c)
        seen.update(key)
        if len(final) >= 6:
            break

    return {"updated": datetime.now(ZoneInfo(TZ)).strftime("%d/%m/%Y %H:%M"), "today": today.strftime("%Y-%m-%d"),
            "markets": [[k, l] for k, l, _ in MARKETS], "dates": dates, "daily": daily, "trends": trends,
            "profiles": profiles, "teams": teams[:400], "picks": top, "combos": final,
            "fixtures_count": len(fixtures), "error": None}


def main():
    today = datetime.now(ZoneInfo(TZ)).date()
    try:
        fixtures = collect(today)
        save("data/fixtures/today.json", fixtures)
    except Exception as e:  # on publie quand même ce qu'on a, avec le message d'erreur
        print("Erreur API :", e)
        fixtures = []
        if os.path.exists("data/fixtures/today.json"):
            with open("data/fixtures/today.json", encoding="utf-8") as fh:
                fixtures = json.load(fh)
        out = build(today, fixtures)
        out["error"] = f"Erreur de l'API : {e}"
        save("data.json", out)
        sys.exit(1)
    out = build(today, fixtures)
    save("data.json", out)
    print(f"OK : {len(out['dates'])} jours d'historique, {out['fixtures_count']} matchs aujourd'hui, {calls} requêtes API.")


if __name__ == "__main__":
    main()
