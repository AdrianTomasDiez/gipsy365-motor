import json
import logging
import os
import time
from datetime import UTC, datetime
from urllib.parse import quote, urlencode
from zoneinfo import ZoneInfo

import httpx

from bet321 import links

log = logging.getLogger(__name__)
logging.getLogger("httpx").setLevel(logging.WARNING)  # httpx registra la URL, y la del webhook lleva el token

VALUE, SUREBET, ERROR, SUMMARY = 0x22C55E, 0x3B82F6, 0xEF4444, 0x737373
FOOTER = {"text": "+18 · La ludopatía es un riesgo del juego · juegoseguro.es"}
GAME_URL = "http://localhost:5173/?view=games&game={}"
BATCH = 10  # máximo de embeds por mensaje de Discord
LEAGUES = {"nba": "NBA", "laliga": "LaLiga", "ucl": "Champions League"}
MARKETS = {"h2h": "Ganador", "h2h_2up": "Ganador 2Up (pago anticipado)", "spreads": "Hándicap", "totals": "Más/menos",
           "team_totals_home": "Goles del local", "team_totals_away": "Goles del visitante"}
PROPS = {
    "player_points": "Puntos", "player_rebounds": "Rebotes", "player_assists": "Asistencias",
    "player_threes": "Triples", "player_points_rebounds_assists": "Puntos+rebotes+asistencias",
    "player_points_rebounds": "Puntos+rebotes", "player_points_assists": "Puntos+asistencias",
    "player_rebounds_assists": "Rebotes+asistencias",
    "player_steals": "Robos", "player_blocks": "Tapones",
    "player_goals": "Goles", "player_shots_on_target": "Tiros a puerta", "player_fouls": "Faltas",
    "player_cards": "Tarjetas",
}  # fmt: skip


def market_label(market: str, player: dict | None) -> str:
    if player:
        return f"{PROPS.get(market, market)} de {player['name']}"
    return MARKETS.get(market, market)


def match(game: dict) -> str:
    return f"{game['home']['name']} – {game['away']['name']}"


def match_url(item: dict) -> str | None:
    """Enlace directo al partido en la casa del aviso/pick cuando conocemos su id externo."""
    ids = (item.get("game") or {}).get("external_ids")
    return item.get("url") or links.bet_url(item.get("bookmaker"), ids)


def _base(title: str, color: int, item: dict) -> dict:
    game = item["game"]
    ts = int(datetime.fromisoformat(game["start_time"]).timestamp())
    url = match_url(item)
    fields = [
        {"name": "Partido", "value": f"{match(game)} · {LEAGUES.get(game['league'], game['league'])}"},
        {"name": "Inicio", "value": f"<t:{ts}:f> (<t:{ts}:R>)"},
        {"name": "Mercado", "value": market_label(item["market"], item["player"])},
    ]
    if url:
        what = "Apostar en {} (apuesta ya en el boleto)" if "coupon=" in url else "Abrir partido en {}"
        fields.append({"name": "Enlace directo", "value": f"[{what.format(item['bookmaker'])}]({url})"})
    if fetched := item.get("fetched_at"):
        fts = int(fetched.replace(tzinfo=UTC).timestamp()) if fetched.tzinfo is None else int(fetched.timestamp())
        # fecha y hora fijas (Discord las pinta en la hora de quien lo lee): horas después se sabe de cuándo es la cuota
        fields.append({"name": "Cuota vista", "value": f"{item['price']:.2f} en {item['bookmaker']} · <t:{fts}:f> (<t:{fts}:R>)".replace(".", ",", 1), "inline": True})
    return {
        "title": title, "color": color, "url": url or GAME_URL.format(game["id"]), "footer": FOOTER,
        "fields": fields,
    }  # fmt: skip


def _pct(x: float, sign: bool = False) -> str:
    return (f"{x:+.1%}" if sign else f"{x:.1%}").replace(".", ",")


def _price(x: float) -> str:
    return f"{x:.2f}".replace(".", ",")


def bet_embed(bet: dict, error: bool = False) -> dict:
    """Aviso de value (o error de cuota) con el mismo lenguaje que un pick: apuesta, cuota y ventaja."""
    title = "🚨 Posible error de cuota" if error else "💎 Apuesta de valor"
    name = bet["player"]["name"] if bet["player"] else match(bet["game"])
    embed = _base(f"{title} · {name}", ERROR if error else VALUE, bet)
    embed["description"] = (
        f"**{copy_line(bet)}**\n\n"
        f"La cuota le da un {_pct(1 / bet['price'])}; el consenso de {bet['n_books']} casas, "
        f"un **{_pct(1 / bet['fair_price'])}** (cuota justa {_price(bet['fair_price'])}). "
        f"Ventaja: **{_pct(bet['ev'], True)}**."
    )
    if error:
        embed["description"] += "\nCuota anómala: la casa puede anularla como «error palpable»."
    elif bet["market"] == "h2h_2up":
        embed["description"] += "\n2Up: también cobras si tu equipo se pone 2 goles arriba. El EV es un mínimo: el real es mayor."
    embed["fields"] += [
        {"name": "Selección", "value": bet["label"], "inline": True},
        {"name": "Casa", "value": bet["bookmaker"], "inline": True},
        {"name": "Cuota", "value": _price(bet["price"]), "inline": True},
        {"name": "Cuota justa", "value": _price(bet["fair_price"]), "inline": True},
        {"name": "Prob. casa", "value": _pct(1 / bet["price"]), "inline": True},
        {"name": "Prob. consenso", "value": _pct(1 / bet["fair_price"]), "inline": True},
        {"name": "Ventaja (EV)", "value": _pct(bet["ev"], True), "inline": True},
        {"name": "Casas", "value": str(bet["n_books"]), "inline": True},
    ]  # fmt: skip
    return embed


