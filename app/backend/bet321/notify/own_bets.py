"""Botón "➕ Apuesta propia" en el canal de balance: cada persona con euros apunta las apuestas que hace fuera de los
picks. El Worker (app/worker) guarda el formulario en D1; aquí se pone el botón y se pasan a su banca real
(tracking.apply_own_bets). No cuentan en la banca de Gipsy (los picks).

Las que se suben con una captura llevan sus selecciones (legs): `track` enlaza cada una con su partido y jugador para
que la web la siga en directo, y pone el resultado al acabar."""

import logging
import re
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

from sqlalchemy import select
from sqlalchemy.orm import Session

from bet321 import board_api, odds_api, tracking
from bet321.collectors import espn_football, espn_nba, winamax
from bet321.collectors.oddspapi import same_team
from bet321.db import SessionLocal
from bet321.models import AlertSent, Game, Player, Team
from bet321.notify import alerts, discord, worker
from bet321.players_api import _fold
from bet321.scheduler import _step

log = logging.getLogger(__name__)

TEXT = "🧾 Apunta aquí las apuestas que hagas por tu cuenta (fuera de los picks). Cuentan en tu banca real, no en la de Gipsy."
BUTTON = {"type": 2, "style": 1, "label": "➕ Apuesta propia", "custom_id": "own:new"}


def post_button(now: datetime | None = None) -> int:
    """Un mensaje con el botón en el canal de balance de cada persona con euros, una sola vez (alerts._clean_old no
    lo borra). Lo publica el bot (un webhook no puede llevar botones). Devuelve cuántos se ponen."""
    now = now or datetime.now(UTC)
    sent = 0
    with SessionLocal() as s:
        for user, who in tracking.BETTORS.items():
            key = f"own-button:{user}"
            if who.get("bank") is None or s.scalar(select(AlertSent.id).where(AlertSent.key == key)):
                continue
            url = alerts._webhook(who["channel"])
            cid = url and discord.channel_of(url)  # el canal del webhook es el que usa el bot
            r = cid and discord._bot("POST", f"/channels/{cid}/messages",
                                     {"content": TEXT, "components": [{"type": 1, "components": [BUTTON]}]})
            if not r or not r.is_success:
                continue  # se reintenta en la pasada siguiente
            s.add(AlertSent(key=key, channel=who["channel"], sent_at=now))
            s.commit()
            sent += 1
    return sent


def apply(now: datetime | None = None) -> int:
    """Lee del Worker las apuestas propias nuevas o cambiadas, las guarda y se las confirma. Devuelve cuántas cambian."""
    rows = worker.own_bets()
    if not rows:
        return 0
    with SessionLocal() as s:
        changed = tracking.apply_own_bets(s, rows, now)
    worker.ack_own_bets(rows)
    return changed


SEPARATOR = re.compile(r"\s+(?:-|–|—|vs\.?|v|@|x)\s+", re.IGNORECASE)
# el femenino, los juveniles y los esports se llaman igual que los nuestros: no son el mismo partido
OTHER_SQUAD = re.compile(r"\b(?:fem\w*|f|women|w|sub[- ]?\d\d|u-?\d\d|juvenil|esports)\b")
FOOTBALL_ALIASES = {_fold(k): v for k, v in winamax.ALIASES.items()} | {
    "psg": "Paris Saint Germain", "man city": "Manchester City", "man united": "Manchester United",
    "man utd": "Manchester United", "atl madrid": "Atlético Madrid", "paris sg": "Paris Saint Germain",
    "barca": "Barcelona", "brujas": "Club Brugge",
}  # fmt: skip
STARTED = timedelta(hours=24)  # también la de anoche, subida al día siguiente: no es la del próximo partido entre los dos
AHEAD, BEHIND = timedelta(days=8), timedelta(days=7)


