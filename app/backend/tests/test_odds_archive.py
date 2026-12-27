import csv
import gzip
import sqlite3
from contextlib import closing

from bet321.odds_archive import export


def test_export_keeps_every_price_of_the_day(tmp_path):
    db, out = str(tmp_path / "b.db"), str(tmp_path / "c.csv.gz")
    with closing(sqlite3.connect(db)) as con:
        con.executescript("""CREATE TABLE games (id, start_time); CREATE TABLE odds (id, game_id, price);
            INSERT INTO games VALUES (1, '2026-12-26 23:30:00.000000'), (2, '2026-12-27 00:30:00.000000');
            INSERT INTO odds VALUES (1, 1, 1.9), (2, 1, 1.85), (3, 2, 2.0);""")
    assert export("2026-12-26", out, db) == 2
    with gzip.open(out, "rt", newline="") as f:
        assert list(csv.reader(f)) == [["id", "game_id", "price"], ["1", "1", "1.9"], ["2", "1", "1.85"]]