PICK = 0x8B5CF6
# colores de cada casa para la tarjeta (fondo, texto): solo el nombre, sin logos
BOOK_COLORS = {
    "Bet365": ((2, 123, 91), (255, 223, 27)), "Winamax": ((227, 0, 27), (255, 255, 255)),
    "Betway": ((0, 0, 0), (0, 168, 38)), "bwin": ((0, 0, 0), (255, 204, 0)),
    "Betfair Sportsbook": ((255, 184, 12), (0, 0, 0)), "LeoVegas": ((255, 102, 0), (255, 255, 255)),
    "Paf": ((0, 150, 136), (255, 255, 255)), "Kirolbet": ((0, 122, 61), (255, 255, 255)),
}  # fmt: skip
STAT_SHORT = {
    "player_points": "puntos", "player_rebounds": "rebotes", "player_assists": "asistencias", "player_threes": "triples",
    "player_points_rebounds_assists": "PRA", "player_steals": "robos", "player_blocks": "tapones",
    "player_points_rebounds": "puntos+rebotes", "player_points_assists": "puntos+asistencias",
    "player_rebounds_assists": "rebotes+asistencias",
    "player_goals": "goles", "player_shots_on_target": "tiros a puerta", "player_fouls": "faltas", "player_cards": "tarjetas",
}  # fmt: skip


def _n(x: float) -> str:
    return f"{x:g}".replace(".", ",")


def bet_text(pick: dict) -> str:
    """La apuesta en una línea corta: "−3,5 rebotes Kris Murray", "Hawks +4,5", "+203,5 puntos DET–ORL"."""
    game, side, line, market = pick["game"], pick.get("bet_side", pick["side"]), pick.get("bet_line", pick["line"]), pick["market"]
    sign = "+" if side == "over" else "−"
    if pick["player"]:
        return f"{sign}{_n(line)} {STAT_SHORT.get(market, market)} {pick['player']['name']}"
    home, away = game["home"], game["away"]
    if market in ("h2h", "h2h_2up"):
        return "Empate" if side == "draw" else f"Gana {(home if side == 'home' else away)['name']}"
    if market == "spreads":
        hcap = line if side == "home" else -line
        return f"{(home if side == 'home' else away)['name']} {'+' if hcap > 0 else '−'}{_n(abs(hcap))}"
    if market in ("team_totals_home", "team_totals_away"):
        team = home if market == "team_totals_home" else away
        return f"{sign}{_n(line)} goles {team['name']}"
    unit = "puntos" if game["sport"] == "nba" else "goles"
    return f"{sign}{_n(line)} {unit} {home['short_name']}–{away['short_name']}"


def units_text(units: float) -> str:
    return f"{_n(units)} u"


def copy_line(pick: dict) -> str:
    """Lista para copiar y pegar (Twitter, un amigo): "−3,5 rebotes Kris Murray @ 2,05 (Betway) · 1 u"."""
    units = f" · {units_text(pick['units'])}" if pick.get("units") else ""
    return f"{bet_text(pick)} @ {pick['price']:.2f}".replace(".", ",") + f" ({pick['bookmaker']}){units}"


def pick_title(pick: dict) -> str:
    """Título de la publicación del foro: "+13,5 puntos Kelly Oubre Jr. · 2,60 LeoVegas · 1,5 u"."""
    units = f" · {units_text(pick['units'])}" if pick.get("units") else ""
    price = f"{pick['price']:.2f}".replace(".", ",")  # la coma solo en la cuota: "Jr." se queda como está
    return f"{bet_text(pick)} · {price} {pick['bookmaker']}{units}"


