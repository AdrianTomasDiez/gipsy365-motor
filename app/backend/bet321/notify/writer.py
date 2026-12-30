"""El que escribe cómo empieza un tuit, con una IA gratuita (Gemini): qué le pasó a alguien, no una estadística.

La IA solo pone eso: el pick, la cuota, la casa y el balance los añade buffer.py. Nada sale sin dos filtros: `wrong` (el código: ni un
número ni un nombre que no esté en los datos) y otra IA que compara cada frase con ellos. Sin clave, sin cupo o si ninguna pasa,
`opening` devuelve "": mejor ningún tuit que uno de plantilla (22/12: el usuario borró de X los 16 que había, todos iguales).
"""

import json
import logging
import os
import re
import time
import unicodedata

import httpx

log = logging.getLogger(__name__)

# 20 peticiones al día cada uno. El primero es solo de los tuits; los demás los gastan también los vídeos (app/video/guionista.py)
MODELS = ("gemini-3.5-flash", "gemini-3.6-flash", "gemini-3-flash-preview", "gemini-3.5-flash-lite")
CHECKER = "gemini-3.5-flash-lite"  # casi sin tope; revisa las respuestas (x_answers.py)
PATIENCE = 60  # segundos: con la IA saturada no se prueba otra más, que la pasada espera y los picks salen tarde; se repite a la media hora
CUT, LONGEST = 280, 700  # X corta ahí un tuit largo («Mostrar más»); y lo que puede medir, como mucho, lo que escribe la IA
GOOD = 7  # el gancho mínimo, del 1 al 10: por debajo, mejor no publicar
SCORED = re.compile(r"\b(?:met[eií]|anot|encest)\w*\D{0,12}\d+(?!\d|,\d| punto)", re.I)  # «metió 37», sin decir de qué
UNITS = re.compile(r"\d+(?:,\d+)? (?:punto|rebote|asistencia|triple|minuto)")
# un número en letra se le escaparía a `wrong`; «uno» y «una» son también formas de hablar
SPELLED = re.compile(r"\b(dos|tres|cuatro|cinco|seis|siete|ocho|nueve|diez|once|doce|trece|catorce|quince|veint\w+|treinta|mitad|doble|triple de)\b", re.I)
BANNED = re.compile(r"apuest|apost|segur[ao]s?\b|fij[ao]s?\b|gratis|garantiza|pron[oó]stic|dinero|regal|brutal|increíble|épic|bestia|#|https?:|@|[<>*_\[\]\n]"
                    r"|ver más|sigue leyendo|coment[aá]|compart|hilo\b", re.I)  # lo de abajo: X no cuenta los clics ni las respuestas de un tuit que los pide

