"""Todas las cuotas de los partidos de un día (UTC), a un CSV comprimido (27/12, el usuario: «guarda todas las cuotas»).

La base solo guarda dos fotos por cuota pasados 3 días (cloud.prune_odds). El workflow llama a esto al día siguiente y sube
el archivo cifrado a la release "db" como cuotas-<día>.csv.gz.enc; esos no se borran. Solo librería estándar.
Uso: python bet321/odds_archive.py 2026-12-26 salida.csv.gz [base.db]
"""

import csv
import gzip
import sqlite3
import sys
from contextlib import closing


def export(day: str, out: str, db: str = "bet321.db") -> int:
    """Escribe las cuotas del día y devuelve cuántas."""
    with closing(sqlite3.connect(db)) as con, gzip.open(out, "wt", newline="", encoding="utf-8") as f:
        rows = con.execute("SELECT o.* FROM odds o JOIN games g ON g.id = o.game_id WHERE date(g.start_time) = ? ORDER BY o.id", (day,))
        writer = csv.writer(f)
        writer.writerow(c[0] for c in rows.description)
        n = 0
        for row in rows:
            writer.writerow(row)
            n += 1
    return n


if __name__ == "__main__":
    print(sys.argv[1], export(*sys.argv[1:]), "cuotas")
