"""Picks: props de tus casas con cuota 1,50-3,00 que según las estadísticas del jugador salen más de lo que dice la casa."""

import math
from collections import defaultdict
from collections.abc import Collection
from datetime import UTC, datetime, timedelta
from statistics import NormalDist, fmean as mean

from sqlalchemy import select
from sqlalchemy.orm import Session

from bet321.analysis import insights
from bet321.analysis.reasons import reasons
from bet321.analysis.value import SPANISH_BOOKS
from bet321.collectors import odds
from bet321.injuries_api import list_injuries
from bet321.models import Game, PickLog, Player, PlayerGameStats, Team, ValueLog
from bet321.notify.card import stat_value
from bet321.odds_api import FOOTBALL_PROP_STATS, PROP_STATS, _upcoming_markets
from bet321.players_api import _season, player_games

MIN_PRICE, MAX_PRICE = 1.50, 3.00  # 1,50 desde el 30/11: se eligen por ventaja, así que las muy bajas solo salen si son muy claras; el usuario: algo de riesgo para que pague, pero que salga a menudo
MIN_GAMES = 10
MIN_PROB = 0.58
MIN_EDGE = 0.08  # puntos de probabilidad por encima de la casa
MIN_L5, MIN_L20 = 0.6, 0.55
# 01/12: con la probabilidad prudente (la del mercado + 1/4 de nuestra diferencia, la misma del stake) la apuesta
# tiene que seguir dando al menos un +2 %: las estadísticas solas sobreestimaban (70 % esperado, 58 % real)
MIN_PRUDENT_EV = 0.04  # +4 % desde el 01/12 (antes +2 %): pasan menos y queda sitio para los de la tarde
# si las estadísticas superan por mucho a la probabilidad justa del mercado (consenso sin margen), el mercado
# suele saber algo (bajas, descansos): en equipos se descarta; en props se avisa como razón en contra
# 03/12, con 53 picks: CLV −3 % en Winamax, Betway y Bet365 y +5 % en LeoVegas: más ventaja donde perdemos al cierre
BOOK_MIN_EV = {"LeoVegas": 0.03, "Winamax": 0.05}
# 07/12, simulación con 28.305 casos (56 partidos, cuotas 3 h y 10 h antes): la regla de ventaja perdía un 10 %; la
# ventaja del modelo no ordenaba nada y en cuotas de 2,50-3,00 se perdía un 27 %. Lo que ganó (+13 %, en las dos
# mitades de la semana y a las dos horas): racha sólida pero no perfecta (4 de 5 y 14 de 20), cuota 1,50-2,30 y solo
# puntos, rebotes, asistencias y PRA. 5 de 5 pierde: las casas ya han subido esa racha de precio
PROP_MARKETS = ("player_points", "player_rebounds", "player_assists", "player_points_rebounds_assists")
PROP_MAX_PRICE = 2.30
# 15/12: props publicados desde 1,70 (simulación de 67 partidos: con 1,50 y tope de 10 por noche, −3,6 u; con 1,70 y
# tope de 15, +9,3 u y positivo en las dos mitades). El estudio secreto sigue desde 1,50 para seguir comparando
PROP_MIN_PRICE, STUDY_PROP_MIN_PRICE = 1.70, MIN_PRICE
PROP_L5, PROP_L20 = 0.8, 0.7  # L5 de 0,8 a 1 (sin llegar): 4 de 5
# 22/12, con lo guardado a su cuota real del 12 al 21/12: la racha salía sobre todo en jugadores con el papel cambiado
# (los 5 "menos de" de Coby White, perdidos). Las 20 últimas tienen que cumplir también con los minutos de ahora.
# Además, un "menos de" no salía si faltaban compañeros que suman esta parte o más de la media del jugador en ese stat.
# Quitado de lo publicado esa misma noche: solo dejaba pasar 13 de 111 "menos de" y los que quitaba quedaban en 0 (12 al
# 21/12: publicados 54 y −0,1 u solo con minutos, 28 y −1,7 u con las dos; secretos 101 y +5,8 u, 39 y +5,5 u). Sigue en
# secreto en la versión "bajas", para comparar
MAX_MISSING = 0.25
# 24/12 (Edgecombe, "menos de 15,5" sin LeBron ni Embiid): en vez de ese corte, la proyección de hoy (minutos, rival y
# bajas) tiene que dar también esta ventaja a la cuota. Con 1.049 apuestas secretas de racha ≥ 0,7 (13 al 23/12), las bajas
# añaden acierto a la cuota (t = 3,1; en los "menos de" y en los "más de"). Quita 2 de cada 10 picks, no la mitad: +18,2 u
# (135) frente a +15,5 u (167). Ojo: los que quita no perdieron en esos días (44, +4,2 u); la de antes sigue en "minutos"
# 28/12 (OKC sin Shai: Topić, VIP, "menos de 9,5" y metió 20; Stirtz, "menos de 19,5" e hizo 32): sin "menos de" si falta la
# estrella. Del 13 al 26/12, con la cuota apuntada: 271 "menos de" así, 45 % y −45 u; de la receta, 32 y −0,3 u, así que
# quitarlos no cuesta nada. La versión secreta "receta" los sigue apuntando para comparar
# El usuario: las bajas no solo pesan en los puntos. Medido igual: en asistencias, sin uno que reparte 4 o más, 46 "menos de"
# con el 41 % y −9 u. En rebotes no se nota (sin uno de 8 o más, 28 y −0,2 u): solo cuenta la estrella de puntos
STAR_PTS, STAR_AST, STAR_SHARE = 20, 4, 1.0
RULE_ROI = 0.10  # lo que ganó la regla en la simulación (+13 %), algo rebajado: fija la cuota mínima del pick
# casas que se descargan cada 5 min: su cuota es la de ahora; si pagan casi lo mismo que la mejor, mandan ellas
FRESH_BOOKS, FRESH_MARGIN = ("Winamax", "LeoVegas", "Paf", "Kirolbet"), 0.97
TEAM_MAX_GAP, PROP_WARN_GAP = 0.15, 0.20  # la racha tiene que seguir viva y no ser solo de 5 partidos
WITHIN = timedelta(hours=36)
STALE = timedelta(days=21)  # sin jugar en 3 semanas: lesión larga o traspaso que no sabemos
SKIP_STATUS = ("Out", "Doubtful")
BUCKET = 10  # "las 10 defensas que más/menos conceden"


def prefer_fresh(side: dict) -> dict:
    """El lado con `best` cambiado a una casa de cada minuto si paga al menos el 97 % de la mejor cuota."""
    best = side["best"]
    fresh = next((x for x in side["prices"] if x["bookmaker"] in FRESH_BOOKS), None)  # prices va de mayor a menor
    if best and fresh and best["bookmaker"] not in FRESH_BOOKS and fresh["price"] >= best["price"] * FRESH_MARGIN:
        return {**side, "best": fresh}
    return side


def min_ev(bookmaker: str) -> float:
    return BOOK_MIN_EV.get(bookmaker, MIN_PRUDENT_EV)


# 07/12: si Pinnacle tiene el mercado, la casa debe pagar al menos un 3 % más que su cuota justa. Exigir Pinnacle
# siempre dejaba 0 picks: casi nunca da props cuando se mandan (1 de 79 picks la tenía)
SHARP_MIN_EV = 0.03


def beats_sharp(price: float, sharp_prob: float | None) -> bool:
    """La casa paga al menos un 3 % más que la cuota justa de Pinnacle (sin Pinnacle en ese mercado: pasa)."""
    return sharp_prob is None or price * sharp_prob >= 1 + SHARP_MIN_EV


def _alternatives(side: dict, prob: float) -> list[dict]:
    """Otras casas españolas para el mismo pick, por si en la mejor no hay saldo: cuota en rango y ventaja clara."""
    return [{"bookmaker": p["bookmaker"], "price": p["price"]} for p in side.get("prices", [])
            if p["bookmaker"] != side["best"]["bookmaker"] and p["bookmaker"] in SPANISH_BOOKS
            and MIN_PRICE <= p["price"] <= MAX_PRICE and prob - 1 / p["price"] >= MIN_EDGE / 2][:3]  # fmt: skip