VOICE = """Escribes los tuits de una cuenta española de NBA. La lleva un chaval que se queda despierto viendo los partidos y luego lo cuenta como en un bar.

UN DATO NO ES UNA HISTORIA. «Lo ha cumplido en 9 de 10», «promedia 4,6» o «viene fino» le dan igual a todo el mundo.
Una historia es una persona a la que le pasa algo: lo pasa mal, se la juega, vuelve, la lía, se desquita, se queda a un tiro.
UNA LISTA DE JUGADAS TAMPOCO. «Falló tiros, perdió un balón y luego robó» es un acta. Quédate con un solo momento y di por qué importa: qué le costó, qué cambió o qué te hizo gracia.

CÓMO
- Frases cortísimas, de las que se leen de un golpe. La primera engancha sin contarlo todo; la última remata.
- Una pizca de guasa u opinión tuya, que se note que hay alguien detrás. Con cariño: no te rías de nadie.
- Habla como se habla en España: «el chaval», «y va y», «se le va la olla». Nada de locutor, de anuncio ni de póster motivacional.
- Como mucho dos números en total, siempre en cifras y tal como están en los datos. No hagas cuentas ni redondees.
- Solo lo que está en DATOS. No inventes motivos, sentimientos, lesiones, récords ni lo que hizo el público. Cuidado con de qué partido es cada cosa: si no fue anoche, no digas que fue anoche.
- Sin emojis, hashtags ni preguntas al lector. No digas apuesta, seguro, fijo, gratis, brutal, increíble ni épico.
"""
PICK = VOICE + """
Escribe CUATRO principios de tuit distintos sobre el jugador de DATOS. Debajo irá ya puesto nuestro pronóstico para su próximo partido: lo tuyo es que quien pasa el dedo se pare, y que al leer el pronóstico le cuadre.
Cada uno por un camino: uno, una escena concreta de un partido suyo, con su momento (una jugada, un cuarto, cómo acabó); otro, la última vez contra este rival; otro, lo que tenemos en contra y por qué aun así vamos; otro, muy corto y seco.
No repitas el pronóstico ni prometas que va a salir. Si la frase valdría igual para otro jugador, tírala.

EL TONO (de otros jugadores, inventado: no uses sus frases ni su estructura)
«Falló los 5 primeros. Cualquiera deja de tirar. Él tiró 9 más.»
«Iban 20 abajo y seguía defendiendo como si fueran empate. A mí esa gente me gana.»
«Sí, el martes la lió. Yo también lo vi. Y el jueves volvió a ser él.»"""
DAY = VOICE + """
Escribe CUATRO principios de tuit distintos para presentar nuestros pronósticos de hoy. Debajo irá ya puesta la lista entera: no la repitas ni digas cuántos son.
En DATOS está uno de los jugadores: cuenta algo que le pasó y que haga que apetezca ver qué hemos elegido para hoy. Que cuadre con nuestro pronóstico: si es «menos de», no digas que hoy toca desquitarse.

EL TONO (inventado: no uses sus frases ni su estructura)
«El martes se fue al banquillo con cara de no volver a hablar con nadie. Hoy juega otra vez y yo me fío.»
«Hay noches que se eligen solas. Esta no. Me ha costado media siesta.»"""
LONG = """
- El tuit es LARGO y va en tres partes. X enseña las primeras 280 letras y esconde el resto detrás de «Mostrar más»: lo que se ve tiene que picar la curiosidad, y lo que la resuelve tiene que quedar escondido.
- `frase`: el principio. `cuerpo`: de 2 a 4 frases que siguen esa misma historia y suben la tensión SIN contar cómo acabó; la última deja el desenlace a punto («Y lo que hizo fue…»). Entre `frase` y `cuerpo`, de 290 a 450 letras.
- `remate`: eso que faltaba, lo más interesante de la historia, y por qué nos cuadra para el próximo partido, sin decir el pronóstico. Ni `frase` ni `cuerpo` pueden adelantarlo. Tiene que merecer el clic.
- Hablado, como se lo contarías a un colega, sin repetir una idea con otras palabras.
- En `cuerpo` y `remate` cabe un número por frase, en cifras. No pidas que abran, comenten ni compartan."""
NIGHT = VOICE + """
Escribe CUATRO principios de tuit distintos sobre cómo nos fue anoche con los pronósticos de DATOS. Debajo irán ya puestos los aciertos, los fallos y el balance: no los repitas.
Cuenta la noche por un solo pronóstico: el que se escapó por uno, el que nadie veía, en el que más nos equivocamos. Si fue mala, se dice sin excusas y con gracia; si fue buena, sin chulería.
Fallamos nosotros, no el jugador: nada de «nos dejó tirados» ni «nos hundió».
Di «nosotros» o «yo», nunca «vosotros».

EL TONO (inventado: no copies ni la estructura ni las frases)
«Un rebote. Nos faltó un rebote y el tío se fue a sentar.»
«Noche para apagar el móvil. Menos mal que alguien defendió.»"""
WEEK = VOICE + """
Escribe CUATRO principios de tuit distintos sobre cómo nos ha ido esta semana con los pronósticos de DATOS, que van del más antiguo al más reciente. Debajo irán ya puestos los aciertos, los fallos y el balance: no los repitas.
Cuenta la semana por uno o dos pronósticos: el que se escapó por uno, el que nadie veía, en el que más nos equivocamos. No digas de qué día o noche fue cada uno, que no está en los datos.
Si ha ido mal, se dice sin excusas y con gracia; si ha ido bien, sin chulería. Fallamos nosotros, no el jugador. Di «nosotros» o «yo», nunca «vosotros».

EL TONO (inventado: no copies ni la estructura ni las frases)
«Semana de las de mirar al techo. Un rebote, un triple y otra vez un rebote.»"""
MONTH = WEEK.replace("esta semana", "este mes").replace("la semana", "el mes").replace("Semana de las", "Mes de los")
CHECK = """Te doy DATOS ciertos y unas FRASES numeradas. Para cada una, di en `cierta` si todo lo que afirma como hecho sale de los datos (número, partido, rival, orden, cuándo fue y si es casa o fuera).
Las opiniones y bromas de quien escribe valen. Si algo está inventado, exagerado, es de otro partido o llama reciente («hace poco», «el otro día») a lo de hace más de 10 días, `cierta` es false; si le falta una tilde, tiene una falta o no se entiende, también.
En `gancho`, del 1 al 10: 9 o 10 si cuenta algo que le pasó a alguien y dan ganas de seguir; 5 o menos si es una estadística contada o una lista de jugadas, si suena a anuncio o a robot, o si la podría decir cualquiera de cualquier jugador."""


PICKED = re.compile(r"pronóstico: \w+ de (\d+(?:,\d+)?)")  # la línea del pick, en los datos: va debajo y no se cuenta antes


def _plain(text: str) -> str:
    return unicodedata.normalize("NFD", text.lower()).encode("ascii", "ignore").decode()