def pick_embed(pick: dict) -> dict:
    """Lo sencillo del pick (la publicación): apuesta, probabilidades, partido, stake y otras casas."""
    from bet321.notify.card import hit_count  # perezoso: card importa este módulo
    from bet321.tracking import conservative_prob  # perezoso: tracking importa este módulo

    k, n = hit_count(pick["games"], pick["stat"], pick["side"], pick["line"])
    embed = _base(f"Pick · {pick['player']['name'] if pick['player'] else pick['title']}", PICK, pick)
    low = f"{1 / conservative_prob(pick):.2f}".replace(".", ",")
    embed["description"] = (  # la primera línea es la apuesta lista para copiar y pegar
        f"**{copy_line(pick)}**\n\n"
        f"Lo cumple en **{k} de sus últimos {n} partidos**. La cuota le da un {pick['implied']:.0%}.\n"
        f"## Cuota mínima: {low}\nPor debajo ya no tiene valor: no la apuestes."
    )
    if pick.get("units"):  # solo unidades: cada uno tiene su banca (sus euros, en su canal de balance)
        embed["fields"].append({"name": "Stake recomendado", "value": f"**{units_text(pick['units'])}**", "inline": True})
    if pick.get("alternatives"):
        alt = " · ".join(f"{a['price']:.2f} en {a['bookmaker']}" for a in pick["alternatives"])
        embed["fields"].append({"name": "También en", "value": alt, "inline": True})
    embed["fields"].append({"name": "¿La apuestas?", "value": f"Reacciona con {PLACED} antes de que empiece el partido y la apunto en tu banca."})
    return embed


def pick_details_embed(pick: dict) -> dict:
    """Los detalles, dentro de la publicación: estadísticas, rival y por qué puede salir o fallar."""
    lines = [f"• {s}" for s in pick["insights"]]
    if (opp := pick["opponent"]) is not None:
        lines.append(f"• {opp['name']} es el {opp['rank']}.º de {opp['of']} que más {PROPS.get(pick['market'], '').lower()} concede.")
    fields = [{"name": name, "value": "\n".join(f"• {r}" for r in pick[key])}
              for name, key in (("Por qué puede salir", "pros"), ("Por qué puede fallar", "cons")) if pick.get(key)]  # fmt: skip
    return {"title": "Detalles del pick", "color": PICK, "description": "\n".join(lines) or None, "fields": fields, "footer": FOOTER}


RESULT_ES = {"win": "Ganado", "loss": "Perdido", "push": "Devuelto", "void": "Nulo (no jugó)"}


def _eur(x: float, sign: bool = False) -> str:
    return (f"{x:+.2f}" if sign else f"{x:.2f}").replace(".", ",") + " €"


def results_embed(pairs: list, bank: float | None, name: str) -> dict:
    """Resultados de las apuestas de una persona: [(PickBet, PickLog)]. En euros si los lleva; si no, en unidades."""
    from bet321.tracking import euros_profit, units_profit  # perezoso: tracking importa este módulo

    euros = bank is not None
    lines = []
    for bet, lg in pairs:
        value = "" if lg.value is None else f" ({lg.value:g})"
        money = _eur(euros_profit(bet, lg), True) if euros else _u(units_profit(lg))
        lines.append(f"**{RESULT_ES[lg.result]}** · {lg.bet or lg.title}{value} · {_n(lg.units)} u · {money}")
    total = sum(euros_profit(b, lg) for b, lg in pairs) if euros else sum(units_profit(lg) for _, lg in pairs)
    color = VALUE if total > 0 else ERROR if total < 0 else SUMMARY
    footer = f"Banca de {name}: {_eur(bank)}" if euros else f"{name}: seguimiento en unidades"
    return {"title": f"Tus apuestas · {_eur(total, True) if euros else _u(total)}", "color": color,
            "description": "\n".join(lines)[:4000], "footer": {"text": f"{footer} · " + FOOTER["text"]}}


RESULT_ICON = {"win": "✅", "loss": "❌", "push": "➖", "void": "➖"}


def _u(x: float) -> str:
    return f"{x:+.2f} u".replace(".", ",")


EUR_PER_UNIT = 10  # euros de ejemplo en el historial público: bank de 1.000 €, 1 u = 1 % (cada uno tiene la suya)


def eur10(x: float) -> str:
    """Unidades a euros del historial: +4,2 u -> "+42 €"."""
    return f"{round(x * EUR_PER_UNIT, 1):+g}".replace(".", ",") + " €"


def _ue(x: float) -> str:
    return f"{_u(x)} ({eur10(x)})"


TWEET_MAX = 280
TWEET_TAGS = {"nba": "#NBA #apuestas", "football": "#futbol #apuestas"}  # solo dos: cada uno quita sitio a los picks
TWEET_STAT = {  # abreviaturas de los tweets de picks, como los publica el usuario
    "player_points": "pts", "player_rebounds": "reb", "player_assists": "ast", "player_threes": "triples",
    "player_points_rebounds_assists": "PRA", "player_steals": "robos", "player_blocks": "tapones",
    "player_points_rebounds": "PR", "player_points_assists": "PA", "player_rebounds_assists": "RA",
    "player_goals": "goles", "player_shots_on_target": "tiros a puerta", "player_fouls": "faltas", "player_cards": "tarjetas",
}  # fmt: skip
TWEET_CARDS = 9  # Discord admite 10 adjuntos por mensaje: el resumen y 9 tarjetas