def _books(side: dict) -> list[dict]:
    """Esta apuesta en cada casa española, para que la web use la cuota de las casas de cada persona."""
    return [{"bookmaker": p["bookmaker"], "price": p["price"]} for p in side.get("prices", []) if p["bookmaker"] in SPANISH_BOOKS]


def season_rows(session: Session, sport: str, season: str) -> list:
    """Estadísticas de la temporada, una sola vez por deporte: Neon gratis solo deja 5 GB de descarga al mes (02/12)."""
    rows = session.execute(
        select(PlayerGameStats.stats, PlayerGameStats.team_id, Game.id, Game.home_team_id, Game.away_team_id, Game.start_time,
               Game.league)
        .join(Game, Game.id == PlayerGameStats.game_id)
        .where(Game.sport == sport, Game.home_score.is_not(None), Game.start_time >= datetime(int(season[:4]), 7, 1))
    )  # fmt: skip
    return [r for r in rows if _season(sport, r.start_time.date()) == season]


def defense(rows: list, stat: str, league: str | None = None) -> dict[int, float]:
    """Equipo -> media por partido de `stat` que conceden sus rivales (filas de `season_rows`), solo de `league` si se da."""
    per_game = defaultdict(float)  # (partido, equipo que concede) -> total
    for stats, team_id, game_id, home, away, _, game_league in rows:
        if league and game_league != league:
            continue
        conceding = away if team_id == home else home
        per_game[(game_id, conceding)] += stat_value(stats, stat)
    totals = defaultdict(list)
    for (_, team), value in per_game.items():
        totals[team].append(value)
    return {team: sum(v) / len(v) for team, v in totals.items() if len(v) >= 5}


def _ranks(allowed: dict[int, float]) -> dict[int, int]:
    """1 = la defensa que más concede (la mejor para un over)."""
    return {team: i + 1 for i, (team, _) in enumerate(sorted(allowed.items(), key=lambda t: -t[1]))}


def _minutes_ratio(games: list[dict]) -> float | None:
    """Factor de ajuste si los minutos recientes (L5) cambian >= 12 % respecto a L20."""
    m5 = [g["minutes"] for g in games[:5] if g.get("minutes") and g["minutes"] > 0]
    m20 = [g["minutes"] for g in games[:20] if g.get("minutes") and g["minutes"] > 0]
    if len(m5) < 5 or len(m20) < 10:
        return None
    avg5, avg20 = sum(m5) / len(m5), sum(m20) / len(m20)
    if avg20 < 10:
        return None
    ratio = avg5 / avg20
    if abs(ratio - 1.0) < 0.12:
        return None
    return max(0.75, min(1.30, ratio))


def _rate_at_current_minutes(games: list[dict], stat: str, side: str, line: float) -> float | None:
    """Acierto en los últimos 20 si en cada uno hubiera jugado los minutos de sus 5 últimos. None sin minutos."""
    mins = [g["minutes"] for g in games[:5] if g.get("minutes")]
    if not mins:
        return None
    scaled = [stat_value(g["stats"], stat) * max(0.6, min(1.8, mean(mins) / g["minutes"]))
              for g in games[:20] if (g.get("minutes") or 0) >= 5]  # fmt: skip
    return mean(insights.hits(scaled, side, line)) if scaled else None


def _box_scores(session: Session, team_id: int) -> list[dict[int, dict]]:
    """{jugador: stats} de los últimos 45 partidos del equipo, el más nuevo primero (solo quien jugó)."""
    recent = list(session.scalars(
        select(Game.id).where(Game.home_score.is_not(None), (Game.home_team_id == team_id) | (Game.away_team_id == team_id))
        .order_by(Game.start_time.desc()).limit(45)))  # fmt: skip
    boxes = {gid: {} for gid in recent}
    for gid, pid, stats in session.execute(
        select(PlayerGameStats.game_id, PlayerGameStats.player_id, PlayerGameStats.stats)
        .where(PlayerGameStats.game_id.in_(recent), PlayerGameStats.team_id == team_id, PlayerGameStats.minutes > 0)):  # fmt: skip
        boxes[gid][pid] = stats
    return [b for b in boxes.values() if b]


def missing_mates(boxes: list[dict[int, dict]], player_id: int, stat: str, out: Collection[int]) -> dict[int, float]:
    """Compañero -> lo que deja libre hoy, en partes de la media del jugador (0,25 = un cuarto).

    Cada compañero cuenta según en cuántos de los últimos 20 partidos del jugador estuvo: si ya faltaba en todos, su
    ausencia ya está en las rachas. Los que han vuelto restan. Falta hoy quien está de baja o no jugó el último partido."""
    mine = [b for b in boxes if player_id in b][:20]
    if not mine:
        return {}
    key = "pts" if stat == "pra" else stat
    today, mates = boxes[0].keys() - set(out), defaultdict(list)
    for box in mine:
        for pid, stats in box.items():
            if pid != player_id:
                mates[pid].append(stat_value(stats, key))
    own = max(mean(stat_value(b[player_id], stat) for b in mine), 1)
    return {pid: mean(values) * (len(values) / len(mine) - (pid in today)) / own for pid, values in mates.items() if len(values) >= 3}


def missing_share(boxes: list[dict[int, dict]], player_id: int, stat: str, out: Collection[int]) -> float:
    """Lo que dejan libre entre todos los compañeros que hoy faltan (menos lo que se llevan los que han vuelto)."""
    return sum(missing_mates(boxes, player_id, stat, out).values())


def star_out(boxes: list[dict[int, dict]], free: dict[int, float], out: Collection[int], stat: str) -> int | None:
    """La estrella de su equipo que falta hoy (jugó 3 de los 5 últimos y mete STAR_PTS; en asistencias, también quien reparte
    STAR_AST) si las bajas dejan libre más de lo que hace el propio jugador de media. free: `missing_mates`."""
    if sum(free.values()) < STAR_SHARE:
        return None

    def usual(p: int, key: str) -> float:
        return mean(stat_value(b[p], key) for b in boxes[:20] if p in b)

    stars = [p for p in set(free) & set(out) if sum(p in b for b in boxes[:5]) >= 3
             and (usual(p, "pts") >= STAR_PTS or stat == "ast" and usual(p, "ast") >= STAR_AST)]  # fmt: skip
    return max(stars, key=lambda p: usual(p, "pts"), default=None)


def stars_missing(session: Session, logs: list[PickLog]) -> dict[int, tuple[str, str]]:
    """Id del pick -> (estrella que falta, su estado) en los "menos de" ya enviados que hoy no se publicarían por eso."""
    logs = [lg for lg in logs if lg.sport == "nba" and lg.side == "under" and lg.player_id and lg.stat]
    if not logs:
        return {}
    out = {i["player"]["id"]: (i["player"]["name"], i["status"]) for i in list_injuries(session, "nba") if i["status"] in SKIP_STATUS}
    teams = dict(session.execute(select(Player.id, Player.team_id).where(Player.id.in_([lg.player_id for lg in logs]))).all())
    boxes = {t: _box_scores(session, t) for t in set(teams.values()) if t}
    found = {}
    for lg in logs:
        if (team := boxes.get(teams.get(lg.player_id))) and (
                star := star_out(team, missing_mates(team, lg.player_id, lg.stat, out), out, lg.stat)):  # fmt: skip
            found[lg.id] = out[star]
    return found


def role_reasons(a: dict, mates: list[str]) -> tuple[list[str], list[str]]:
    """(a favor, en contra) de lo que se espera hoy del jugador. mates: los compañeros de baja que más hueco le dejan."""
    pros, cons, over = [], [], a["side"] == "over"
    if mates:
        who = " y ".join(mates)
        (pros if over else cons).append(f"Hoy {'falta' if len(mates) == 1 else 'faltan'} {who}: le toca hacer más.")
    text = (f"Contando minutos, rival y bajas, hoy esperamos {insights._num(round(a['expected'], 1))} "
            f"{insights.STAT_ES[a['stat']]}.")  # fmt: skip
    if a["proj_prob"] * a["price"] >= 1 + RULE_ROI:
        pros.append(text)
    else:
        cons.append(f"{text} Va muy justo para esta cuota.")
    return pros, cons