def _team_score(text: str, team: Team) -> int:
    """2 = el nombre casa palabra por palabra, 1 = casa con erratas, 0 = no es ese equipo."""
    if team.sport == "nba":  # "LA Lakers", "BOS Celtics", "Sixers": el apodo es único; o la sigla a secas
        words = ["76ers" if w == "sixers" else w for w in winamax._tokens(text)]
        code = text.strip().upper()
        return 2 if winamax._tokens(team.name)[-1] in words or espn_nba.ABBR.get(code, code) == team.short_name else 0
    if "." in text:  # "R. Madrid", "Ath. Bilbao", "Dep. Coruña": cada trozo empieza una palabra del nombre, en orden
        words = iter(re.findall(r"[a-z0-9]+", _fold(team.name)))
        if all(any(w.startswith(t) for w in words) for t in re.findall(r"[a-z0-9]+", _fold(text))):
            return 2
    ours, theirs = espn_football.team_key(team.name), espn_football.team_key(FOOTBALL_ALIASES.get(_fold(text).strip(), text))
    a, b = set(ours.split()), set(theirs.split())
    if a and b and (a <= b or b <= a):
        return 2
    return min(same_team(ours, theirs), 1)


def _match_team(text: str, teams: list[Team]) -> Team | None:
    """El equipo del texto; None si no casa ninguno o si casan varios igual de bien ("Manchester")."""
    scores = [_team_score(text, t) for t in teams]
    best = max(scores, default=0)
    return teams[scores.index(best)] if best and scores.count(best) == 1 else None


def _find_game(session: Session, leg: dict, at: datetime) -> tuple[Game, Team, Team] | None:
    """(partido, local, visitante) con los dos equipos de la captura, en cualquier orden: el primero desde poco antes
    de apuntarla o, si no hay, el último que jugaron. None ante la duda: peor es enlazar otro partido."""
    text = str(leg.get("match") or "")
    sides = SEPARATOR.split(text)
    if len(sides) != 2 or OTHER_SQUAD.search(_fold(text)):
        return None
    teams = session.scalars(select(Team).where(Team.sport == leg.get("sport"))).all()
    ids = [t and t.id for t in (_match_team(side, teams) for side in sides)]
    if None in ids:
        return None
    games = session.execute(odds_api._games_query().where(
        Game.home_team_id.in_(ids), Game.away_team_id.in_(ids),
        Game.start_time.between(tracking._naive(at - BEHIND), tracking._naive(at + AHEAD)))).all()  # fmt: skip
    return next((g for g in games if g[0].start_time.replace(tzinfo=UTC) >= at - STARTED), games[-1] if games else None)


def link_leg(session: Session, leg: dict, at: datetime, now: datetime | None = None) -> dict | None:
    """`live` de una selección apuntada en `at`: su partido, jugador y apuesta como en nuestra base y, si ya hay
    marcador, el resultado. None = no se puede seguir. Los campos los leyó una IA de una foto: lo que no cuadre, None."""
    found = _find_game(session, leg, at)
    if found is None:
        return None
    game, home, away = found
    market, side, line, who = leg.get("market"), leg.get("side"), leg.get("line"), str(leg.get("who") or "")
    football = game.sport == "football"
    stat = (odds_api.FOOTBALL_PROP_STATS if football else odds_api.PROP_STATS).get(market)
    if market not in ("h2h", "spreads", "totals", "team_totals") and not stat:
        return None
    if (side in ("over", "under")) == (market in ("h2h", "spreads")):  # más/menos: en totales y props, y solo ahí
        return None
    if side == "draw" and not (market == "h2h" and football):
        return None
    if market == "h2h":
        line = None
    elif type(line) not in (int, float):
        return None

    player = None
    if stat:
        names = dict(session.execute(select(Player.id, Player.name).where(Player.team_id.in_([home.id, away.id]))).all())
        roster = [(id_, words) for id_, name in names.items() if (words := winamax._tokens(name))]
        player_id = winamax._match_football_player(who, roster)
        if player_id is None:
            return None
        player = {"id": player_id, "name": names[player_id]}
    elif market != "totals" and side != "draw":
        team = _match_team(who, [home, away])
        if team is None:
            return None
        where = "home" if team is home else "away"
        if market == "team_totals":
            market = f"team_totals_{where}"
        else:
            side = where
            if market == "spreads" and where == "away":
                line = -line  # la nuestra es siempre la del local

    live = {"game_id": game.id, "start": odds_api._iso(game.start_time), "home": home.name, "away": away.name,
            "home_id": home.id, "away_id": away.id, "player": player, "market": market, "stat": stat or "v", "side": side, "line": line,
            "espn": board_api._espn(session, {"game": odds_api._game(game, home, away), "player": player,
                                              "market": market, "bet_side": side, "bet_line": line}),
            "result": None, "value": None}  # fmt: skip
    if game.home_score is not None:
        bet = SimpleNamespace(clv=0, player_id=player and player["id"], market=market, stat=stat, side=side, line=line,
                              result=None, value=None)  # clv=0: que no lo calcule  # fmt: skip
        tracking._grade(session, bet, game, now or datetime.now(UTC))
        # las líneas de cuarto (2,25) se pagan por mitades, y en el fútbol un hándicap entero clavado es nulo o perdido
        # según sea asiático o de 3 opciones: lo pone la persona
        if line is not None and line * 2 % 1 or (football and market == "spreads" and bet.result == "push"):
            bet.result = None
        live |= {"result": bet.result, "value": bet.value}
    return live