def tweet_pick_line(pick: dict) -> str:
    """ "🎯 Ausar Thompson -25.5 PRA @ 1.96 (1U)": nombre, línea, estadística, cuota y unidades (con punto)."""
    units = f"{pick['units']:g}U" if pick.get("units") else ""
    if pick.get("player"):
        sign = "-" if pick["side"] == "under" else "+"
        what = f"{pick['player']['name']} {sign}{pick['line']:g} {TWEET_STAT.get(pick['market'], pick['market'])}"
    else:
        what = bet_text(pick).replace("−", "-").replace(",", ".")  # como las de jugador: punto decimal
    return f"🎯 {what} @ {pick['price']:.2f}" + (f" ({units})" if units else "")


def pick_tweet(title: str, lines: list[str]) -> str:
    """Un tweet de picks: "🚨 PICKS NBA (01/12) 🚨 👇", una línea por pick (tweet_pick_line) y los hashtags."""
    return f"🚨 {title} 🚨 👇\n\n" + "\n".join(lines) + "\n\n" + TWEET_TAGS["nba" if "NBA" in title else "football"]


def with_tags(text: str, sport: str) -> str:
    """El texto con los hashtags de su deporte, si caben."""
    tagged = f"{text}\n\n{TWEET_TAGS[sport]}"
    return tagged if tweet_len(tagged) <= TWEET_MAX else text


def human_pick_tweet(picks: list[dict]) -> str:
    """Versión más natural para copiar y pegar en X sin parecer un bot (≤ 280 caracteres)."""
    if not picks:
        return ""
    lead = max(picks, key=lambda p: p.get("edge", 0))
    sport = "NBA" if lead["game"]["sport"] == "nba" else "fútbol"
    who = lead["player"]["name"] if lead.get("player") else (lead.get("title") or match(lead["game"]))
    what = bet_text(lead).replace("−", "-").replace(",", ".")
    if lead.get("player") and who in what:
        what = what.replace(who, "").strip()
    reason = next((r for r in (lead.get("reasons") or []) if r), "")
    reason_txt = f" ({reason[0].lower() + reason[1:]})" if reason else ""
    extra = f" + {len(picks) - 1} más en la imagen" if len(picks) > 1 else ""
    head = f"Ojo a lo que deja hoy la jornada de {sport} 👀\n\n"
    body = f"Nos gusta mucho {who} {what} @ {lead['price']:.2f}{reason_txt}{extra}."
    tail = "\n\nTodas las líneas y estadísticas gratis en mi perfil 👇"
    text = head + body + tail
    if tweet_len(text) > TWEET_MAX and reason_txt:
        text = head + f"Nos gusta mucho {who} {what} @ {lead['price']:.2f}{extra}." + tail
    return text


def tweet_len(text: str) -> int:
    """Longitud como la cuenta X/Twitter: los emojis y caracteres fuera de lo latino básico valen 2."""
    return sum(1 if ord(ch) <= 0x10FF or 0x2000 <= ord(ch) <= 0x200D or 0x2010 <= ord(ch) <= 0x201F
               or 0x2032 <= ord(ch) <= 0x2037 else 2 for ch in text)  # fmt: skip


def score(won: int, lost: int) -> str:
    return f"✅ {won} acierto{'s' * (won != 1)} · ❌ {lost} fallo{'s' * (lost != 1)}"


def tweet_text(logs: list, day_label: str) -> str:
    """Texto para publicar en X con la imagen del resumen: solo el día (el mes va en el calendario); cabe en 280."""
    from bet321.tracking import units_profit  # perezoso: tracking importa este módulo (card)

    won, lost = sum(lg.result == "win" for lg in logs), sum(lg.result == "loss" for lg in logs)
    day = sum(units_profit(lg) for lg in logs)
    lines = [f"📊 Resumen Gipsy365 · Jornada {day_label}", "", score(won, lost), f"💰 {_ue(day)}"]
    if best := max((lg for lg in logs if lg.result == "win"), key=units_profit, default=None):
        price = f"{best.price:.2f}".replace(".", ",")
        lines.append(f"🔥 {best.bet or best.title} @ {price} ({_u(units_profit(best))})")
    lines += ["", "#NBA #apuestas"]
    text = "\n".join(lines)
    while tweet_len(text) > TWEET_MAX and len(lines) > 4:  # sobra: fuera primero los hashtags y luego el mejor pick
        lines.pop(-1 if lines[-1].startswith("#") else 4)
        text = "\n".join(lines).rstrip()
    return text