def _numbers(text: str) -> set[str]:
    return {n.replace(".", ",") for n in re.findall(r"\d+(?:[.,]\d+)?", text)}


def wrong(text: str, facts: str, total: bool = False, room: int = 170) -> str:
    """Por qué no vale una frase, o "". total: el pick es una suma, y «metió 37» sería mentira (19/12: eran 37 entre las tres cosas)."""
    if not 30 <= len(text) <= room:
        return "largo"
    if bad := BANNED.search(text) or SPELLED.search(text) or (total and SCORED.search(text)):
        return bad[0]
    if (pick := PICKED.search(facts)) and pick[1] in _numbers(text):
        return pick[1]
    if bad := (_numbers(text) - _numbers(facts)) or {x for x in UNITS.findall(text) if x not in facts}:
        return ", ".join(bad)
    # nombres propios: las mayúsculas que no abren frase
    words = set(re.findall(r"\w+", _plain(facts)))
    names = re.findall(r"(?<![.!?…¿¡:«\"] )(?<![¿¡«\"])(?<!^)\b[A-ZÁÉÍÓÚÑ]\w{2,}", text)
    return ", ".join(n for n in names if _plain(n) not in words)


def _ask(model: str, prompt: str, heat: float, item: dict, wait: int = 40) -> list[dict]:
    schema = {"type": "ARRAY", "items": {"type": "OBJECT", "required": [*item], "properties": item}}
    r = httpx.post(f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent", timeout=wait,
                   headers={"x-goog-api-key": os.environ["GEMINI_API_KEY"]},
                   json={"contents": [{"parts": [{"text": prompt}]}],
                         "generationConfig": {"temperature": heat, "responseMimeType": "application/json", "responseSchema": schema}}).raise_for_status()  # fmt: skip
    return json.loads(r.json()["candidates"][0]["content"]["parts"][-1]["text"])


def opening(facts: list[str], before: list[str] = (), total: bool = False, room: int = 170, task: str = PICK, long: bool = False) -> str:
    """El mejor principio cierto de hasta `room` letras, o "". `before`: los últimos tuits, para no repetir la forma. long: la historia
    entera, en párrafos de una frase, para que lo que vaya debajo quede detrás de «Mostrar más»."""
    if not os.environ.get("GEMINI_API_KEY"):
        return ""
    data = "\n".join(facts)
    prompt = f"{task}\n\n- Entre 60 y {room - 10} letras cada {'`frase`' if long else 'uno'}, contando espacios." + (LONG if long else "") + ("\n- Las cifras son la suma de varias cosas: di «se fue a 37 entre todo», nunca «metió 37», o usa los puntos, los rebotes o las asistencias que van entre paréntesis." if total else "") + f"\n\nDATOS\n{data}" + ("\n\nTUS ÚLTIMOS TUITS. No empieces igual ni uses la misma razón:\n" + "\n".join(before) if before else "")
    end = time.monotonic() + PATIENCE
    for model in MODELS[:-1]:  # la última escribe soso y da por buenas cosas inventadas
        if time.monotonic() > end:
            break
        try:
            item = {"frase": {"type": "STRING"}} | ({"cuerpo": {"type": "ARRAY", "items": {"type": "STRING"}}, "remate": {"type": "STRING"}} if long else {})
            lines = [[t.strip() for t in (x["frase"], *x.get("cuerpo", []), *([x["remate"]] if long else []))] for x in _ask(model, prompt, 1.0, item, 75 if long else 40)]
            good = ["\n\n".join(x) for x in lines if not any(wrong(t, data, total, room) for t in x)]
            if long:  # el remate (el último párrafo) empieza pasado el corte: si se ve sin abrir, no vale
                good = [x for x in good if x.rfind("\n\n") + 2 >= CUT and len(x) <= LONGEST]
            if not good:
                continue
            numbered = "\n".join(f"{i}. {x}".replace("\n\n", " ") for i, x in enumerate(good))
            marks = _ask(model, f"{CHECK}\n\nDATOS\n{data}\n\nFRASES\n{numbered}", 0,
                         {"numero": {"type": "INTEGER"}, "motivo": {"type": "STRING"}, "cierta": {"type": "BOOLEAN"}, "gancho": {"type": "INTEGER"}})  # fmt: skip
            if true := [m for m in marks if m["cierta"] and m["gancho"] >= GOOD and 0 <= m["numero"] < len(good)]:
                return good[max(true, key=lambda m: m["gancho"])["numero"]]
        except (httpx.HTTPError, KeyError, IndexError, ValueError, TypeError) as e:  # saturada o sin cupo: la siguiente
            log.warning("Tweet writer %s: %s %s", model, type(e).__name__, getattr(getattr(e, "response", None), "status_code", ""))
    return ""
