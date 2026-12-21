"""El que escribe la frase con la que abre un tuit de un pick, con una IA gratuita (Gemini).

La IA solo pone la frase: el pick, la cuota y la casa los añade buffer.py. Nada sale sin dos filtros: `wrong` (el código: ni un
número ni un nombre que no esté en los datos) y otra IA que compara cada frase con ellos. Sin clave, sin cupo o si ninguna pasa,
`opening` devuelve "" y el tuit sale con la frase de siempre. X no deja publicar tuits automáticos casi iguales.
"""

import json
import logging
import os
import re
import unicodedata

import httpx

log = logging.getLogger(__name__)

# 20 peticiones al día cada uno y los gastan sobre todo los vídeos (app/video/guionista.py), que empiezan por el otro lado de la lista
MODELS = ("gemini-3.5-flash", "gemini-3.6-flash", "gemini-3-flash-preview", "gemini-3.5-flash-lite")
CHECKER = "gemini-3.5-flash-lite"  # casi sin tope
LONGEST = 170
SCORED = re.compile(r"\b(?:met[eií]|anot|encest)\w*\D{0,12}\d+(?!\d|,\d| punto)", re.I)  # «metió 37», sin decir de qué
UNITS = re.compile(r"\d+(?:,\d+)? (?:punto|rebote|asistencia|triple|minuto)")
# un número en letra se le escaparía a `wrong`; «uno» y «una» son también formas de hablar
SPELLED = re.compile(r"\b(dos|tres|cuatro|cinco|seis|siete|ocho|nueve|diez|once|doce|trece|catorce|quince|veint\w+|treinta|mitad|doble|triple de)\b", re.I)
BANNED = re.compile(r"apuest|apost|segur[ao]s?\b|fij[ao]s?\b|gratis|garantiza|dinero|regal|brutal|increíble|épic|bestia|#|https?:|@|[<>*_\[\]\n]", re.I)

PROMPT = """Escribes los tuits de una cuenta española que analiza partidos de la NBA. La lleva un chaval que ve los partidos y mira los números.
Escribe CUATRO frases distintas para abrir un tuit sobre el jugador de DATOS. Debajo irá ya puesto nuestro pronóstico: la frase tiene que dar ganas de leerlo y explicar por qué lo vemos.

- Entre 60 y 150 caracteres. Una o dos frases cortas, como se lo dirías a un colega por WhatsApp. Español de España.
- UNA sola razón por tuit, la que más llame la atención: lo que le pasó contra ese mismo rival, un detalle raro de sus últimos partidos, lo que cambia en casa o fuera, los minutos que juega.
- Cada una por un camino distinto: una que empiece por lo que pasó en un partido concreto; una con opinión tuya; una que reconozca algo en contra; una muy corta y seca.
- Como mucho dos números, en cifras y tal como están en los datos. No hagas cuentas ni redondees.
- Nunca «ha llegado a X en Y de sus últimos Z partidos»: eso ya lo dice todo el mundo.
- No inventes nada: ni motivos, ni lesiones, ni récords, ni lo que piensa nadie. No prometas que va a salir.
- Sin emojis, hashtags, preguntas al lector, «brutal», «increíble» ni frases de anuncio. No repitas el pronóstico ni digas la palabra apuesta."""
CHECK = """Te doy DATOS ciertos y unas FRASES numeradas. Para cada una, di en `cierta` si todo lo que afirma como hecho sale de los datos (número, partido, rival, orden y si es casa o fuera).
Las opiniones de quien escribe valen. Si algo está inventado, exagerado, es de otro partido o llama reciente («hace poco», «el otro día») a lo de hace más de 10 días, `cierta` es false; si le falta una tilde o tiene una falta, también. En `gancho`, del 1 al 10, cuánto daría ganas de seguir leyendo a un aficionado y lo natural que suena."""


def _plain(text: str) -> str:
    return unicodedata.normalize("NFD", text.lower()).encode("ascii", "ignore").decode()


def _numbers(text: str) -> set[str]:
    return {n.replace(".", ",") for n in re.findall(r"\d+(?:[.,]\d+)?", text)}


def wrong(text: str, facts: str, total: bool = False) -> str:
    """Por qué no vale una frase, o "". total: el pick es una suma, y «metió 37» sería mentira (19/12: eran 37 entre las tres cosas)."""
    if not 30 <= len(text) <= LONGEST:
        return "largo"
    if bad := BANNED.search(text) or SPELLED.search(text) or (total and SCORED.search(text)):
        return bad[0]
    if bad := (_numbers(text) - _numbers(facts)) or {x for x in UNITS.findall(text) if x not in facts}:
        return ", ".join(bad)
    # nombres propios: las mayúsculas que no abren frase
    words = set(re.findall(r"\w+", _plain(facts)))
    names = re.findall(r"(?<![.!?…¿¡:«\"] )(?<![¿¡«\"])(?<!^)\b[A-ZÁÉÍÓÚÑ]\w{2,}", text)
    return ", ".join(n for n in names if _plain(n) not in words)


def _ask(model: str, prompt: str, heat: float, item: dict) -> list[dict]:
    schema = {"type": "ARRAY", "items": {"type": "OBJECT", "required": [*item], "properties": item}}
    r = httpx.post(f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent", timeout=40,
                   headers={"x-goog-api-key": os.environ["GEMINI_API_KEY"]},
                   json={"contents": [{"parts": [{"text": prompt}]}],
                         "generationConfig": {"temperature": heat, "responseMimeType": "application/json", "responseSchema": schema}}).raise_for_status()  # fmt: skip
    return json.loads(r.json()["candidates"][0]["content"]["parts"][-1]["text"])


def opening(facts: list[str], before: list[str] = (), total: bool = False) -> str:
    """La mejor frase cierta para abrir el tuit, o "". `before`: los últimos tuits, para no repetir la forma."""
    if not os.environ.get("GEMINI_API_KEY"):
        return ""
    data = "\n".join(facts)
    prompt = PROMPT + ("\n- Las cifras son la suma de varias cosas: di «se fue a 37 entre todo», nunca «metió 37», o usa los puntos, los rebotes o las asistencias que van entre paréntesis." if total else "") + f"\n\nDATOS\n{data}" + ("\n\nTUS ÚLTIMOS TUITS. No empieces igual ni uses la misma razón:\n" + "\n".join(before) if before else "")
    for model in MODELS:
        try:
            lines = [x["frase"].strip() for x in _ask(model, prompt, 1.0, {"frase": {"type": "STRING"}})]
            good = [x for x in lines if not wrong(x, data, total)]
            if not good:
                continue
            numbered = "\n".join(f"{i}. {x}" for i, x in enumerate(good))
            marks = _ask(CHECKER, f"{CHECK}\n\nDATOS\n{data}\n\nFRASES\n{numbered}", 0,
                         {"numero": {"type": "INTEGER"}, "motivo": {"type": "STRING"}, "cierta": {"type": "BOOLEAN"}, "gancho": {"type": "INTEGER"}})  # fmt: skip
            if true := [m for m in marks if m["cierta"] and 0 <= m["numero"] < len(good)]:
                return good[max(true, key=lambda m: m["gancho"])["numero"]]
        except (httpx.HTTPError, KeyError, IndexError, ValueError, TypeError) as e:  # saturada o sin cupo: la siguiente
            log.warning("Tweet writer %s: %s %s", model, type(e).__name__, getattr(getattr(e, "response", None), "status_code", ""))
    return ""
