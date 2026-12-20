import html
import logging
import re
import xml.etree.ElementTree as ET
from datetime import UTC, datetime, timedelta
from email.utils import parsedate_to_datetime

import httpx
from sqlalchemy import select

from bet321.db import Base, SessionLocal, engine
from bet321.models import News, Player, Team
from bet321.players_api import _fold

log = logging.getLogger(__name__)

FEEDS = [
    ("marca", "football", "https://e00-marca.uecdn.es/rss/futbol/primera-division.xml"),
    ("marca", "nba", "https://e00-marca.uecdn.es/rss/baloncesto/nba.xml"),
    ("as", "football", "https://feeds.as.com/mrss-s/pages/as/site/as.com/section/futbol/portada/"),
    ("as", "nba", "https://feeds.as.com/mrss-s/pages/as/site/as.com/section/baloncesto/subsection/nba/"),
    ("mundodeportivo", "football", "https://www.mundodeportivo.com/rss/futbol/fc-barcelona.xml"),
    ("mundodeportivo", "nba", "https://www.mundodeportivo.com/rss/baloncesto/nba.xml"),
    ("espndeportes", "nba", "https://espndeportes.espn.com/espn/rss/nba/news"),
    ("nbamaniacs", "nba", "https://www.nbamaniacs.com/feed/"),
]
MAX_AGE = timedelta(hours=48)

# sobre texto ya pasado por _fold (sin acentos, minúsculas); \b evita que "out" case con "knockout"
KEYWORDS = {
    "injury": [
        "lesion", "lesiones", "lesionado", "lesionada", "enfermeria", "duda", "dudas", "se pierde",
        # "baja" suelta es también verbo y fichajes ("altas y bajas", "baja la persiana")
        "es baja", "sera baja", "causa baja", "baja por", "bajas por", "las bajas",
        "molestias", "rotura", "esguince", "out", "injury", "injuries", "injured", "questionable",
        "ruled out", "doubtful", "day-to-day", "sidelined", "will miss", "sprain", "torn",
    ],
    "lineup": [
        "once inicial", "once titular", "posible once", "el once", "alineacion", "alineaciones",
        "convocatoria", "convocados", "convocado", "starting lineup", "lineup", "starting five",
        "quinteto inicial",
    ],
}  # fmt: skip
# nombres de equipo que también son palabras corrientes en español
AMBIGUOUS = {"como"}
EXTRA_ALIASES = {"Barcelona": ["Barça"], "Atlético Madrid": ["Atlético de Madrid", "Atleti"]}
_KIND_RE = {kind: re.compile(r"\b(" + "|".join(map(re.escape, words)) + r")\b") for kind, words in KEYWORDS.items()}


def _clean(text: str | None) -> str:
    # algunas fuentes escapan el HTML dos veces dentro del CDATA
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", html.unescape(text or ""))).split())


def parse_rss(content: bytes) -> list[dict]:
    items = []
    for item in ET.fromstring(content).iter("item"):
        url, date = _clean(item.findtext("link")), item.findtext("pubDate")
        if not url.lower().startswith(("http://", "https://")):
            url = ""
        if not url or not date:
            continue
        published = parsedate_to_datetime(date.strip())
        published = published.astimezone(UTC) if published.tzinfo else published.replace(tzinfo=UTC)
        items.append({"title": _clean(item.findtext("title")), "url": url, "published_at": published,
                      "summary": _clean(item.findtext("description"))})
    return items


def classify(title: str) -> str | None:
    # solo el título: los resúmenes de Mundo Deportivo citan bajas en casi todo (fotos del filial, otros deportes...)
    text = _fold(title)
    return next((kind for kind, regex in _KIND_RE.items() if regex.search(text)), None)


def keep(sport: str, title: str, entities: dict) -> str | None:
    """Tipo de noticia, o None si no se guarda. De la NBA, todo lo que nombre a un equipo o jugador, menos los pronósticos de otros."""
    kind = classify(title)
    general = sport == "nba" and any(entities.values()) and "pronostico" not in _fold(title)
    return kind or ("news" if general else None)


def _alias_re(aliases) -> re.Pattern:
    return re.compile(r"\b(" + "|".join(re.escape(_fold(a)) for a in aliases) + r")\b")


def entity_index(session, sport: str) -> dict:
    teams = session.scalars(select(Team).where(Team.sport == sport)).all()
    index = {"teams": [], "players": []}
    for t in teams:
        # siglas NBA ("POR", "MIA", "DEN") chocan con palabras normales: solo nombre, nombre corto largo y apodo
        aliases = {t.name, *EXTRA_ALIASES.get(t.name, [])} | ({t.short_name} if len(t.short_name) > 3 else set())
        if sport == "nba":
            aliases.add(t.name.split()[-1])
        aliases = {a for a in aliases if _fold(a) not in AMBIGUOUS}
        if aliases:
            index["teams"].append((t.id, _alias_re(aliases)))
    if sport == "nba":
        players = session.scalars(select(Player).join(Team, Player.team_id == Team.id).where(Team.sport == "nba"))
        index["players"] = [(p.id, _alias_re([p.name])) for p in players]
    return index


def find_entities(index: dict, title: str, summary: str = "") -> dict:
    text = _fold(f"{title} {summary}")
    return {key: [id_ for id_, regex in pairs if regex.search(text)] for key, pairs in index.items()}


def sync_news() -> dict:
    cutoff = datetime.now(UTC) - MAX_AGE
    result = {"fetched": 0, "new": 0, "by_feed": {}}
    with SessionLocal() as s, httpx.Client(headers={"User-Agent": "Gipsy365/0.1"}, timeout=20,
                                           follow_redirects=True) as http:
        indexes = {sport: entity_index(s, sport) for sport in {sport for _, sport, _ in FEEDS}}
        seen = set()
        for source, sport, url in FEEDS:
            key = f"{source}/{sport}"
            try:
                resp = http.get(url)
                resp.raise_for_status()
                items = parse_rss(resp.content)
            except Exception:
                log.exception("RSS feed failed: %s", url)
                result["by_feed"][key] = "error"
                continue
            result["fetched"] += len(items)
            seen |= set(s.scalars(select(News.url).where(News.url.in_([it["url"] for it in items]))))
            new = 0
            for it in items:
                if it["published_at"] < cutoff or it["url"] in seen:
                    continue
                entities = find_entities(indexes[sport], it["title"], it["summary"])
                kind = keep(sport, it["title"], entities)
                if kind is None:
                    continue
                seen.add(it["url"])
                s.add(News(source=source, title=it["title"], url=it["url"], published_at=it["published_at"],
                           kind=kind, sport=sport, entities=entities))
                new += 1
            result["by_feed"][key] = new
            result["new"] += new
        s.commit()
    return result


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    Base.metadata.create_all(engine)
    print(sync_news())