# 22/12: lo que se espera que haga hoy un jugador, no lo que suele hacer. Pesos ajustados con 27.000 partidos de jugador
# (error un 4-7 % menor que la media de 20 en partidos no vistos): su media, si juega más o menos minutos que antes, lo
# que concede el rival y lo que dejan libre las bajas. En casa/fuera, rival concreto (H2H), días de descanso y rachas no
# añadían nada a la cuota. Varianza = media × factor de cada stat
PROJ_BASE, PROJ_MINUTES, PROJ_RIVAL, PROJ_MISSING = 0.96, 0.55, 0.8, 0.08
PROJ_SPREAD = {"pts": 3.0, "reb": 1.45, "ast": 1.3, "pra": 3.2}


def expected(games: list[dict], stat: str, allowed: dict[int, float], opp_id: int, missing: float) -> float:
    """Media que se espera hoy del jugador. missing: `missing_share` con las bajas de hoy."""
    base, mins = mean(stat_value(g["stats"], stat) for g in games[:20]), [g.get("minutes") or 0 for g in games[:20]]
    role = max(0.6, min(1.8, mean(mins[:5]) / max(mean(mins), 5))) - 1 if any(mins) else 0
    rival = allowed[opp_id] / mean(allowed.values()) - 1 if opp_id in allowed else 0
    return base * (PROJ_BASE + PROJ_MINUTES * role + PROJ_RIVAL * rival + PROJ_MISSING * max(-3, min(3, missing)))


def side_prob(expected_value: float, stat: str, side: str, line: float) -> float:
    """Probabilidad de ese lado de la línea si de media se espera `expected_value`."""
    mu = max(expected_value, 0.3)
    under = NormalDist(mu, (PROJ_SPREAD[stat] * mu) ** 0.5).cdf(line)
    return under if side == "under" else 1 - under


def analyze(game: dict, market: dict, side: dict, games: list[dict], team_id: int | None, stat: str, season: str,
            allowed: dict[int, float], absent: list[dict] | None = None) -> dict | None:
    """Análisis completo de un lado de una prop, sin filtros de pick (la web enseña todas).

    None solo si no hay cuota española, rival conocido o al menos 5 partidos.
    games: del jugador, del más nuevo al más antiguo (como player_games); team_id: su equipo.
    """
    best = side["best"]
    if not best or len(games) < 5:
        return None
    if team_id not in (game["home"]["id"], game["away"]["id"]):  # traspasado o sin equipo: no sabemos el rival
        return None
    home_next = game["home"]["id"] == team_id
    opp_id = game["away"]["id"] if home_next else game["home"]["id"]
    opp_name = (game["away"] if home_next else game["home"])["name"]
    value = lambda gs: [stat_value(g["stats"], stat) for g in gs]  # noqa: E731
    line, way = market["line"], side["side"]
    this_season = [g for g in games if g["season"] == season]
    splits = {
        "L5": value(games[:5]), "L10": value(games[:10]), "L20": value(games[:20]),
        "Temporada": value(this_season),
        "H2H": value([g for g in games if g["opponent"]["id"] == opp_id][:10]),
        "venue": value([g for g in games if g["home"] == home_next][:10]),
    }  # fmt: skip
    contexts = {"venue": " en casa" if home_next else " fuera de casa", "H2H": f" contra {opp_name}"}
    mate = next((m for m in absent or [] if m["id"] != market["player"]["id"]), None)
    if mate:  # el compañero que más juega de los que hoy están de baja
        since = mate["first"]
        splits["Sin"] = value([g for g in this_season
                               if g["game_id"] not in mate["played"] and datetime.fromisoformat(g["date"]) >= since])
        contexts["Sin"] = f" sin {mate['name']}"
    ranks, opponent = _ranks(allowed), None
    stat_es = insights.STAT_ES.get(stat, stat)
    if opp_id in ranks:
        rank, total = ranks[opp_id], len(ranks)
        opponent = {"name": opp_name, "rank": rank, "of": total, "allowed": allowed[opp_id]}
        if rank <= BUCKET or rank > total - BUCKET:
            most = rank <= BUCKET
            similar = {t for t, r in ranks.items() if (r <= BUCKET if most else r > total - BUCKET)}
            splits["defense"] = value([g for g in games if g["opponent"]["id"] in similar][:10])
            contexts["defense"] = f" contra las {BUCKET} defensas que {'más' if most else 'menos'} {stat_es} conceden"
    keys = ["L5", "L10", "L20", "H2H", "Temporada"] + (["Sin"] if len(splits.get("Sin", [])) >= 2 else [])
    rates = {k: insights.rate(insights.hits(splits[k], way, line)) for k in keys}
    implied = 1 / best["price"]
    prob_rates = rates
    if ratio := _minutes_ratio(games):
        prob_rates = dict(rates)
        for k in ("L20", "Temporada"):
            if splits[k]:
                prob_rates[k] = insights.rate(insights.hits([v * ratio for v in splits[k]], way, line))
    prob = insights.probability(prob_rates, implied, len(games))
    avg, med = insights.summary(splits["L10"])
    market_prob = side.get("sharp_prob") or side.get("fair_prob")  # Pinnacle si está: la mejor cuota justa
    pros, cons = reasons(
        stat_es=stat_es, side=way, line=line, splits=splits, rates=rates, minutes=[g.get("minutes") for g in games],
        opponent=opponent, mate=mate and mate["name"], venue=contexts["venue"], sport=game["sport"],
        last_game=datetime.fromisoformat(games[0]["date"]), start=datetime.fromisoformat(game["start_time"]),
        n_games=len(games),
    )  # fmt: skip
    if market_prob and prob - market_prob > PROP_WARN_GAP:
        cons = [f"Las casas le dan un {market_prob:.0%}: puede que sepan algo (bajas, minutos, rotaciones)."] + cons[:2]
    return {
        "game": game, "market": market["market"], "player": market["player"], "line": line, "side": way,
        "pros": pros, "cons": cons, "market_prob": market_prob, "sharp_prob": side.get("sharp_prob"),
        "bet_side": way, "bet_line": line, "alternatives": _alternatives(side, prob), "books": _books(side),
        "label": side["label"], "bookmaker": best["bookmaker"], "price": best["price"],
        "implied": implied, "prob": prob, "edge": prob - implied,
        "rates": [[f"Sin {mate['name'].split()[-1]}" if k == "Sin" else k, *rates[k]] for k in keys],
        "now20": _rate_at_current_minutes(games, stat, way, line) if game["sport"] == "nba" else None,
        "absent": mate and mate["name"],
        "average": avg, "median": med, "stat": stat, "opponent": opponent,
        "insights": insights.build(stat, way, line, shown := {k: v for k, v in splits.items() if k not in ("L5", "L20", "Temporada")}, contexts),
        "cards": insights.cards(stat, way, line, shown, contexts),
        "games": games, "strip": insights.hits(splits["L10"], way, line),
    }  # fmt: skip


def prudent_ev(prob: float, price: float, market_prob: float | None) -> float:
    from bet321.tracking import conservative_prob  # perezoso: tracking importa módulos que importan este

    return conservative_prob({"prob": prob, "price": price, "market_prob": market_prob}) * price - 1


def _pct(a: dict) -> dict[str, float]:
    return {k: h / n if n else 0 for k, h, n in a.get("rates", [])}


# 10/12, con 7 picks: los de Kirolbet, CLV medio −10,9 % (1 de 7 batió al cierre). Kirolbet saca las props la tarde
# antes y, sola, su cuota parece buena; luego las demás salen más altas. Con otra casa en la misma línea, ya hay mercado.
PROP_MIN_BOOKS = 2


