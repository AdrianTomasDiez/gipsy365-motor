"""Picks en sombra: los que daría la regla de rachas en mercados que aún no son picks (P+R, P+A, R+A y triples).

No se publican: se guardan en un CSV para ver cómo habrían ido (08/12/2026).
    uv run python -m bet321.sombra guardar archivo.csv   (antes de los partidos)
    uv run python -m bet321.sombra resolver archivo.csv  (después: rellena resultado y valor)
    uv run python -m bet321.sombra top                   (balance del pick nº1 de cada jornada, NBA y fútbol)
Con DATABASE_URL apuntando a una copia de la base real (ver «Cómo hacer cosas habituales»).
"""

import csv
import sys
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import select

from bet321 import picks
from bet321.db import SessionLocal
from bet321.models import Game, PlayerGameStats
from bet321.notify.card import hit, stat_value

TRIAL = {"combos": ("player_points_rebounds", "player_points_assists", "player_rebounds_assists"),
         "triples": ("player_threes",)}  # fmt: skip
MADRID = ZoneInfo("Europe/Madrid")


def passes(a: dict, n_games: int, markets: tuple[str, ...]) -> bool:
    """picks.is_pick con otros mercados."""
    pct = picks._pct(a)
    return (a["game"]["sport"] == "nba" and a["market"] in markets
            and picks.MIN_PRICE <= a["price"] <= picks.PROP_MAX_PRICE and n_games >= picks.MIN_GAMES
            and picks.PROP_L5 <= pct["L5"] < 1 and pct["L20"] >= picks.PROP_L20
            and picks.beats_sharp(a["price"], a.get("sharp_prob")))  # fmt: skip


def save(path: str) -> int:
    now, out = datetime.now(UTC), []
    with SessionLocal() as s:
        rows = list(picks.prop_rows(s, "nba", timedelta(hours=48)))
    for kind, markets in TRIAL.items():
        best = {}  # uno por jugador y partido, como los picks
        for a, n in rows:
            k = (a["game"]["id"], a["player"]["id"])
            if passes(a, n, markets) and (k not in best or picks.rank_l20(a) > picks.rank_l20(best[k])):
                best[k] = a
        seen = {}
        for a in sorted(best.values(), key=lambda p: -picks.rank_l20(p)):
            start = datetime.fromisoformat(a["game"]["start_time"]).astimezone(MADRID)
            day = (start - timedelta(hours=12)).date()  # las madrugadas cuentan como la noche anterior
            seen[day] = seen.get(day, 0) + 1
            r = {k: f"{h}/{m}" for k, h, m in a["rates"]}
            out.append({
                "tipo": kind, "jornada": day.isoformat(), "top10": seen[day] <= 10, "game_id": a["game"]["id"],
                "partido": f"{a['game']['away']['name']} @ {a['game']['home']['name']}",
                "inicio_madrid": start.strftime("%d/%m %H:%M"), "player_id": a["player"]["id"],
                "jugador": a["player"]["name"], "mercado": a["market"], "stat": a["stat"], "lado": a["side"],
                "linea": a["line"], "cuota": a["price"], "casa": a["bookmaker"],
                "cuota_minima": round(a["price"] / (1 + picks.RULE_ROI), 2), "L5": r["L5"], "L10": r["L10"],
                "L20": r["L20"], "prob_estadisticas": round(a["prob"], 3), "guardado_utc": now.strftime("%Y-%m-%d %H:%M"),
                "resultado": "", "valor": "",
            })  # fmt: skip
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(out[0]) if out else ["tipo"], delimiter=";")
        w.writeheader()
        w.writerows(out)
    return len(out)


def outcome(row: dict, stats: dict | None, final: bool) -> tuple[str, str]:
    """(resultado, valor): win/loss; void si el partido acabó y el jugador no jugó; vacío si aún no se sabe."""
    if stats is None:
        return ("void", "") if final else ("", "")
    value = stat_value(stats, row["stat"])
    return ("win" if hit(value, row["lado"], float(row["linea"])) else "loss"), f"{value:g}"


def settle(path: str) -> dict:
    with open(path, encoding="utf-8") as f:
        rows = list(csv.DictReader(f, delimiter=";"))
    with SessionLocal() as s:
        for row in rows:
            game = s.get(Game, int(row["game_id"]))
            st = s.scalar(select(PlayerGameStats).where(PlayerGameStats.game_id == game.id,
                                                        PlayerGameStats.player_id == int(row["player_id"])))  # fmt: skip
            played = st and (st.minutes is None or st.minutes > 0)
            row["resultado"], row["valor"] = outcome(row, st.stats if played else None, game.home_score is not None)
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]), delimiter=";")
        w.writeheader()
        w.writerows(rows)
    summary = {}
    for row in rows:
        if row["resultado"] in ("win", "loss"):
            key = (row["tipo"], row["top10"] == "True")
            n, units = summary.get(key, (0, 0.0))
            summary[key] = (n + 1, units + (float(row["cuota"]) - 1 if row["resultado"] == "win" else -1))
    return summary


if __name__ == "__main__":
    cmd, path = sys.argv[1], (sys.argv[2:] or [""])[0]
    if cmd == "top":  # balance del pick nº1 (el premium) de cada jornada, NBA y fútbol
        from bet321.db import SessionLocal
        from bet321.tracking import top_record

        with SessionLocal() as s:
            for sport, r in top_record(s).items():
                roi = f"{r['roi']:+.1%}" if r["roi"] is not None else "—"
                print(f"{sport}: {r['n']} liquidados, {r['won']}-{r['lost']}, {r['units']:+.2f} u, yield {roi}")
    elif cmd == "guardar":
        print(save(path), "picks en sombra guardados")
    else:
        for (kind, top), (n, units) in sorted(settle(path).items()):
            print(f"{kind}{' (los 10 primeros)' if top else ' (resto)'}: {n} resueltos, {units:+.2f} u")