def period_text(logs: list, title: str) -> str:
    """Cierre de una semana o un mes en #historial (logs por orden de inicio): aciertos, balance, cuota media, CLV,
    la mejor apuesta y la mejor racha."""
    from bet321.tracking import units_profit  # perezoso: tracking importa este módulo (card)

    decided = [lg for lg in logs if lg.result in ("win", "loss")]
    won = sum(lg.result == "win" for lg in decided)
    units, staked = sum(units_profit(lg) for lg in logs), sum(lg.units for lg in decided)
    lines = [f"📊 Gipsy365 · {title}", "", score(won, len(decided) - won)
             + (f" ({won / len(decided):.0%})" if decided else ""),
             f"💰 {_ue(units)}" + (f" · ROI {units / staked:+.1%}".replace(".", ",") if staked else "")]  # fmt: skip
    if decided:
        lines.append(f"🎯 Cuota media {sum(lg.price for lg in decided) / len(decided):.2f}".replace(".", ","))
    if clvs := [x for lg in logs if (x := lg.price_clv) is not None]:
        lines.append(f"📈 CLV {sum(clvs) / len(clvs):+.1%} · {sum(c > 0 for c in clvs)} de {len(clvs)} batieron al cierre".replace(".", ","))
    if best := max((lg for lg in decided if lg.result == "win"), key=units_profit, default=None):
        price = f"{best.price:.2f}".replace(".", ",")
        lines.append(f"🔥 Mejor: {best.bet or best.title} @ {price} ({_u(units_profit(best))})")
    streak = top = 0
    for lg in decided:
        streak = streak + 1 if lg.result == "win" else 0
        top = max(top, streak)
    if top > 1:
        lines.append(f"⚡ Mejor racha: {top} aciertos seguidos")
    return "\n".join([*lines, "", "#NBA #apuestas"])


def balance_embed(mine: dict, system: dict, title: str) -> dict:
    """mine: las apuestas de una persona (euros si los lleva; si no, unidades); system: todos los picks (unidades)."""
    decided = system["won"] + system["lost"]
    hit = f"{system['won'] / decided:.0%}" if decided else "—"
    phase = f"1 u en cada pick (1 u = 1 % de la banca) · {system['settled_total']} picks liquidados"
    result = (f"{_eur(mine['profit'], True)} ({_u(mine['units'])}) · ROI {mine['roi']:+.1%}" if mine["euros"]
              else f"{_u(mine['units'])} · ROI {mine['roi']:+.1%}")
    fields = [
        {"name": f"Apuestas de {mine['name']}", "value": f"{mine['picks']} apostadas · {mine['won']} ganadas · {mine['lost']} perdidas",
         "inline": False},
        {"name": "Resultado", "value": result, "inline": True},
    ]
    if mine["euros"]:
        fields += [{"name": "Banca", "value": f"{_eur(mine['bank'])} (empezó en {_eur(mine['start'])})", "inline": True},
                   {"name": "Unidad esta semana", "value": _eur(mine["unit"]), "inline": True}]
    fields += [
        {"name": "Todos los picks (el sistema)", "value": (
            f"{system['won']}-{system['lost']} · acierto {hit} · {_u(system['units'])} si los hubieras apostado todos"),
         "inline": False},
        {"name": "Línea de cierre (CLV)", "value": (
            f"{system['clv']:+.1%} de media · {system['clv_beat']} de {system['clv_n']} picks batieron al cierre"
            if system["clv_n"] else "Aún sin datos"), "inline": False},
        {"name": "Plan", "value": phase, "inline": True},
        {"name": "Pendientes", "value": f"{mine['pending']} tuyas · {system['pending']} en total", "inline": True},
    ]
    color = VALUE if (mine["profit"] if mine["euros"] else mine["units"]) >= 0 else ERROR
    return {"title": title, "color": color, "footer": FOOTER, "fields": fields}  # fmt: skip


def surebet_embed(arb: dict) -> dict:
    embed = _base(f"Surebet {arb['profit']:+.2%}", SUREBET, arb)
    embed["fields"] += [
        {"name": leg["label"], "value": f"{leg['bookmaker']} @ {leg['price']:.2f}\nApostar {100 * leg['stake_pct']:.2f} €",
         "inline": True}
        for leg in arb["legs"]
    ]  # fmt: skip
    embed["fields"].append({"name": "Retorno garantizado (100 €)", "value": f"{100 * (1 + arb['profit']):.2f} €"})
    return embed


GUILD_ID = "1576278777183604877"
SILENT = 1 << 12  # SUPPRESS_NOTIFICATIONS: el mensaje sale, pero el móvil no suena


def quiet(now: datetime | None = None) -> bool:
    """De noche los avisos salen en silencio: hasta las 6:00 entre semana (el usuario se levanta a esa hora) y hasta
    las 9:00 el sábado y el domingo. Los picks no: suenan a cualquier hora (22/12, el usuario se había perdido varios)."""
    madrid = (now or datetime.now(UTC)).astimezone(MADRID)
    return madrid.hour < (9 if madrid.weekday() >= 5 else 6)


def _post_raw(url: str, payload: dict, files: dict | None = None, silent: bool | None = None) -> httpx.Response | None:
    """silent: si el móvil no debe sonar; sin decirlo, depende de la hora (quiet)."""
    if quiet() if silent is None else silent:
        payload = {**payload, "flags": payload.get("flags", 0) | SILENT}
    # con imágenes, Discord pide multipart: el JSON va en payload_json y cada archivo en files[n]
    kwargs = {"data": {"payload_json": json.dumps(payload)}, "files": files} if files else {"json": payload}
    try:
        r = httpx.post(url, timeout=15, **kwargs)
        if r.status_code == 429:  # rate limit: Discord dice cuánto esperar
            time.sleep(float(r.json().get("retry_after", 1)))
            r = httpx.post(url, timeout=15, **kwargs)
    except httpx.HTTPError as e:
        log.warning("Discord webhook failed: %s", type(e).__name__)  # sin el mensaje: puede llevar la URL
        return None
    if r.is_error:
        log.warning("Discord webhook HTTP %s", r.status_code)
    return r