def bet_result(legs: list[dict]) -> str | None:
    """Resultado de la apuesta entera; None = pendiente o lo pone la persona."""
    results = {(leg.get("live") or {}).get("result") for leg in legs}
    if "loss" in results:
        return "loss"
    if results == {"win"}:
        return "win"
    # shortcut: con acertadas y nulas la casa recalcula la cuota y no la sabemos: lo pone la persona, hasta que se
    # guarde la cuota de cada selección
    return "void" if results and results <= {"void", "push"} else None


def _relink(session: Session, bets: list[dict], now: datetime) -> list[dict]:
    """Las apuestas con `live` recalculado en cada selección (siempre desde el boleto) y su resultado."""
    rows = []
    for bet in bets:
        try:
            at = datetime.fromisoformat(bet["created_at"])
            legs = [leg | {"live": link_leg(session, leg, at, now)} for leg in bet["legs"]]
            rows.append({"id": bet["id"], "legs": legs, "result": bet_result(legs)})
        except Exception:  # datos raros de una captura: las demás apuestas siguen
            log.exception("Own bet %s could not be tracked", bet.get("id"))
    return rows


def _late_sports(session: Session, rows: list[dict], now: datetime) -> set[str]:
    """Deportes con algún partido de las últimas 48 h que ya debería haber acabado y sigue sin marcador."""
    late = set()
    for live in (leg["live"] for row in rows for leg in row["legs"] if leg["live"]):
        game = session.get(Game, live["game_id"])
        start = game.start_time.replace(tzinfo=UTC)
        ended = start + tracking.GAME_LENGTH.get(game.sport, timedelta(hours=2)) <= now < start + tracking.NO_STATS_VOID
        if game.home_score is None and ended:
            late.add(game.sport)
    return late


def track(now: datetime | None = None) -> int:
    """Enlaza y califica las selecciones de las apuestas pendientes; manda al Worker solo las que cambian (cuántas)."""
    now = now or datetime.now(UTC)
    bets = worker.own_legs()
    if not bets:
        return 0
    with SessionLocal() as s:
        rows = _relink(s, bets, now)
        late = _late_sports(s, rows, now)
    if "nba" in late:  # las mismas descargas que cloud.settle_now
        _step(espn_nba.sync_recent, 1, 0)
    if "football" in late:
        _step(espn_football.sync_range, now.date() - timedelta(days=1), now.date())
    if late:
        with SessionLocal() as s:
            rows = _relink(s, bets, now)
    old = {bet["id"]: bet["legs"] for bet in bets}
    # solo llegan pendientes: un resultado siempre es nuevo
    changed = [row for row in rows if row["result"] or row["legs"] != old[row["id"]]]
    return len(changed) if worker.save_own_legs(changed) else 0
