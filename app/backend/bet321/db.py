import os
from collections.abc import Iterator
from pathlib import Path

from sqlalchemy import create_engine, event, inspect, text
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

DEFAULT_DB = Path(__file__).resolve().parent.parent / "bet321.db"
DATABASE_URL = os.environ.get("DATABASE_URL", f"sqlite:///{DEFAULT_DB.as_posix()}")
if DATABASE_URL.startswith("postgresql://"):  # Neon da postgresql://; el driver instalado es psycopg 3
    DATABASE_URL = DATABASE_URL.replace("postgresql://", "postgresql+psycopg://", 1)

# pre_ping: Neon se duerme sin uso y corta las conexiones abiertas; así se reabren solas
engine = create_engine(DATABASE_URL, pool_pre_ping=True)

if engine.dialect.name == "sqlite":

    @event.listens_for(engine, "connect")
    def _sqlite_pragmas(dbapi_conn, _record):
        # WAL: el scheduler escribe mientras la API lee sin bloquearse
        dbapi_conn.execute("PRAGMA journal_mode=WAL")
        dbapi_conn.execute("PRAGMA foreign_keys=ON")


SessionLocal = sessionmaker(engine)


class Base(DeclarativeBase):
    pass


def add_missing_columns() -> None:
    """create_all no añade columnas nuevas a tablas que ya existen: añade las que falten (solo las que admiten NULL).

    shortcut: migración mínima sin Alembic; pasar a Alembic si hay que renombrar o cambiar tipos.
    """
    insp = inspect(engine)
    with engine.begin() as conn:
        for table in Base.metadata.sorted_tables:
            if not insp.has_table(table.name):
                continue
            have = {c["name"] for c in insp.get_columns(table.name)}
            for col in table.columns:
                if col.name not in have and col.nullable:
                    conn.execute(text(f"ALTER TABLE {table.name} ADD COLUMN {col.name} {col.type.compile(engine.dialect)}"))


def get_session() -> Iterator[Session]:
    with SessionLocal() as session:
        yield session