def _post(url: str, payload: dict, files: dict | None = None) -> bool:
    r = _post_raw(url, payload, files)
    return r is not None and r.is_success


MADRID = ZoneInfo("Europe/Madrid")
PLACED = "✅"  # la reacción con la que el usuario marca que ha apostado un pick
BOT_API = "https://discord.com/api/v10"


def send_files(url: str, content: str, images: list[tuple[str, bytes]]) -> str | None:
    """Un mensaje de texto (copiable) con imágenes adjuntas, sin embed. Devuelve su id (para borrarlo luego) o None."""
    files = {f"files[{i}]": (name, data, "image/png") for i, (name, data) in enumerate(images)}
    r = _post_raw(url + "?wait=true", {"content": content}, files or None)
    return str(r.json()["id"]) if r is not None and r.is_success else None


def edit_files(url: str, message_id: str, content: str, images: list[tuple[str, bytes]]) -> bool | None:
    """Cambia el texto y las imágenes de un mensaje de send_files. None si ya no existe."""
    payload = {"content": content, "attachments": [{"id": i, "filename": name} for i, (name, _) in enumerate(images)]}
    files = {f"files[{i}]": (name, data, "image/png") for i, (name, data) in enumerate(images)}
    kwargs = {"data": {"payload_json": json.dumps(payload)}, "files": files} if files else {"json": payload}
    try:
        r = httpx.patch(f"{url}/messages/{message_id}", timeout=15, **kwargs)
    except httpx.HTTPError as e:
        log.warning("Discord edit failed: %s", type(e).__name__)
        return False
    if r.is_error:
        log.warning("Discord edit HTTP %s", r.status_code)
    return None if r.status_code == 404 else r.is_success


def send_one(url: str, embed: dict, image: bytes | None = None, thread_name: str | None = None,
             thread_id: str | None = None, content: str | None = None, loud: bool = False) -> tuple[str, str] | None:
    """Un mensaje con un solo embed (las reacciones son por mensaje). Devuelve (canal, mensaje) o None.

    En un foro: thread_name crea una publicación (el canal devuelto es la publicación); thread_id escribe dentro.
    content: texto suelto encima del embed (p. ej. "…y 3 más en la web").
    Una publicación nueva (un pick) suena a cualquier hora, y lo de dentro, nunca; loud: que suene siempre fuera de un foro.
    """
    files = {"files[0]": ("card0.png", image, "image/png")} if image else None
    if image:
        embed = {**embed, "image": {"url": "attachment://card0.png"}}
    payload = {"embeds": [embed]} | ({"thread_name": thread_name[:100]} if thread_name else {})
    if content:
        payload["content"] = content
    query = "?wait=true" + (f"&thread_id={thread_id}" if thread_id else "")  # wait: Discord devuelve el mensaje creado
    r = _post_raw(url + query, payload, files, silent=True if thread_id else False if thread_name or loud else None)
    if r is None or not r.is_success:
        return None
    data = r.json()
    return str(data["channel_id"]), str(data["id"])


def channel_of(url: str) -> str | None:
    """Canal al que apunta un webhook (GET al propio webhook; la URL no se registra nunca)."""
    try:
        r = httpx.get(url, timeout=15)
        if r.is_success:
            return str(r.json()["channel_id"])
        log.warning("Webhook lookup HTTP %s", r.status_code)
    except (httpx.HTTPError, httpx.InvalidURL, KeyError, ValueError) as e:
        log.warning("Webhook lookup failed: %s", type(e).__name__)  # una URL mal guardada callaba #x-respuestas (18/12)
    return None


def _bot(method: str, path: str, body: dict | None = None, files: dict | None = None) -> httpx.Response | None:
    """Llamada a la API de Discord con el bot (reacciones, foros). Sin token o con error de red devuelve None.
    files: imágenes en multipart, como en _post_raw (el bot sí puede mandar botones; un webhook no)."""
    token = os.environ.get("DISCORD_BOT_TOKEN")
    if not token:
        return None
    kwargs = {"data": {"payload_json": json.dumps(body)}, "files": files} if files else {"json": body}
    try:
        r = httpx.request(method, BOT_API + path, headers={"Authorization": f"Bot {token}"}, timeout=15, **kwargs)
        if r.status_code == 429:
            time.sleep(float(r.json().get("retry_after", 1)))
            r = httpx.request(method, BOT_API + path, headers={"Authorization": f"Bot {token}"}, timeout=15, **kwargs)
    except httpx.HTTPError as e:
        log.warning("Discord bot call failed: %s", type(e).__name__)
        return None
    if r.is_error:
        log.warning("Discord bot HTTP %s on %s", r.status_code, method)
    return r