def is_streak(a: dict, n_games: int, min_price: float | None = None) -> bool:
    """Props: solo NBA (las de fútbol perdían en la simulación) con la regla de racha sólida del 07/12 y EV > 0."""
    pct = _pct(a)
    return (a["game"]["sport"] == "nba" and a["market"] in PROP_MARKETS and (min_price or PROP_MIN_PRICE) <= a["price"] <= PROP_MAX_PRICE
            and n_games >= MIN_GAMES and PROP_L5 <= pct["L5"] < 1 and pct["L20"] >= PROP_L20
            and a["prob"] * a["price"] > 1
            and len(a.get("books", [])) >= PROP_MIN_BOOKS and beats_sharp(a["price"], a.get("sharp_prob")))  # fmt: skip


def keeps_minutes(a: dict, n_games: int) -> bool:
    """La racha sólida, si además se sostiene con los minutos que juega ahora (22/12)."""
    return is_streak(a, n_games) and (a.get("now20") is None or a["now20"] >= PROP_L20)


def is_projected(a: dict, n_games: int) -> bool:
    """La publicada del 24 al 27/12: y si lo que se espera hoy del jugador (minutos, rival y bajas) confirma la ventaja."""
    return keeps_minutes(a, n_games) and (a.get("proj_prob") is None or a["proj_prob"] * a["price"] >= 1 + RULE_ROI)


def is_pick(a: dict, n_games: int) -> bool:
    """La receta (27/12): "menos de" que cumple 8 de sus 10 últimos con los minutos estables, desde 12 h antes. Ver RECIPE_L10.
    Desde el 28/12, sin una estrella de su equipo de baja (ver STAR_PTS)."""
    return a["side"] == "under" and _recipe(a, n_games) and not a.get("star_out")


def _recipe(a: dict, n_games: int) -> bool:
    """La receta sin mirar el lado: con "más de" es la versión secreta "masde"."""
    return (a["game"]["sport"] == "nba" and a["market"] in PROP_MARKETS and n_games >= MIN_GAMES
            and RECIPE_MIN_PRICE <= a["price"] <= RECIPE_MAX_PRICE and _pct(a).get("L10", 0) >= RECIPE_L10 and _steady_minutes(a["games"])
            and datetime.fromisoformat(a["game"]["start_time"]) - datetime.now(UTC) <= NEW_BEFORE)  # fmt: skip


def rank(p: dict) -> float:
    """Orden de los picks (el mejor, mayor): racha de 10; a igualdad, la de 20 (así se eligió la receta) y luego la ventaja."""
    pct = _pct(p)
    return pct.get("L10", 0) + pct.get("L20", 0) / 100 + p.get("edge", 0) / 10_000


def rank_l20(p: dict) -> float:
    """El orden de las reglas anteriores, que siguen en secreto para comparar."""
    pct = _pct(p)
    return pct.get("L20", 0) + pct.get("L10", 0) / 100 + p.get("edge", 0) / 10_000


def with_min_price(p: dict) -> dict:
    """El pick con la probabilidad que esperamos de verdad: la que daría +RULE_ROI a su cuota. De ahí sale la cuota
    mínima (por debajo se retira) y el "sigue valiendo" de los avisos."""
    return p | {"prudent_prob": (1 + RULE_ROI) / p["price"]}


def evaluate(game: dict, market: dict, side: dict, games: list[dict], team_id: int | None, stat: str, season: str,
             allowed: dict[int, float]) -> dict | None:
    """Pick o None: el análisis de `analyze` con los filtros de pick."""
    a = analyze(game, market, side, games, team_id, stat, season, allowed)
    return a if a and is_pick(a, len(games)) else None


def absent_teammates(session: Session) -> dict[int, list[dict]]:
    """Equipo NBA -> compañeros de baja hoy que juegan de verdad (3 de los últimos 5 partidos de su equipo).

    Si ya llevaba tiempo fuera, su ausencia está en las rachas recientes y en las cuotas: no se cuenta aparte.
    Ordenados por minutos en sus 10 últimos partidos (el más importante primero).
    """
    out = defaultdict(list)
    for inj in list_injuries(session, "nba"):
        if inj["status"] not in SKIP_STATUS or not inj["team"]:
            continue
        team = inj["team"]["id"]
        recent = list(session.scalars(
            select(Game.id).where(Game.home_score.is_not(None), (Game.home_team_id == team) | (Game.away_team_id == team))
            .order_by(Game.start_time.desc()).limit(5)))  # fmt: skip
        rows = session.execute(
            select(PlayerGameStats.game_id, Game.start_time, PlayerGameStats.minutes)
            .join(Game, Game.id == PlayerGameStats.game_id)
            .where(PlayerGameStats.player_id == inj["player"]["id"], PlayerGameStats.team_id == team,
                   (PlayerGameStats.minutes.is_(None)) | (PlayerGameStats.minutes > 0))
            .order_by(Game.start_time)
        ).all()  # fmt: skip
        played = {gid for gid, *_ in rows}
        if sum(g in played for g in recent) >= 3:
            first = rows[0].start_time.replace(tzinfo=UTC)  # antes de llegar al equipo no cuenta como "sin él"
            out[team].append({"id": inj["player"]["id"], "name": inj["player"]["name"], "played": played, "first": first,
                              "minutes": mean(r.minutes or 0 for r in rows[-10:])})  # fmt: skip
    for mates in out.values():
        mates.sort(key=lambda m: -m["minutes"])
    return out


NAMED_MATE = 0.20  # una baja se nombra en las razones si deja libre al menos esta parte de la media del jugador


_shared: dict | None = None


def share_rows() -> None:
    """Desde aquí este proceso analiza las props una sola vez por descarga de cuotas (picks, secretas y radar piden lo
    mismo y cada vez son varios segundos). Solo para la pasada de la nube, que dura unos minutos."""
    global _shared
    _shared = {}


def prop_rows(session: Session, sport: str | None = None, within: timedelta = WITHIN):
    """Análisis de cada lado de cada prop de jugador de partidos que empiezan dentro de `within`."""
    if _shared is None or within > WITHIN:
        yield from _prop_rows(session, sport, within)
        return
    if odds.snapshots not in _shared:
        _shared.clear()
        _shared[odds.snapshots] = list(_prop_rows(session, None, WITHIN))
    until = datetime.now(UTC) + within
    for a, n_games in _shared[odds.snapshots]:
        if (sport is None or a["game"]["sport"] == sport) and datetime.fromisoformat(a["game"]["start_time"]) <= until:
            yield a, n_games


def _prop_rows(session: Session, sport: str | None, within: timedelta, markets: list | None = None):
    """markets: solo estos (partido, mercado), en vez de todos los que tienen cuota."""
    now = datetime.now(UTC)
    out_players = {i["player"]["id"]: i["player"]["name"] for s in ("nba", "football") for i in list_injuries(session, s)
                   if i["status"] in SKIP_STATUS}  # fmt: skip
    cache, tables, boxes, shares, absent = {}, {}, {}, {}, absent_teammates(session)
    for game, market in _upcoming_markets(session, sport) if markets is None else markets:
        start = datetime.fromisoformat(game["start_time"])
        stat = (FOOTBALL_PROP_STATS if game["sport"] == "football" else PROP_STATS).get(market["market"])
        player = market["player"]
        if not player or not stat or start > now + within or player["id"] in out_players:
            continue
        if player["id"] not in cache:
            data = player_games(session, player["id"], 100)
            cache[player["id"]] = data["games"], data["player"]["team"] and data["player"]["team"]["id"]
        games, team_id = cache[player["id"]]
        if not games or now - datetime.fromisoformat(games[0]["date"]) > STALE:
            continue
        season = _season(game["sport"], start.date())
        if (game["sport"], season) not in tables:
            tables[(game["sport"], season)] = season_rows(session, game["sport"], season)
        league = game["league"] if game["sport"] == "football" else None  # fútbol: LaLiga y Champions por separado
        if (game["sport"], stat, league) not in tables:
            tables[(game["sport"], stat, league)] = defense(tables[(game["sport"], season)], stat, league)
        for side in map(prefer_fresh, market["sides"]):
            mates = absent.get(team_id) if game["sport"] == "nba" else None
            if a := analyze(game, market, side, games, team_id, stat, season, tables[(game["sport"], stat, league)], mates):
                if game["sport"] == "nba" and market["market"] in PROP_MARKETS:
                    if team_id not in boxes:
                        boxes[team_id] = _box_scores(session, team_id)
                    key = (game["id"], player["id"], stat)
                    if key not in shares:
                        free = missing_mates(boxes[team_id], player["id"], stat, out_players)
                        missing = sum(free.values())
                        rival = game["away" if game["home"]["id"] == team_id else "home"]["id"]
                        named = [out_players[p] for p in sorted(free, key=lambda p: -free[p]) if p in out_players and free[p] >= NAMED_MATE]
                        shares[key] = (missing, expected(games, stat, tables[(game["sport"], stat, league)], rival, missing),
                                       named[:2] if missing >= MAX_MISSING else [],
                                       star_out(boxes[team_id], free, out_players, stat))  # fmt: skip
                    a["missing"], a["expected"], named, a["star_out"] = shares[key]
                    a["proj_prob"] = side_prob(a["expected"], stat, a["side"], a["line"])
                    pros, cons = role_reasons(a, named)
                    a["pros"], a["cons"] = pros + a["pros"], cons + a["cons"]  # lo primero: Telegram solo enseña 3 y 2
                yield a, len(games)


