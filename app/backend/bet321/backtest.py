"""Backtester walk-forward sin fuga de datos temporal para props NBA.

Uso: python -m bet321.backtest [--days 30] [--min-ev 0.0]
"""

import argparse
import json
from collections import defaultdict
from collections.abc import Collection
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from bet321.notify.card import stat_value
from bet321.odds_api import PROP_STATS
from bet321.analysis.value import SHARP, SPANISH_BOOKS, devig, fair_probs, net_price
from bet321.db import get_session
from bet321.models import Game, Odds, Player, PlayerGameStats, Team
from bet321.picks import analyze, is_pick


def _naive(dt: datetime) -> datetime:
    return dt.astimezone(UTC).replace(tzinfo=None) if dt.tzinfo else dt


def _season_for(dt: datetime) -> str:
    y = dt.year if dt.month >= 10 else dt.year - 1
    return f"{y}-{str(y + 1)[-2:]}"


def _defense_before(
    rows: list[tuple[Game, PlayerGameStats]], before: datetime, stat: str, season: str
) -> dict[int, float]:
    """Media de stat concedida por cada equipo usando solo partidos anteriores a `before`."""
    by_team_game: dict[tuple[int, int], float] = defaultdict(float)
    for g, s in rows:
        if _naive(g.start_time) >= before or _season_for(_naive(g.start_time)) != season:
            continue
        opp = g.away_team_id if s.team_id == g.home_team_id else g.home_team_id
        by_team_game[(opp, g.id)] += stat_value(s.stats, stat)
    totals: dict[int, list[float]] = defaultdict(list)
    for (team_id, _), val in by_team_game.items():
        totals[team_id].append(val)
    return {tid: sum(vals) / len(vals) for tid, vals in totals.items() if vals}


def _player_history_before(
    stats_rows: list[tuple[Game, PlayerGameStats]],
    teams: dict[int, Team],
    player_id: int,
    before: datetime,
) -> list[dict]:
    """Historial del jugador estrictamente anterior a `before`, del más reciente al más antiguo."""
    out = []
    for g, s in stats_rows:
        if s.player_id != player_id or _naive(g.start_time) >= before:
            continue
        home = s.team_id == g.home_team_id
        opp_id = g.away_team_id if home else g.home_team_id
        opp = teams.get(opp_id)
        out.append({
            "game_id": g.id,
            "date": _naive(g.start_time).isoformat(),
            "season": _season_for(_naive(g.start_time)),
            "home": home,
            "opponent": {"id": opp_id, "name": opp.name if opp else str(opp_id)},
            "team_id": s.team_id,
            "minutes": s.minutes,
            "stats": s.stats,
        })
    out.sort(key=lambda x: x["date"], reverse=True)
    return out


def _close_prob_for(
    odds_rows: list[Odds], market: str, player_id: int, line: float, sent_at: datetime, start: datetime, side: str
) -> float | None:
    """Probabilidad justa de cierre estrictamente posterior a `sent_at` y anterior a `start`."""
    post = [
        o for o in odds_rows
        if o.market == market and o.player_id == player_id and o.line == line
        and sent_at < _naive(o.fetched_at) < start
    ]
    if not post:
        return None
    last_at: dict[str, datetime] = {}
    for o in post:
        ft = _naive(o.fetched_at)
        if o.bookmaker not in last_at or ft > last_at[o.bookmaker]:
            last_at[o.bookmaker] = ft
    books: dict[str, dict[str, float]] = {}
    for o in post:
        if _naive(o.fetched_at) == last_at[o.bookmaker]:
            books.setdefault(o.bookmaker, {})[o.side] = net_price(o.bookmaker, o.price)
    sides = ["over", "under"]
    if SHARP in books and all(s in books[SHARP] for s in sides):
        return devig(books[SHARP])[side]
    fair, _ = fair_probs(books, sides)
    return fair[side] if fair else None


