from datetime import date, datetime

from sqlalchemy import JSON, DateTime, ForeignKey, Index, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from bet321.db import Base


class Team(Base):
    __tablename__ = "teams"

    id: Mapped[int] = mapped_column(primary_key=True)
    sport: Mapped[str]  # "nba" / "football"
    league: Mapped[str]  # "nba", "laliga", "ucl"...
    name: Mapped[str]
    short_name: Mapped[str]
    external_ids: Mapped[dict] = mapped_column(JSON, default=dict)


class Player(Base):
    __tablename__ = "players"

    id: Mapped[int] = mapped_column(primary_key=True)
    team_id: Mapped[int | None] = mapped_column(ForeignKey("teams.id"))
    name: Mapped[str]
    position: Mapped[str | None]
    external_ids: Mapped[dict] = mapped_column(JSON, default=dict)


class Game(Base):
    __tablename__ = "games"

    id: Mapped[int] = mapped_column(primary_key=True)
    sport: Mapped[str]
    league: Mapped[str]
    start_time: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    home_team_id: Mapped[int] = mapped_column(ForeignKey("teams.id"))
    away_team_id: Mapped[int] = mapped_column(ForeignKey("teams.id"))
    status: Mapped[str]
    home_score: Mapped[int | None]
    away_score: Mapped[int | None]
    external_ids: Mapped[dict] = mapped_column(JSON, default=dict)