def find_picks(session: Session, sport: str | None = None) -> list[dict]:
    """Picks de partidos que empiezan en las próximas 36 h, mejor primero; uno por jugador y partido."""
    best = {}
    for a, n_games in prop_rows(session, sport):
        key = (a["game"]["id"], a["player"]["id"])
        if is_pick(a, n_games) and (key not in best or rank(a) > rank(best[key])):
            best[key] = a
    found = [with_min_price(a) for a in best.values()]
    found += find_team_picks(session, sport)
    return sorted(found, key=lambda p: -rank(p))


SHADOW_WITHIN = timedelta(hours=3)  # como la simulación del 09/12: cuota 3 h antes del partido
SHADOW_MIN_PRICE, SHADOW_MAX_PRICE, SHADOW_L20 = 1.50, 3.00, 0.5


def shadow_football(session: Session) -> list[dict]:
    """Props de fútbol que se apuntan sin enviar (09/12): listón amplio para probar reglas cuando haya datos."""
    return [a | {"score": rank(a), "prudent_ev": prudent_ev(a["prob"], a["price"], a["market_prob"])}
            for a, n_games in prop_rows(session, "football", SHADOW_WITHIN)
            if n_games >= MIN_GAMES and SHADOW_MIN_PRICE <= a["price"] <= SHADOW_MAX_PRICE and _pct(a)["L20"] >= SHADOW_L20]


# 12/12, el usuario: además de lo que se publica, apuntar en secreto todo lo que se parezca a un pick (cuotas, rachas y
# mercados más amplios) para probar reglas nuevas más adelante (p. ej. otra cuota mínima). Nunca se envían
TEST_MIN_PRICE, TEST_MAX_PRICE, TEST_L20 = 1.40, math.inf, 0.5  # 29/12: sin cuota máxima (antes 3,00), a petición del usuario


def _projected(a: dict, n_games: int) -> dict | None:
    """22/12, idea del usuario: elegir el lado por lo que se espera hoy del jugador, no por la racha. La casa que más paga
    da más que la cuota justa y la proyección va hacia el mismo lado. En la simulación (cuotas que se podían pillar)
    batía el cierre (+1,5 %; 87 % de 27) pero sin unidades (−1,7 u) y casi todo en 3 noches: por ahora, en secreto."""
    if a["market"] not in PROP_MARKETS or not a["market_prob"] or not a["books"] or n_games < MIN_GAMES:
        return None
    best = max(a["books"], key=lambda b: b["price"])
    edge = best["price"] * a["market_prob"] - 1
    if not PROP_MIN_PRICE <= best["price"] <= PROP_MAX_PRICE or edge <= 0 or a["proj_prob"] <= a["market_prob"]:
        return None
    return a | best | {"prob": a["proj_prob"], "score": a["proj_prob"] - a["market_prob"], "prudent_ev": edge}


# 22/12, el usuario: dos versiones en secreto que compiten con la publicada, una a por el mejor CLV y otra a por las
# unidades sin mirar el CLV. Comparar con tracking.study_record (un pick por jugador y partido en cada una).
# "unidades": elegida entre 8.640 reglas con lo apuntado del 13 al 20/12 (106 picks, +21,6 u) y comprobada en las noches
# del 5 al 12/12, que no se usaron para elegirla (45 picks, +13,4 u; CLV −5 %). Ojo: elegir así la mejor regla suele
# engañar (en noches no vistas, de media, −10 %); por eso no se publica
UNITS_MIN_PRICE, UNITS_MAX_PRICE, UNITS_L20, UNITS_NOW20 = 1.90, 2.60, 0.5, 0.6
# "clv": en casas que se leen cada pocos minutos, paga más que la cuota justa y la proyección va claramente a favor
# (30 picks: CLV +2,7 %, 88 % baten el cierre, −1,1 u)
CLV_MIN_PRICE, CLV_MAX_PRICE, CLV_LEAD = 1.50, 3.00, 0.025


# 27/12: tres versiones más, desde 12 h antes del partido (lo apuntado antes perdía).
# "receta": "menos de" que cumple 8 de sus 10 últimos con los minutos estables. La única que aguantó de 15.000 fórmulas
# sobre 29.775 apuestas apuntadas en directo del 13 al 26/12: 244, +24,4 u (+10 %); en noches que no se usaron para
# elegirla (05 al 12/12), 21, +7,7 u; como se enviaría (20 al 26/12), 68, +5,4 u. Ojo: CLV −5 %, el mercado no la confirma.
# Publicada desde el 27/12 por decisión del usuario. Sin el control de la proyección (is_projected): los que quitaría también
# ganaban (106 de 148, +14,9 u) y con compañeros de baja iba igual (128, +20,7 u). Las bajas salen en las razones en contra.
# "valor" y "valor2": lo que paga un 5 % o un 2 % más que la cuota justa, corregida a favor del "menos de".
# "masde": la receta con "más de" (el usuario no está convencido de dar solo "menos de"); en lo apuntado, 160 picks y −0,5 u.
# "hueco": "más de" cuando falta un compañero importante y la proyección va a favor.
# "regreso" (28/12): lo contrario: sus números venían altos porque faltaba gente que ya ha vuelto. Del 5 al 27/12, con las
# bajas que ya se sabían: 216 "menos de" con el 57 % y +9 % por unidad (el resto de "menos de", −3,5 %)
BACK_SHARE = -1.0
# "sintope" (29/12, el usuario: «para los estudios, no limites la cuota e intenta conseguir el mejor EV posible»): la casa que
# más paga da al menos un 2 % más que la cuota justa, sin cuota máxima ni racha; por jugador, la de más ventaja
SINTOPE_EV = 0.02
# "equipo": en cada partido, la apuesta de equipo que más gusta a nuestras estadísticas, sin los filtros de los picks.
# Decidir con unos 100 picks de cada una en tracking.study_record
NEW_BEFORE = timedelta(hours=12)
RECIPE_L10, RECIPE_MINUTES = 0.8, 2
RECIPE_MIN_PRICE, RECIPE_MAX_PRICE = 1.70, 2.20
UNDER_LEAN = 0.10  # en logit: unos 2,5 puntos
VALUE_MIN_PRICE, VALUE_MAX_PRICE, VALUE_L20 = 1.50, 2.50, 0.5
VALUE_EV = {"valor": 0.05, "valor2": 0.02}


def _steady_minutes(games: list[dict]) -> bool:
    """Los minutos de sus 5 últimos partidos son los de siempre (media de 20), con 2 de margen."""
    mins = [g["minutes"] for g in games[:20] if g.get("minutes")]
    return bool(mins) and abs(mean(mins[:5]) - mean(mins)) <= RECIPE_MINUTES