def run_backtest(
    session: Session,
    days: int | None = None,
    min_ev: float = 0.0,
    allowed_books: Collection[str] = SPANISH_BOOKS,
) -> dict:
    """Ejecuta una simulación walk-forward estricta (cero fuga futura) sobre partidos NBA finalizados."""
    teams = {t.id: t for t in session.scalars(select(Team)).all()}
    players = {p.id: p for p in session.scalars(select(Player)).all()}
    games = session.scalars(
        select(Game).where(Game.sport == "nba", Game.home_score.is_not(None)).order_by(Game.start_time.asc())
    ).all()
    if not games:
        return {"n_picks": 0, "wins": 0, "losses": 0, "pushes": 0, "roi": 0.0, "units": 0.0, "by_market": {}}

    cutoff = _naive(games[-1].start_time) - timedelta(days=days) if days else None
    all_stats = session.execute(
        select(Game, PlayerGameStats)
        .join(PlayerGameStats, PlayerGameStats.game_id == Game.id)
        .where(Game.sport == "nba", Game.home_score.is_not(None))
    ).all()
    actual_by_game = {(s.game_id, s.player_id): s for _, s in all_stats}

    picks_out: list[dict] = []
    for g in games:
        start = _naive(g.start_time)
        if cutoff and start < cutoff:
            continue
        season = _season_for(start)
        game_dict = {
            "id": g.id,
            "sport": g.sport,
            "league": g.league,
            "start_time": start.isoformat(),
            "home": {"id": g.home_team_id, "name": teams[g.home_team_id].name if g.home_team_id in teams else ""},
            "away": {"id": g.away_team_id, "name": teams[g.away_team_id].name if g.away_team_id in teams else ""},
        }
        g_odds = session.scalars(
            select(Odds).where(Odds.game_id == g.id, Odds.fetched_at < start).order_by(Odds.fetched_at.asc())
        ).all()
        if not g_odds:
            continue

        # Agrupar en ventanas de 15 min (simulando las pasadas en vivo, sin mirar cuotas futuras)
        snapshots: list[tuple[datetime, list[Odds]]] = []
        for o in g_odds:
            ft = _naive(o.fetched_at)
            if not snapshots or ft > snapshots[-1][0] + timedelta(minutes=15):
                snapshots.append((ft, [o]))
            else:
                snapshots[-1][1].append(o)

        def_cache: dict[str, dict[int, float]] = {}
        hist_cache: dict[int, list[dict]] = {}
        taken_players: set[int] = set()

        for snap_at, snap in snapshots:
            grouped: dict[tuple[str, int, float], dict[str, dict[str, float]]] = defaultdict(lambda: defaultdict(dict))
            for o in snap:
                if o.market in PROP_STATS and o.player_id and o.line is not None and o.side in ("over", "under"):
                    grouped[(o.market, o.player_id, o.line)][o.bookmaker][o.side] = net_price(o.bookmaker, o.price)

            for (market, pid, line), books in grouped.items():
                if pid in taken_players:
                    continue
                stat = PROP_STATS[market]
                if stat not in def_cache:
                    def_cache[stat] = _defense_before(all_stats, start, stat, season)
                if pid not in hist_cache:
                    hist_cache[pid] = _player_history_before(all_stats, teams, pid, start)
                history = hist_cache[pid]
                if len(history) < 10:
                    continue
                team_id = history[0]["team_id"]
                p_obj = players.get(pid)
                fair, _ = fair_probs(books, ["over", "under"])
                sharp_book = books.get(SHARP)
                sharp_prob = devig(sharp_book) if sharp_book and all(s in sharp_book for s in ("over", "under")) else None
                for side_name in ("over", "under"):
                    prices = [
                        {"bookmaker": b, "price": vals[side_name]}
                        for b, vals in books.items()
                        if b in allowed_books and side_name in vals
                    ]
                    if not prices:
                        continue
                    best = max(prices, key=lambda x: x["price"])
                    side_dict = {
                        "side": side_name,
                        "best": best,
                        "prices": prices,
                        "fair_prob": fair[side_name] if fair else None,
                        "sharp_prob": sharp_prob[side_name] if sharp_prob else None,
                        "label": side_name,
                    }
                    mkt_dict = {
                        "market": market,
                        "line": line,
                        "player": {"id": pid, "name": p_obj.name if p_obj else str(pid)},
                    }
                    a = analyze(game_dict, mkt_dict, side_dict, history, team_id, stat, season, def_cache[stat])
                    if not a or not is_pick(a, len(history)):
                        continue
                    if a["prob"] * a["price"] - 1 < min_ev:
                        continue
                    actual = actual_by_game.get((g.id, pid))
                    if not actual:
                        continue
                    val = stat_value(actual.stats, stat)
                    if val == line:
                        res, unit = "push", 0.0
                    elif (val > line) if side_name == "over" else (val < line):
                        res, unit = "win", a["price"] - 1.0
                    else:
                        res, unit = "loss", -1.0
                    c_prob = _close_prob_for(g_odds, market, pid, line, snap_at, start, side_name)
                    clv = round(a["price"] * c_prob - 1, 4) if c_prob else None
                    taken_players.add(pid)
                    picks_out.append({
                        "game_id": g.id,
                        "market": market,
                        "player": mkt_dict["player"]["name"],
                        "side": side_name,
                        "line": line,
                        "price": a["price"],
                        "prob": a["prob"],
                        "result": res,
                        "unit": unit,
                        "clv": clv,
                    })
                    break

    settled = [p for p in picks_out if p["result"] != "push"]
    wins = sum(1 for p in settled if p["result"] == "win")
    losses = len(settled) - wins
    pushes = len(picks_out) - len(settled)
    units = round(sum(p["unit"] for p in picks_out), 2)
    clvs = [p["clv"] for p in picks_out if p["clv"] is not None]
    brier = (
        round(sum((p["prob"] - (1.0 if p["result"] == "win" else 0.0)) ** 2 for p in settled) / len(settled), 4)
        if settled else None
    )
    by_market: dict[str, dict] = {}
    for p in picks_out:
        m = by_market.setdefault(p["market"], {"n": 0, "wins": 0, "units": 0.0})
        m["n"] += 1
        m["wins"] += 1 if p["result"] == "win" else 0
        m["units"] = round(m["units"] + p["unit"], 2)

    return {
        "n_picks": len(picks_out),
        "wins": wins,
        "losses": losses,
        "pushes": pushes,
        "hit_rate": round(wins / len(settled), 4) if settled else 0.0,
        "expected_prob": round(sum(p["prob"] for p in settled) / len(settled), 4) if settled else 0.0,
        "roi": round(units / len(settled), 4) if settled else 0.0,
        "units": units,
        "avg_clv": round(sum(clvs) / len(clvs), 4) if clvs else None,
        "clv_n": len(clvs),
        "brier_score": brier,
        "by_market": by_market,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Backtest walk-forward sin fuga temporal (NBA props)")
    parser.add_argument("--days", type=int, default=None, help="Evaluar últimos N días")
    parser.add_argument("--min-ev", type=float, default=0.0, help="EV mínimo requerido")
    args = parser.parse_args()
    with next(get_session()) as session:
        print(json.dumps(run_backtest(session, days=args.days, min_ev=args.min_ev), indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