class PlayerGameStats(Base):
    __tablename__ = "player_game_stats"
    __table_args__ = (UniqueConstraint("player_id", "game_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    player_id: Mapped[int] = mapped_column(ForeignKey("players.id"))
    game_id: Mapped[int] = mapped_column(ForeignKey("games.id"))
    team_id: Mapped[int] = mapped_column(ForeignKey("teams.id"))
    minutes: Mapped[float | None]
    stats: Mapped[dict] = mapped_column(JSON, default=dict)


class Odds(Base):
    __tablename__ = "odds"
    __table_args__ = (Index("ix_odds_game_market", "game_id", "market"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    game_id: Mapped[int] = mapped_column(ForeignKey("games.id"))
    market: Mapped[str]  # "h2h", "totals", "player_threes"...
    player_id: Mapped[int | None] = mapped_column(ForeignKey("players.id"))
    line: Mapped[float | None]
    side: Mapped[str]  # "over"/"under"/"yes"/"home"/"draw"/"away"...
    bookmaker: Mapped[str]
    price: Mapped[float]  # cuota decimal
    ref: Mapped[str | None]  # Kambi: "oferta:apuesta:línea" para que el Worker siga esta cuota (betoffer/{oferta}.json)
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class News(Base):
    __tablename__ = "news"

    id: Mapped[int] = mapped_column(primary_key=True)
    source: Mapped[str]
    title: Mapped[str]
    url: Mapped[str] = mapped_column(unique=True)
    published_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    kind: Mapped[str]  # "injury" / "lineup" / "news"
    sport: Mapped[str]
    entities: Mapped[dict] = mapped_column(JSON, default=dict)


class Injury(Base):
    """Estado actual de cada lesionado: cada sincronización sustituye las filas de su deporte."""

    __tablename__ = "injuries"

    id: Mapped[int] = mapped_column(primary_key=True)
    sport: Mapped[str]
    player_id: Mapped[int] = mapped_column(ForeignKey("players.id"))
    team_id: Mapped[int | None] = mapped_column(ForeignKey("teams.id"))
    status: Mapped[str]  # tal cual la fuente: "Out", "Day-To-Day"...
    comment: Mapped[str | None]
    reported_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    source: Mapped[str]


class AlertSent(Base):
    __tablename__ = "alerts_sent"

    id: Mapped[int] = mapped_column(primary_key=True)
    key: Mapped[str] = mapped_column(unique=True)
    channel: Mapped[str]
    sent_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class _Closing:
    @property
    def price_clv(self) -> float | None:
        """El CLV que se enseña: nuestra cuota contra la de cierre de la misma casa (1,83 que cierra a 1,74 = +5,2 %).
        La columna `clv` es otra medida, más dura (el cierre sin el margen de la casa): solo decide cuánto apostar."""
        return round(self.price / self.close_price - 1, 4) if self.close_price else None


class PickLog(_Closing, Base):
    """Cada pick enviado a Discord, con la apuesta recomendada y, al acabar el partido, su resultado."""

    __tablename__ = "pick_log"

    id: Mapped[int] = mapped_column(primary_key=True)
    key: Mapped[str] = mapped_column(unique=True)  # la misma que en alerts_sent
    sent_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    game_id: Mapped[int] = mapped_column(ForeignKey("games.id"))
    sport: Mapped[str]
    market: Mapped[str]
    player_id: Mapped[int | None] = mapped_column(ForeignKey("players.id"))
    stat: Mapped[str | None]  # clave del stat en props de jugador
    side: Mapped[str]  # lado del mercado: over/under/home/away
    line: Mapped[float | None]  # línea del mercado (en hándicap, la del local)
    title: Mapped[str]  # "Derik Queen · Más de 8.5 Puntos", para los mensajes de resultados
    bookmaker: Mapped[str]
    price: Mapped[float]
    prob: Mapped[float]
    raw_prob: Mapped[float | None]  # probabilidad estadística pura (sin encoger al mercado)
    prudent_prob: Mapped[float | None]  # probabilidad prudente (mercado + 1/4 de la diferencia)
    units: Mapped[float]
    stake: Mapped[float]  # euros
    result: Mapped[str | None]  # win / loss / push / void; None = pendiente
    value: Mapped[float | None]  # lo que hizo el jugador o los goles, para el mensaje
    profit: Mapped[float | None]
    settled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # línea de cierre: última cuota antes del inicio en la misma casa y probabilidad justa (consenso sin margen)
    close_price: Mapped[float | None]
    close_prob: Mapped[float | None]
    clv: Mapped[float | None]  # interno: EV de nuestra cuota con la probabilidad del cierre (tracking.pick_units); el que se enseña es price_clv
    min_price: Mapped[float | None]  # por debajo de esta cuota el pick ya no tiene valor (EV < 0 con la prob. conservadora)
    # mensaje de Discord del pick: el usuario reacciona con ✅ si lo apuesta (antes del inicio)
    channel_id: Mapped[str | None]
    message_id: Mapped[str | None]
    placed: Mapped[bool | None]  # None/False = no apostado; solo los apostados cuentan para la banca
    bet: Mapped[str | None]  # la apuesta en una línea ("−3,5 rebotes Kris Murray"), para el registro
    # retirado antes del partido porque su cuota bajó de min_price: tachado en Discord, deja hueco para otro pick
    withdrawn_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    vip: Mapped[bool | None] = mapped_column(default=False)  # True = enviado en exclusiva a Gipsy365 VIP


class ValueLog(_Closing, Base):
    """Cada aviso de 💰 value enviado, para medir si ganan (a 1 u fija, sin stake ni ✅). Mismos nombres que PickLog
    para que tracking.closing y el liquidado sirvan para los dos."""

    __tablename__ = "value_log"
    units = 1.0  # no se apuesta: se mide como si fuera 1 u

    id: Mapped[int] = mapped_column(primary_key=True)
    key: Mapped[str] = mapped_column(unique=True)  # la misma que en alerts_sent
    sent_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    game_id: Mapped[int] = mapped_column(ForeignKey("games.id"))
    sport: Mapped[str]
    market: Mapped[str]
    player_id: Mapped[int | None] = mapped_column(ForeignKey("players.id"))
    stat: Mapped[str | None]
    side: Mapped[str]
    line: Mapped[float | None]
    bookmaker: Mapped[str]
    price: Mapped[float]
    prob: Mapped[float]  # probabilidad de consenso (justa) al enviarlo
    result: Mapped[str | None]
    value: Mapped[float | None]
    settled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    close_price: Mapped[float | None]
    close_prob: Mapped[float | None]
    clv: Mapped[float | None]
    lineup: Mapped[str | None]  # props de fútbol en la sombra: "starter", "bench" u "out" (alineación confirmada)
    score: Mapped[float | None]  # en la sombra: picks.rank, para elegir los mejores de la jornada
    prudent_ev: Mapped[float | None]  # en la sombra: valor prudente (≥ +6 % = muy bueno, puede usar la reserva)
    chosen: Mapped[bool | None]  # en la sombra: True = pick secreto de fútbol (1 u, tope propio por jornada)
    top: Mapped[bool | None]  # en la sombra: True = pick nº1 de fútbol de su jornada (el premium; el de la NBA es la ⭐)


class PickBet(Base):
    """Quién ha apostado cada pick (su reacción ✅ en Discord) y con cuánto: cada persona lleva su banca."""

    __tablename__ = "pick_bet"
    __table_args__ = (UniqueConstraint("pick_id", "user_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    pick_id: Mapped[int] = mapped_column(ForeignKey("pick_log.id"))
    user_id: Mapped[str]  # id de Discord de una persona de tracking.BETTORS
    stake: Mapped[float | None]  # euros; None = esa persona lleva solo unidades
    price: Mapped[float | None]  # la cuota a la que apostó de verdad; None = la del pick
    locked: Mapped[bool | None]  # apuesta confirmada fuera de la ✅ (pick trasladado, corrección a mano): no se quita sola
    placed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class OwnBet(Base):
    """Apuesta propia de una persona fuera de los picks (botón "➕ Apuesta propia" de Discord): cuenta en su banca real."""

    __tablename__ = "own_bets"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=False)  # el id de la fila en D1 (Worker)
    user_id: Mapped[str]  # id de Discord de una persona de tracking.BETTORS con euros
    book: Mapped[str]
    what: Mapped[str]
    price: Mapped[float]
    stake: Mapped[float]
    free: Mapped[bool | None]  # con créditos, gratis o asegurada: si pierde, no resta
    result: Mapped[str | None]  # win / loss / void; None = pendiente
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    settled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Combo(Base):
    """Combinada "fun bet" del día (Winamax): borrador en el canal privado y, al publicarla, la cuota final."""

    __tablename__ = "combos"

    id: Mapped[int] = mapped_column(primary_key=True)
    sport: Mapped[str]
    day: Mapped[date]
    # lo justo para volver a dibujar la tarjeta sin red (salvo fotos): nombre, apuesta, cuota, siglas e ids
    legs: Mapped[list] = mapped_column(JSON)
    draft_message_id: Mapped[str | None]
    price: Mapped[float | None]  # cuota final que dio Winamax al montarla
    stake: Mapped[float | None]  # sin uso desde el 06/12 (era la freebet): la tarjeta enseña el retorno con 10 €
    posted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    target: Mapped[int | None]  # cuota objetivo (x20, x50...): varias combinadas al día por deporte
    message_id: Mapped[str | None]  # la tarjeta publicada, para marcarla al liquidar
    result: Mapped[str | None]  # win / loss / void
    settled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