def value_prob(a: dict) -> float | None:
    """La probabilidad justa de las casas, corregida a favor del "menos de". None sin cuota justa."""
    if not (fair := a.get("market_prob")):
        return None
    odds_for = fair / (1 - fair) * math.exp(UNDER_LEAN if a["side"] == "under" else -UNDER_LEAN)
    return odds_for / (1 + odds_for)


def versions(a: dict, n_games: int) -> dict[str, dict]:
    """Las versiones en estudio que darían este pick; `score` ordena los de un mismo jugador."""
    if a["game"]["sport"] != "nba" or a["market"] not in PROP_MARKETS or n_games < MIN_GAMES:
        return {}
    out, pct, fair = {}, _pct(a), a["market_prob"]
    edge = a["price"] * fair - 1 if fair else None
    if keeps_minutes(a, n_games):  # la publicada del 23/12, sin mirar la proyección
        out["minutos"] = a | {"score": rank_l20(a), "prudent_ev": edge}
        # la publicada hasta la noche del 22/12 (lo apuntado antes como "publicada" es de esta): comparar desde el 23/12
        if a["side"] == "over" or a["missing"] < MAX_MISSING:
            out["bajas"] = out["minutos"]
        if is_projected(a, n_games):  # la publicada del 24 al 27/12: sigue con su nombre para no partir lo apuntado
            out["publicada"] = out["minutos"]
    if (UNITS_MIN_PRICE <= a["price"] <= UNITS_MAX_PRICE and PROP_L5 <= pct["L5"] < 1 and pct["L20"] >= UNITS_L20
            and (a["now20"] is None or a["now20"] >= UNITS_NOW20) and (a["side"] == "over" or a["missing"] < MAX_MISSING)
            and a["proj_prob"] > (fair or 1 / a["price"])):  # fmt: skip
        out["unidades"] = a | {"prob": a["proj_prob"], "score": rank_l20(a), "prudent_ev": edge}
    fresh = max((b for b in a["books"] if b["bookmaker"] in FRESH_BOOKS), key=lambda b: b["price"], default=None)
    if fair and fresh and CLV_MIN_PRICE <= fresh["price"] <= CLV_MAX_PRICE and a["proj_prob"] >= fair + CLV_LEAD:
        edge = fresh["price"] * fair - 1
        if edge > 0:
            out["clv"] = a | fresh | {"prob": a["proj_prob"], "score": edge, "prudent_ev": edge}
    if datetime.fromisoformat(a["game"]["start_time"]) - datetime.now(UTC) > NEW_BEFORE:
        return out
    top = max(a["books"], key=lambda b: b["price"], default=None)
    if fair and top and (ev := top["price"] * fair - 1) >= SINTOPE_EV:
        out["sintope"] = a | top | {"prob": fair, "score": ev, "prudent_ev": ev}
    edge = a["price"] * fair - 1 if fair else None
    if _recipe(a, n_games):  # "receta": la que se publica, contando también cuando falta la estrella
        out["receta" if a["side"] == "under" else "masde"] = a | {"score": rank(a), "prudent_ev": edge}
    if a["side"] == "over" and a["missing"] >= MAX_MISSING and a["proj_prob"] * a["price"] >= 1 + RULE_ROI and RECIPE_MIN_PRICE <= a["price"] <= RECIPE_MAX_PRICE:
        out["hueco"] = a | {"prob": a["proj_prob"], "score": a["proj_prob"] * a["price"], "prudent_ev": edge}
    if a["side"] == "under" and a["missing"] <= BACK_SHARE and RECIPE_MIN_PRICE <= a["price"] <= RECIPE_MAX_PRICE:
        out["regreso"] = a | {"prob": a["proj_prob"], "score": a["proj_prob"] * a["price"], "prudent_ev": edge}
    prob = value_prob(a)
    if prob and VALUE_MIN_PRICE <= a["price"] <= VALUE_MAX_PRICE and pct["L20"] >= VALUE_L20:
        ev = prob * a["price"] - 1
        out |= {name: a | {"prob": prob, "score": ev, "prudent_ev": edge} for name, low in VALUE_EV.items() if ev >= low}
    return out


def _games_without_team_study(session: Session) -> set[int]:
    """Partidos de la NBA de las próximas 12 h sin su apuesta de "equipo": solo se apunta la primera y calcularlas tarda 9 s."""
    now = datetime.now(UTC).replace(tzinfo=None)
    soon = set(session.scalars(select(Game.id).where(Game.sport == "nba", Game.start_time > now, Game.start_time <= now + NEW_BEFORE)))
    return soon - set(session.scalars(select(ValueLog.game_id).where(ValueLog.key.like("estudio:equipo:%"))))


def secret_nba(session: Session) -> tuple[list[dict], list[dict], list[dict], dict[str, list[dict]]]:
    """Props de la NBA de ahora: (las que cumplen la regla, para tracking.log_study; las del listón amplio y las de la
    proyección, para tracking.log_shadow, cada una con su prefijo; las de cada versión en estudio, para
    tracking.log_versions). Una sola lectura de las cuotas para todas."""
    study, test, projected, rival = [], [], [], defaultdict(list)
    for a, n_games in prop_rows(session, "nba"):
        if is_streak(a, n_games, STUDY_PROP_MIN_PRICE):  # la racha sola: así se sigue viendo qué quitan minutos y bajas
            study.append(a)
        if n_games >= MIN_GAMES and TEST_MIN_PRICE <= a["price"] <= TEST_MAX_PRICE and _pct(a)["L20"] >= TEST_L20:
            edge = a["price"] * a["market_prob"] - 1 if a["market_prob"] else None  # frente a la cuota justa de las casas
            test.append(a | {"score": rank_l20(a), "prudent_ev": edge})
        if p := _projected(a, n_games):
            projected.append(p)
        for name, row in versions(a, n_games).items():
            rival[name].append(row)
    new_games = _games_without_team_study(session)
    for a in find_team_picks(session, "nba", strict=False) if new_games else ():
        if a["game"]["id"] in new_games:
            edge = a["price"] * a["market_prob"] - 1 if a["market_prob"] else None
            rival["equipo"].append(a | {"score": a["edge"], "prudent_ev": edge})
    return study, test, projected, rival


TEAM_MARKETS = ("h2h","totals", "spreads", "team_totals_home", "team_totals_away")


def team_games(session: Session, team_id: int, limit: int = 40) -> list[dict]:
    """Partidos jugados del equipo, del más nuevo al más antiguo, con goles a favor y en contra."""
    rows = session.execute(
        select(Game).where(Game.home_score.is_not(None), (Game.home_team_id == team_id) | (Game.away_team_id == team_id))
        .order_by(Game.start_time.desc()).limit(limit)
    ).scalars()  # fmt: skip
    out = []
    for g in rows:
        home = g.home_team_id == team_id
        out.append({"date": g.start_time.replace(tzinfo=UTC).isoformat(), "season": _season(g.sport, g.start_time.date()),
                    "home": home, "opponent": {"id": g.away_team_id if home else g.home_team_id},
                    "gf": g.home_score if home else g.away_score, "ga": g.away_score if home else g.home_score})  # fmt: skip
    return out


def _team_splits(games: list[dict], value, home_next: bool, opp_id: int, season: str) -> dict[str, list[float]]:
    return {
        "L5": [value(g) for g in games[:5]], "L10": [value(g) for g in games[:10]], "L20": [value(g) for g in games[:20]],
        "Temporada": [value(g) for g in games if g["season"] == season],
        "H2H": [value(g) for g in games if g["opponent"]["id"] == opp_id][:10],
        "venue": [value(g) for g in games if g["home"] == home_next][:10],
    }  # fmt: skip


