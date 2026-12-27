"""Emparejar los nombres de equipo de cada casa con los nuestros."""

import difflib
import re

from bet321.players_api import _fold

STOPWORDS = {"fc", "cf", "cd", "rc", "ud", "sd", "ca", "sc", "ssc", "osc", "afc", "fk", "cp", "club", "de", "la", "a"}


def _tokens(name: str) -> list[str]:
    return [t for t in re.split(r"[^a-z0-9]+", _fold(name)) if t and t not in STOPWORDS]


def same_team(a: str, b: str) -> int:
    """Tokens del nombre más corto que aparecen (con erratas) en el otro, o 0 si falta alguno.

    Tolera "Deportivo Alaves"/"Alavés" o "Atletico Madrid"/"Atlético de Madrid", y no junta
    "Real Madrid" con "Real Sociedad".
    """
    short, long_ = sorted((_tokens(a), _tokens(b)), key=len)
    ok = all(any(difflib.SequenceMatcher(None, t, u).ratio() >= 0.75 for u in long_) for t in short)
    return len(short) if short and ok else 0