def private_chat(user: str) -> str | None:
    """Ruta de los mensajes privados del bot con esa persona (si el chat ya existe, Discord devuelve el mismo)."""
    r = _bot("POST", "/users/@me/channels", {"recipient_id": user})
    return f"/channels/{r.json()['id']}/messages" if r is not None and r.is_success else None


def tell_new_picks(user: str, posts: list[tuple[dict, tuple[str, str]]]) -> bool:
    """Un solo mensaje privado, que suena, con todos los picks (pick, (canal, mensaje)) de la pasada. 28/12: salen varios en el
    mismo minuto y el móvil solo avisaba de uno. Las apuestas van en el texto, que es lo que enseña la notificación."""
    if not posts or not (chat := private_chat(user)):
        return False
    title = "1 pick nuevo" if len(posts) == 1 else f"{len(posts)} picks nuevos"
    lines = [f"• [{pick_title(p)}](https://discord.com/channels/{GUILD_ID}/{channel}/{message})" for p, (channel, message) in posts]
    r = _bot("POST", chat, {"content": f"🔔 **{title}:** {' · '.join(bet_text(p) for p, _ in posts)}"[:2000],
                            "embeds": [{"description": "\n".join(lines)[:4096], "color": PICK}]})
    return r is not None and r.is_success


def post_in_thread(channel_id: str, text: str) -> bool:
    """Un mensaje del bot dentro de la publicación de un pick (sin cambiar su título). No suena: solo suena el pick."""
    r = _bot("POST", f"/channels/{channel_id}/messages", {"content": text[:2000], "flags": SILENT})
    return r is not None and r.is_success


def note_pick(channel_id: str, message_id: str, name: str, text: str) -> bool:
    """Cambia un pick sin borrarlo (retirado, resultado): un mensaje dentro de su publicación, sin sonido, y, en un foro, el título."""
    r = _bot("POST", f"/channels/{channel_id}/messages", {"content": text, "flags": SILENT})
    if channel_id == message_id:  # foro: la publicación es el canal del pick
        _bot("PATCH", f"/channels/{channel_id}", {"name": name[:100]})
    return r is not None and r.is_success


def delete_pick(url: str, channel_id: str, message_id: str) -> bool:
    """Quita un pick ya jugado: en el foro, su publicación entera (el bot); si no, el mensaje del canal."""
    if channel_id == message_id:  # en un foro la publicación y su primer mensaje tienen el mismo id
        r = _bot("DELETE", f"/channels/{channel_id}")
        if r is not None and r.status_code in (200, 204, 404):
            return True
        return delete_message(url, message_id, thread_id=channel_id)  # sin permiso de hilos: al menos su mensaje
    return delete_message(url, message_id)


def delete_message(url: str, message_id: str, thread_id: str | None = None) -> bool:
    """Borra un mensaje enviado con ese webhook (los picks ya jugados salen del canal de picks)."""
    try:
        r = httpx.delete(f"{url}/messages/{message_id}", params={"thread_id": thread_id} if thread_id else None, timeout=15)
    except httpx.HTTPError as e:
        log.warning("Discord delete failed: %s", type(e).__name__)
        return False
    return r.status_code in (204, 404)  # 404: ya no estaba


TWEETED = {"type": 1, "components": [{"type": 2, "style": 3, "label": "Ya tuiteado", "emoji": {"name": "✅"}, "custom_id": "tweeted"}]}


def x_search(query: str) -> str:
    """La búsqueda en X, con lo último primero."""
    return f"https://x.com/search?{urlencode({'q': query, 'f': 'live'})}"


def send_tweet(url: str, content: str, images: list[tuple[str, bytes]], searches: list[tuple[str, str]] = ()) -> str | None:
    """Como send_files, pero con el bot y el botón "Ya tuiteado" (un webhook no puede llevar botones): al pulsarlo, el
    Worker de Cloudflare borra el mensaje y en el canal solo queda lo que falta por tuitear. Devuelve el id o None.
    searches: (texto del botón, búsqueda de X); cada botón abre la suya, con lo último primero."""
    if not (channel := channel_of(url)):
        return None
    buttons = list(TWEETED["components"])
    for label, query in searches:
        buttons.append({"type": 2, "style": 5, "label": label, "emoji": {"name": "🔎"}, "url": x_search(query)})
    rows = [{"type": 1, "components": buttons[i : i + 5]} for i in range(0, len(buttons), 5)]  # Discord: 5 por fila
    body = {"content": content, "components": rows} | ({"flags": SILENT} if quiet() else {})
    files = {f"files[{i}]": (name, data, "image/png") for i, (name, data) in enumerate(images)}
    r = _bot("POST", f"/channels/{channel}/messages", body, files or None)
    return str(r.json()["id"]) if r is not None and r.is_success else None


def get_tweet(url: str, message_id: str) -> dict | None:
    """Un mensaje del canal de tweets (texto y adjuntos), o None si ya no está (lo borró "Ya tuiteado") o falla."""
    channel = channel_of(url)
    r = _bot("GET", f"/channels/{channel}/messages/{message_id}") if channel else None
    return r.json() if r is not None and r.is_success else None