def _team_reasons(sport: str, backed: int | None, rates: dict[int, dict], venue: dict[int, tuple[int, int]],
                  names: dict[int, str], absent: dict[int, list[dict]], last: dict[int, datetime | None],
                  start: datetime, totals_way: str | None) -> tuple[list[str], list[str]]:
    """Razones de equipo: estrellas de baja, back-to-back, regularidad, casa/fuera y H2H (las 3 más fuertes)."""
    pros, cons = [], []
    both = totals_way is not None  # en más/menos los dos equipos "empujan" igual
    for team, r in rates.items():
        mine = not both and team == backed
        h, n = r["L20"]
        if n >= 15 and h / n >= 0.65 and (mine or both):
            pros.append((h / n, f"{names[team]} cumple en {h} de sus últimos {n} partidos."))
        vh, vn = venue[team]
        if vn >= 5 and vh / vn >= 0.7 and (mine or both):
            where = "en casa" if r["home"] else "fuera de casa"
            pros.append((vh / vn - 0.1, f"{names[team]} cumple en {vh} de sus últimos {vn} partidos {where}."))
        for m in absent.get(team, [])[:1]:  # la baja más importante de cada equipo
            text = f"{names[team]} juega sin {m['name']} (baja hoy)."
            if both:
                (cons if totals_way == "over" else pros).append((0.6, text))
            else:
                (cons if mine else pros).append((0.75, text))
        if not both and sport == "nba" and last.get(team) and start - last[team] <= timedelta(hours=30):
            (cons if mine else pros).append((0.65, f"{names[team]} juega el segundo de dos días seguidos (back-to-back)."))
    h, n = next(iter(rates.values()))["H2H"] if rates else (0, 0)
    if n >= 2:
        if h / n >= 0.7:
            pros.append((h / n - 0.1, f"En los enfrentamientos entre ellos cumple en {h} de {n}."))
        elif h / n <= 0.4:
            cons.append((0.6 - h / n, f"En los enfrentamientos entre ellos solo cumple en {h} de {n}."))
    best = lambda xs: [t for _, t in sorted(xs, key=lambda x: -x[0])[:3]]  # noqa: E731
    return best(pros), best(cons)


def _team_legs(game: dict, market: dict, way: str) -> tuple[list[tuple], int | None] | None:
    """Lo que tiene que cumplir cada equipo para que gane la apuesta: [(equipo, lado, línea, frase, valor)], apostado."""
    home, away, kind = game["home"]["id"], game["away"]["id"], market["market"]
    total = lambda g: g["gf"] + g["ga"]  # noqa: E731
    margin = lambda g: g["gf"] - g["ga"]  # noqa: E731
    if kind == "totals":
        line = market["line"]
        return [(home, way, line, way, total), (away, way, line, way, total)], None
    if kind in ("team_totals_home", "team_totals_away"):  # goles de un equipo: los que marca y los que encaja el rival
        line = market["line"]
        scorer = home if kind == "team_totals_home" else away
        rival = away if scorer == home else home
        return [(scorer, way, line, f"scored_{way}", lambda g: g["gf"]),
                (rival, way, line, f"conceded_{way}", lambda g: g["ga"])], None  # fmt: skip
    backed = home if way == "home" else away
    other = away if backed == home else home
    hcap = 0 if kind == "h2h" else (market["line"] if way == "home" else -market["line"])
    if hcap > 0 and game["sport"] != "nba":  # en fútbol un hándicap positivo casi nunca cae en 1,50-3,00
        return None
    if kind == "h2h":
        return [(backed, "over", 0.5, "win", margin), (other, "under", -0.5, "loss", margin)], backed
    # margen + hándicap > 0; el rival, con el hándicap contrario, no debe cubrir
    return [(backed, "over", -hcap, "cover", margin), (other, "under", hcap, "nocover", margin)], backed


def _shown_line(phrase: str, line: float) -> float:
    """La línea tal como se lee en la frase (hándicap con su signo; ganar/perder = por 1 o más)."""
    return {"cover": -line, "nocover": -line, "win": 0.5, "loss": 0.5}.get(phrase, line)


def _leg_label(phrase: str, line: float, unit: str) -> str:
    """Lo que tiene que cumplir un equipo, en corto: "Menos de 231,5 puntos", "Marca más de 1,5", "Gana"."""
    n = insights._num(line)
    way = {"over": "más", "under": "menos"}
    if phrase in way:
        return f"{way[phrase].capitalize()} de {n} {unit}"
    if phrase.startswith(("scored_", "conceded_")):
        verb, w = phrase.split("_")
        return f"{'Marca' if verb == 'scored' else 'Encaja'} {way[w]} de {n}"
    return {"win": "Gana", "loss": "Pierde", "cover": f"Cubre {insights._num(-line)}", "nocover": f"No cubre {insights._num(line)}"}[phrase]


def team_pick(game: dict, market: dict, side: dict, games: dict[int, list[dict]], names: dict[int, str],
              shorts: dict[int, str], season: str, absent: dict[int, list[dict]] | None = None,
              strict: bool = True) -> dict | None:
    """Pick de equipo (NBA o fútbol): más/menos, ganador o hándicap, con los partidos de los dos equipos.

    Cada equipo da su probabilidad (sus partidos, en su condición de local o visitante) y se hace la media.
    strict=False: el análisis aunque ya no pase los filtros de pick (la ficha de un pick ya enviado, 17/12).
    """
    best, way, kind, sport = side["best"], side["side"], market["market"], game["sport"]
    if not best or not MIN_PRICE <= best["price"] <= MAX_PRICE or way == "draw":
        return None
    home, away = game["home"]["id"], game["away"]["id"]
    if len(games.get(home, [])) < MIN_GAMES or len(games.get(away, [])) < MIN_GAMES:
        return None
    unit = "puntos" if sport == "nba" else "goles"
    legs = _team_legs(game, market, way)
    if legs is None:
        return None
    teams, backed = legs
    implied = 1 / best["price"]
    start = datetime.fromisoformat(game["start_time"])
    probs, sentences, chart, all_rates, venue, last, legs_out = [], [], None, {}, {}, {}, []
    for team, team_way, team_line, phrase, value in teams:
        at_home = team == home
        opp = away if at_home else home
        splits = _team_splits(games[team], value, at_home, opp, season)
        rates = {k: insights.rate(insights.hits(splits[k], team_way, team_line)) for k in ("L5", "L10", "L20", "H2H", "Temporada")}
        pct = lambda k: rates[k][0] / rates[k][1] if rates[k][1] else 0  # noqa: E731
        if strict and (pct("L5") < MIN_L5 or pct("L20") < MIN_L20):
            return None
        probs.append(insights.probability(rates, implied, len(games[team])))
        all_rates[team] = rates | {"home": at_home}
        venue[team] = insights.rate(insights.hits(splits["venue"], team_way, team_line))
        legs_out.append({"team": names[team], "short": shorts.get(team, names[team]), "home": at_home,
                         "label": _leg_label(phrase, team_line, unit), "venue": list(venue[team]),
                         "rates": {k: list(v) for k, v in rates.items()}})  # fmt: skip
        last[team] = datetime.fromisoformat(games[team][0]["date"])
        ctx = " en casa" if at_home else " fuera de casa"
        shown_line = _shown_line(phrase, team_line)
        for name, c in (("L10", ""), ("venue", ctx)):
            h, n = insights.rate(insights.hits(splits[name], team_way, team_line))
            if n >= 5 and (name == "L10" or h / n >= 0.6):
                sentences.append(insights.team_sentence(phrase, names[team], shown_line, h, n, sum(splits[name]) / n, c, unit))
        if chart is None:  # la imagen enseña el primer equipo: el apostado (o el local en más/menos)
            chart = (team, splits, team_way, team_line, rates, value)
    prob = sum(probs) / len(probs)
    market_prob = side.get("sharp_prob") or side.get("fair_prob")
    if strict and (prob < MIN_PROB or prob - implied < MIN_EDGE or not beats_sharp(best["price"], side.get("sharp_prob"))
                   or prudent_ev(prob, best["price"], market_prob) < min_ev(best["bookmaker"])):
        return None
    # los mercados de equipo son muy eficientes: tanta diferencia es información que no vemos. Sin cuota justa (menos de 2
    # casas independientes) ni Pinnacle no hay con qué compararlo: no sale (17/12, al agrupar Kambi)
    fair = side.get("fair_prob")
    if strict and ((fair is None and side.get("sharp_prob") is None) or (fair is not None and prob - fair > TEAM_MAX_GAP)):
        return None
    pros, cons = _team_reasons(sport, backed, all_rates, venue, names, absent or {}, last, start,
                               way if kind not in ("h2h", "spreads") else None)  # fmt: skip
    team, splits, chart_way, chart_line, rates_out, value = chart
    shown = [{**g, "opponent": {"id": g["opponent"]["id"], "short_name": shorts.get(g["opponent"]["id"], "?")},
              "stats": {"v": value(g)}} for g in games[team][:10]]  # fmt: skip
    avg, med = insights.summary(splits["L10"])
    return {
        "game": game, "market": kind, "player": None, "title": f"{game['home']['name']} – {game['away']['name']}",
        "chart_team": names[team], "line": chart_line, "side": chart_way, "label": side["label"],
        "bet_side": way, "bet_line": market["line"], "alternatives": _alternatives(side, prob),
        "bookmaker": best["bookmaker"], "price": best["price"], "implied": implied, "prob": prob, "edge": prob - implied,
        "rates": [[k, *rates_out[k]] for k in ("L5", "L10", "L20", "H2H", "Temporada")],
        "average": avg, "median": med, "stat": "v", "opponent": None, "insights": sentences[:3], "games": shown,
        "pros": pros, "cons": cons, "market_prob": market_prob, "sharp_prob": side.get("sharp_prob"),
        "team_rates": legs_out,
    }  # fmt: skip


def find_team_picks(session: Session, sport: str | None = None, wanted: set[tuple] | None = None, strict: bool = True) -> list[dict]:
    """Picks de equipo (NBA y fútbol) en las próximas 36 h; uno por partido (el de más ventaja).
    Con `wanted` {(partido, mercado, lado, línea)}: el análisis de esas apuestas, pasen o no los filtros.
    strict=False: la mejor de cada partido aunque no los pase (versión secreta "equipo")."""
    now = datetime.now(UTC)
    absent = absent_teammates(session)
    best = {}
    for sp in (sport,) if sport else ("nba", "football"):
        teams = list(session.scalars(select(Team).where(Team.sport == sp)))
        names, shorts = {t.id: t.name for t in teams}, {t.id: t.short_name or t.name for t in teams}
        cache = {}
        for game, market in _upcoming_markets(session, sp):
            start = datetime.fromisoformat(game["start_time"])
            if market["player"] or market["market"] not in TEAM_MARKETS or start > now + WITHIN:
                continue
            if wanted is not None and game["id"] not in {w[0] for w in wanted}:
                continue
            for t in (game["home"]["id"], game["away"]["id"]):
                if t not in cache:
                    cache[t] = team_games(session, t)
            season = _season(sp, start.date())
            for side in map(prefer_fresh, market["sides"]):
                if wanted is not None:
                    if (game["id"], market["market"], side["side"], market["line"]) in wanted:
                        a = team_pick(game, market, side, cache, names, shorts, season, absent if sp == "nba" else None, strict=False)
                        if a:
                            best[(game["id"], market["market"], side["side"], market["line"])] = a
                    continue
                pick = team_pick(game, market, side, cache, names, shorts, season, absent if sp == "nba" else None, strict=strict)
                if pick and (game["id"] not in best or pick["edge"] > best[game["id"]]["edge"]):
                    best[game["id"]] = pick
    return sorted(best.values(), key=lambda p: -p["edge"])


def team_streaks(session: Session, game: dict, total_line: float | None) -> list[dict]:
    """Rachas de los dos equipos para la página del partido, sean pick o no (17/12, como en las apps de resultados):
    por equipo, unas pocas apuestas típicas con su acierto en L5, L10, L20, H2H, temporada y en casa/fuera.
    total_line: la línea principal de más/menos del partido en las casas (sin ella, esa fila no sale)."""
    sport, home, away = game["sport"], game["home"], game["away"]
    season = _season(sport, datetime.fromisoformat(game["start_time"]).date())
    unit = "puntos" if sport == "nba" else "goles"
    lines = [("Gana", "over", 0.5, lambda g: g["gf"] - g["ga"])]
    if total_line is not None:
        lines.append((f"Más de {insights._num(total_line)} {unit} en el partido", "over", total_line, lambda g: g["gf"] + g["ga"]))
    if sport == "football":
        lines += [("Marca", "over", 0.5, lambda g: g["gf"]), ("Ambos marcan", "over", 0.5, lambda g: min(g["gf"], g["ga"])),
                  ("Deja la portería a cero", "under", 0.5, lambda g: g["ga"])]  # fmt: skip
    out = []
    for team, opp, at_home in ((home, away, True), (away, home, False)):
        games = team_games(session, team["id"])
        if len(games) < 5:
            continue
        rows = []
        for label, way, line, value in lines:
            splits = _team_splits(games, value, at_home, opp["id"], season)
            rate = lambda k: list(insights.rate(insights.hits(splits[k], way, line)))  # noqa: E731
            rows.append({"label": label, "rates": {k: rate(k) for k in ("L5", "L10", "L20", "H2H", "Temporada")},
                         "venue": rate("venue")})  # fmt: skip
        out.append({"id": team["id"], "name": team["name"], "home": at_home, "rows": rows})
    return out


INSIGHT_MARKETS = ("h2h", "totals", "team_totals_home", "team_totals_away")  # ganar y goles; los hándicaps repetirían lo mismo


def team_insight_cards(session: Session, sport: str, window: timedelta) -> list[dict]:
    """Tarjetas de equipo para la página Insights (últimos 10 y casa/fuera) de todos los partidos próximos, sean pick o no.

    Solo lados con cuota entre MIN_PRICE y MAX_PRICE: así no salen obviedades como "más de 0,5 goles"."""
    now = datetime.now(UTC)
    names = {t.id: t.name for t in session.scalars(select(Team).where(Team.sport == sport))}
    unit = "puntos" if sport == "nba" else "goles"
    main = {}  # (partido, mercado) -> (desequilibrio, mercado): solo la línea principal, como en las props
    for game, market in _upcoming_markets(session, sport):
        if market["player"] or market["market"] not in INSIGHT_MARKETS or datetime.fromisoformat(game["start_time"]) > now + window:
            continue
        if market["line"] is not None and market["line"] % 1 != 0.5:  # las asiáticas (2,75, 3...) repetirían la frase
            continue
        prices = [s["best"]["price"] for s in market["sides"] if s["best"]]
        score = abs(math.log(max(prices) / min(prices))) if prices else math.inf
        k = (game["id"], market["market"])
        if k not in main or score < main[k][0]:
            main[k] = (score, game, market)
    cache, cards = {}, []
    for _, game, market in main.values():
        for side in map(prefer_fresh, market["sides"]):
            best = side["best"]
            legs = best and MIN_PRICE <= best["price"] <= MAX_PRICE and side["side"] != "draw" and _team_legs(game, market, side["side"])
            for team, way, line, phrase, value in legs[0] if legs else []:
                if team not in cache:
                    cache[team] = team_games(session, team)
                at_home = team == game["home"]["id"]
                opp = game["away"]["id"] if at_home else game["home"]["id"]
                splits = _team_splits(cache[team], value, at_home, opp, "")
                for name, ctx in (("L10", ""), ("venue", " en casa" if at_home else " fuera de casa")):
                    strip = insights.hits(splits[name], way, line)
                    h, n = insights.rate(strip)
                    if n:
                        text = insights.team_sentence(phrase, names.get(team, "?"), _shown_line(phrase, line), h, n,
                                                      sum(splits[name]) / n, ctx, unit)  # fmt: skip
                        cards.append({"key": None, "game": game, "player": None, "market": market["market"],
                                      "label": side["label"], "price": best["price"], "bookmaker": best["bookmaker"],
                                      "split": name, "text": text, "hits": h, "n": n, "strip": strip, "books": _books(side)})  # fmt: skip
    return cards