def download(url: str) -> bytes | None:
    """Un adjunto de Discord (las tarjetas de un tweet que se rehace con más picks)."""
    try:
        r = httpx.get(url, timeout=15)
    except httpx.HTTPError as e:
        log.warning("Discord download failed: %s", type(e).__name__)
        return None
    return r.content if r.is_success else None


def delete_tweet(url: str, message_id: str) -> bool:
    """Borra un mensaje del canal de tweets: con el bot (los nuevos son suyos) y, si no puede, con el webhook (los de
    antes del 06/12). True si ya no está."""
    channel = channel_of(url)
    r = _bot("DELETE", f"/channels/{channel}/messages/{message_id}") if channel else None
    if r is not None and r.status_code in (204, 404):
        return True
    return delete_message(url, message_id)


def post_message(url: str, embeds: list[dict]) -> str | None:
    """Manda un mensaje con varios embeds y devuelve su id (para editarlo después), o None si falla."""
    r = _post_raw(url + "?wait=true", {"embeds": embeds})
    return str(r.json()["id"]) if r is not None and r.is_success else None


def edit_message(url: str, message_id: str, embeds: list[dict]) -> bool:
    """Edita un mensaje del webhook. False solo si ya no existe (404); con un error de red no se crea otro."""
    try:
        r = httpx.patch(f"{url}/messages/{message_id}", json={"embeds": embeds}, timeout=15)
    except httpx.HTTPError as e:
        log.warning("Discord edit failed: %s", type(e).__name__)
        return True
    if r.is_error and r.status_code != 404:
        log.warning("Discord edit HTTP %s", r.status_code)
    return r.status_code != 404


def set_field(url: str, message_id: str, prefix: str, name: str, value: str | None, thread_id: str | None = None) -> bool:
    """Pone (o cambia) un campo al principio del embed de un mensaje del webhook; el resto y la imagen se quedan.
    prefix: cómo empieza el nombre del campo, para quitar el de antes (p. ej. "📈 Mejor cuota").
    value None: solo lo quita."""
    params = {"thread_id": thread_id} if thread_id else None
    try:
        r = httpx.get(f"{url}/messages/{message_id}", params=params, timeout=15)
        embed = r.json()["embeds"][0] if r.is_success and r.json().get("embeds") else None
        if embed is None:
            return False
        embed["fields"] = [*([{"name": name, "value": value, "inline": False}] if value is not None else []),
                           *(f for f in embed.get("fields", []) if not f["name"].startswith(prefix))]  # fmt: skip
        if embed.get("image"):
            embed["image"] = {"url": "attachment://card0.png"}  # la misma imagen que ya tiene
        r = httpx.patch(f"{url}/messages/{message_id}", params=params, json={"embeds": [embed]}, timeout=15)
    except httpx.HTTPError as e:
        log.warning("Discord edit failed: %s", type(e).__name__)
        return False
    if r.is_error:
        log.warning("Discord edit HTTP %s", r.status_code)
    return r.is_success


def edit_content(url: str, message_id: str, content: str) -> bool:
    """Cambia el texto de un mensaje del webhook (las imágenes se quedan)."""
    try:
        r = httpx.patch(f"{url}/messages/{message_id}", json={"content": content}, timeout=15)
    except httpx.HTTPError as e:
        log.warning("Discord edit failed: %s", type(e).__name__)
        return False
    if r.is_error:
        log.warning("Discord edit HTTP %s", r.status_code)
    return r.is_success


def react(channel_id: str, message_id: str) -> None:
    _bot("PUT", f"/channels/{channel_id}/messages/{message_id}/reactions/{quote(PLACED)}/@me")


def reactors(channel_id: str, message_id: str) -> set[str] | None:
    """Ids de las personas (no bots) que han puesto la reacción. None si no se pudo saber."""
    r = _bot("GET", f"/channels/{channel_id}/messages/{message_id}/reactions/{quote(PLACED)}?limit=100")
    if r is None or r.is_error:
        return None
    return {str(u["id"]) for u in r.json() if not u.get("bot")}


def send(url: str, embeds: list[dict], content: str | None = None, images: list[bytes | None] | None = None) -> int:
    """Envía en mensajes de hasta 10 embeds; `content` va en el último. Devuelve cuántos embeds aceptó Discord.
    images: PNG opcional por embed (misma posición); se muestra como imagen grande del embed."""
    images = images or [None] * len(embeds)
    batches = [embeds[i : i + BATCH] for i in range(0, len(embeds), BATCH)]
    sent = 0
    for i, batch in enumerate(batches):
        if i:
            time.sleep(1)
        files = {}
        for j, png in enumerate(images[i * BATCH : (i + 1) * BATCH]):
            if png:
                files[f"files[{j}]"] = (f"card{j}.png", png, "image/png")
                batch[j] = {**batch[j], "image": {"url": f"attachment://card{j}.png"}}
        payload = {"embeds": batch}
        if content and i == len(batches) - 1:
            payload["content"] = content
        if not _post(url, payload, files):
            break  # el resto no se marca como enviado y se reintenta en la próxima ejecución
        sent += len(batch)
    return sent
