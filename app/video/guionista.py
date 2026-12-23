"""El guionista: con el dosier que manda el motor (app/backend/bet321/notify/dossier.py), una IA gratuita escribe el vídeo como una historia.

Nada sale sin dos filtros: `problems` (el código: ni un número ni un nombre que no esté en el dosier) y `review` (otra IA, que
compara cada frase con los datos). Si algo falla, se reescribe diciéndole qué estaba mal; tras ROUNDS intentos, no hay vídeo.
Probarlo sin gastar voz ni vídeo:  python guionista.py <dosier>.json
"""
import json, random, re, sys, textwrap, time, unicodedata
from pathlib import Path

import httpx

import publicar
import tiktok

# gratis, 20 peticiones al día cada uno (se renuevan a las 9:00 de Madrid): si uno no va o se acaba, el siguiente
WRITERS = ("gemini-4-hydrogen", "gemini-3.8-flash", "gemini-3.7-flash", "gemini-3-flash-preview", "gemini-3.6-flash")  # sin gemini-3.5-flash: su cupo es de los tuits (writer.py); el 23/12 se lo gastaron los vídeos
SPARE = "gemini-3.5-flash-lite"  # casi sin tope, pero escribe soso: solo revisa, y si no queda otro
spent: set[str] = set()  # los que ya han gastado el día
resting: dict[str, float] = {}  # hasta cuándo se deja en paz a uno saturado: los intentos fallidos también gastan cupo
REST = 120
ROUNDS = 5
FORBIDDEN = re.compile(publicar.BANNED.pattern + r"|\b(gilipollas|cabr[oó]n|(hijo)?put[ao]|mierda|imb[eé]cil|idiota|subnormal|desgraciad|muerto|matar|racis)", re.I)
MOODS = ["hopeful", "calm", "worried", "shocked", "wink", "angry"]
COLORS = ["navy", "blue", "red", "green", "purple", "orange"]
POSES = ["stand", "cheer", "shoot", "shrug", "sad"]
LOOK = ("set", "cut", "wear", "ticker")  # lo que cambia de un formato a otro (src/tiktok/types.ts)
SONGS = ("scooter", "espera", "explainer3", "paseo", "groove2", "cafe", "groove3", "bright1")  # public/music: música de ascensor, que acompañe y nunca sea la protagonista. Elegidas de oído por el dueño
SOUNDS = {"publico": "crowd", "lamento": "ooh", "bocina": "buzzer", "confeti": "confetti"}
# la coletilla del narrador («yo ahí me voy a casa»): hacía gracia una vez, y salía en todos los vídeos
ME = re.compile(r"\byo\b|\ba mi\b|\bme (voy|meto|quedo|escondo|encierro|mudo|retiro|cambio|muero|tiro|pido|pongo|bajo|largo)\b|\bno (salgo|vuelvo|duermo|pruebo|piso|ceno|aparezco)\b")
SILENCE = 0.4  # segundos callado antes de la respuesta
# nombres que la voz leía mal y ya están comprobados; los demás los propone la IA
SAY = {"Gipsy365": "Yipsi tres seis cinco", "Jalen": "Yéilen", "Suggs": "Sags", "Giddey": "Guídi", "Wizards": "Uízards", "Thunder": "Zánder", "Brunson": "Bránson", "Reaves": "Rívs",
       "Austin": "Óstin", "Stephen": "Stéfen", "Curry": "Cárri", "Banchero": "Bankéro", "Luka Doncic": "Luka Dónchich", "Caleb": "Kéileb", "Kyshawn": "Kaishon", "George": "Yorch",
       "Mikel": "Máikel", "Brown": "Bráun", "Shai": "Shéi", "Wembanyama": "Güembanyama", "Wemby": "Güembi", "Anunoby": "Anunóbi", "Knicks": "Niks"}

PROMPT = """Eres el guionista de un TikTok de NBA en español de España. Lo cuenta un aficionado joven, a un amigo, en un bar: rápido, enganchando una frase con otra, con ganas.
Tu único trabajo: que alguien a quien no le importa la NBA se quede hasta el final y SIENTA algo.

UN DATO NO ES UNA HISTORIA. «Metió 20 puntos y dio 4 asistencias, dos partidos seguidos» le da igual a todo el mundo.
Una historia es una persona a la que le pasa algo: lo pasa mal, se la juega, vuelve, la lía, se desquita. Busca en los datos:
- El contraste más bestia (ayer un desastre, hoy un héroe; ganaban de 20 y pierden; el que nadie miraba).
- Lo que había en juego y el momento exacto en que cambia todo (una jugada concreta, con su segundo).
- El detalle que nadie ha visto y que hace gracia o emociona.
Elige UN solo hilo y tira lo demás. Cinco números como mucho en todo el vídeo.

CÓMO SE CUENTA
1. Gancho: una frase que le pueda pasar a cualquiera o que deje una pregunta abierta. Nunca un nombre ni una estadística.
2. Quién es y qué le pasa. Que duela o que dé apuro.
3. Cuenta, no comentes. NO hay que hacer gracia: casi ningún vídeo lleva una broma. Fuera la frase que comenta lo que se acaba de oír en vez de contar algo nuevo: remates («¡Ni los Reyes Magos aciertan tanto!»), comparaciones traídas de fuera, exageraciones para rellenar («hace las maletas y se deja al hijo») o lo que haría el narrador («yo ahí me voy a casa»). El narrador no sale nunca: ni «yo», ni «a mí», ni «me voy». Si algo hace gracia, que sea porque pasó de verdad.
4. El giro. Frases cortísimas, cortadas en el mejor momento, y la siguiente escena resuelve.
5. Lo gordo.
SI TODO SE DECIDE AL FINAL (canasta ganadora, tiro fallado que lo habría ganado, prórroga), ESE es el momento del vídeo: párate ahí y revívelo desde dentro de uno de los dos equipos, que quien lo oiga se quede sin aire.
   Un titular («Quedan cinco segundos. Tira Brunson. ¡Fuera!») lo lee un robot. Una persona se atropella, repite, se adelanta y se le rompe la voz:
   lo que queda, en susurros: «Cinco segundos. Aguantas un tiro… y ganas.» / del tirón y sin acabar la frase, con la escena «tiro_final»: «La tiene Brunson, Wemby le salta encima, tira desde su casa, y…» /
   cómo acaba, a gritos, con «entra» o «no_entra»: «¡FUERA! ¡Fuera, fuera! ¡Que han ganado! ¡Que han gana…!» / si hay rebote y canasta, otro «tiro_final»: «No, no, no, espera, espera, que sigue viva, que llega Anunoby, y…» /
   «¡LA METE! ¡LA METE! ¡NO ME LO CREO!» / y el bajón, ya sin aire: «Ganaban de veintinueve… y pierden de uno.»
   El que falla el tiro decisivo también es una historia, y de las buenas.
6. Cierre: acaba LA MISMA historia que abrió el gancho, con la misma persona: qué ha cambiado para ella o qué se juega ahora. Que quien lo vea sienta que todo lo de antes era para llegar ahí.
   Si el gancho era «¿Tú no tienes un sitio que te tiene manía?» y a Wembanyama le ha ido fatal en Nueva York, el final es: «Y ahora le toca volver. ¿Será esta la vez? ¿O Nueva York… le sigue teniendo manía?».
   Puede quedar en pregunta solo si nace de la historia y da rabia no saber la respuesta. NUNCA un chiste o una frase ingeniosa de otra cosa (tira todo lo contado a la basura), ni una pregunta al que mira («¿tú qué opinas?», «¿racha o casualidad?»).
Habla como se habla: «se le va la olla», «el chaval», «y va y», «espérate, ¿eh?, que lo de hoy es peor» (de España: «dentro», no «adentro»). Lo gordo se repite, y la segunda vez más alto: «¡De veintinueve! ¡De VEINTINUEVE, tío!». En MAYÚSCULAS, solo la palabra que sale a gritos. Nada de «brutal», «increíble», «épico», ni de locutor, ni frases de póster motivacional.
Antes de darlo por bueno, léelo de corrido en voz alta: una frase tiene que llevar a la siguiente, y la que no le dirías así a un amigo, cámbiala.
No te rías de nadie: con el que falla se tiene cariño. Las frases entre comillas de arriba y el ejemplo son solo para que cojas el tono: no copies ninguna ni su estructura, que ya han salido en otros vídeos. No empieces por «Imagínate» ni por «¿Tú no tienes…?» o «¿Tú no has…?».

EJEMPLO DE LO QUE GUSTA
Imagínate que te sale todo mal delante de miles de personas. / Y a los dos días tienes que volver. / Eso le pasó a Mikel Brown, un novato de veinte años. /
Contra los Thunder mete un triple… y falla los seis siguientes. / Su equipo ganaba de veinte. Y perdió. /
Dos días después, otra vez los Thunder. Y en su casa. / ¿Y qué hace el chaval? Primer tiro, dentro. Segundo tiro… / ¡triple! ¡Toma ya! /
Y en el segundo cuarto se le va la olla: ¡diecisiete puntos! / Y espera. Tira Shai, la estrella de los Thunder… / ¡y el novato le pone un tapón! / Y esta vez ganan ellos. /
¿Lo que más me gusta? El primer día tiró siete triples y metió uno. / El segundo tiró otros siete. Y metió cinco. / No se escondió. Volvió a tirar.

LA VERDAD
- Solo puedes contar lo que está en DATOS. No inventes motivos, sentimientos, lesiones, frases, público ni récords, ni digas que alguien es el mejor de algo si no lo pone.
- Los números, exactos y como están. No hagas cuentas ni redondees (14,2 puntos sí puede ser «unos catorce»). Cuidado con de qué partido es cada cosa y en qué orden pasó.
- Lo que hizo o sintió el público, el equipo o el jugador, no: eso es inventar.
- Si en los datos hay una predicción nuestra («yo digo que…»), dila tal cual, con su número, y que la historia lleve a ella.
- Nada de apuestas, cuotas, dinero, casas ni la palabra pick. Sin tacos.

EL FORMATO
- Entre 10 y 16 escenas y entre 90 y 125 palabras en total (cuéntalas); si todo se decide al final, hasta 20 escenas y 170 palabras. Cada escena, una o dos frases cortas. Ni una frase de relleno: si se quita y la historia se entiende igual, fuera.
- `escena`, lo que se ve mientras se oye. O una ya hecha, por su nombre (abajo), o una de estas:
  «texto»: letras gigantes; `lineas`, dos líneas de hasta 16 letras. «jugador»: sus muñecos; `quien`, uno o dos nombres de la lista; `pose`; `rotulo`, un cartelito opcional de hasta 22 letras.
  «numero»: un número gigante; `numero` y `rotulo` (qué es). «tiro»: un tiro que entra; `rotulo`, hasta 10 letras.
  «tiro_final»: el tiro decisivo en el aire, a cámara lenta y con silencio; `quien`, el que tira, si está en la lista; `numero`, los segundos que quedan, si los datos lo dicen; el texto no dice si entra. Detrás, siempre, «entra» o «no_entra», con el mismo `quien`.
  Que cambie a menudo y enseñe lo que se está diciendo. Nunca enseñes un resultado antes de contarlo.
- `cara` es la del balón que lo cuenta y `fondo`, el color: se cambia cuando cambia la emoción.
- `tono`: cómo lo dice la voz desde esa escena, corto, concreto y en español: «con guasa», «chafado, con pena», «susurrando, con el corazón a mil», «gritando, con la voz rota», «sin aliento, hundido». Es lo que hace que no suene a robot: ponlo cada vez que cambie la emoción (entre seis y diez veces, siempre en la primera escena) y que se note el contraste. Siempre con marcha: nunca «despacio», «sin prisa», «pausado» ni «relajado». Esos son ejemplos: escribe el que le pega a lo que se dice en cada escena, sin repetir ninguno.
- `silencio`: true si detrás de esa escena hay que callarse medio segundo antes de la respuesta («¿Y sabes cuántos ha perdido?» … «¡NINGUNO!»). Una vez en todo el vídeo, o ninguna.
- `tension`: true en la escena, o en las dos o tres seguidas, en que quien mira aguanta la respiración antes de saber qué pasa: se va la música y solo se oye un latido, hasta la escena que lo resuelve («Boston ganó uno. Y otro. Y otro…» → «¡Los NUEVE primeros!»). Suele ir justo antes del giro o de lo gordo. Una sola vez en todo el vídeo (en las demás escenas, false), o ninguna si la historia no la pide. Nunca en la primera escena ni en la última.
- `efecto`: un sonido que entra con la escena, solo si pega con lo que se cuenta en ella y una vez en todo el vídeo, o ninguna: «publico» (el pabellón grita), «lamento» (el pabellón se lamenta), «bocina» (se acaba el partido), «confeti» (lo celebran).
- `titulo`: dos o tres palabras en mayúsculas. `texto_del_post`: una o dos frases que den ganas de verlo sin contar el final, con un emoji y sin hashtags.
- `lecturas`: cómo se lee en español cada nombre propio extranjero que salga, si un español lo leería mal (Giannis → Yánis).
- Antes de escribir, en `angulos`, tres historias distintas que se podrían contar con estos datos, y en `elegido` la que más engancha y por qué. En `arco`, una frase: qué pregunta abre el gancho, qué quiere esa persona y cómo lo cierra la última escena.
- `hay_historia`: false solo si de verdad no hay nada que le importe a nadie.
"""
REVIEW = """Eres el que comprueba los datos de un vídeo de NBA antes de publicarlo. Te doy DATOS (verdad comprobada) y un GUION.
Apunta en `errores` cada frase que afirme un HECHO que los datos no dicen o que contradicen: un número de otro partido u otra persona, un orden cambiado,
algo inventado (motivos, lesiones, récords, «el mejor», «por primera vez», lo que hizo o pensó el público o el jugador), un resultado mal contado, o algo que dé a entender lo que no fue.
No apuntes las bromas ni las opiniones del narrador, ni las formas de hablar, ni los redondeos hacia el entero más cercano, ni las cosas que cualquiera sabe de la NBA y son ciertas.
Haz las cuentas con cuidado antes de decir que algo está mal. Que falte contexto no es un error. En `motivo`, qué dicen los datos; en `es_falso`, true solo si después de comprobarlo la frase es mentira o está inventada. Si todo está bien, lista vacía.
Después, en `forzadas`, las frases metidas para hacer gracia que no vienen a cuento: un remate que solo comenta lo que se acaba de decir, una comparación con algo que no tiene que ver con la historia, o lo que haría el narrador.
Prueba: quita la frase y lee la de antes y la de después seguidas; si no se pierde nada de la historia y suena más natural, es forzada. Ejemplos: «Yo ahí me voy a casa y no vuelvo», «¡Ni los Reyes Magos aciertan tanto!», «El padre hace las maletas y se deja al hijo» (ya se había dicho que se fue sin él).
NO son forzadas: el gancho y lo que lo desarrolla, el cierre, una reacción corta a lo que acaba de pasar («¡Toma ya!», «¡De veintinueve, tío!»), una pregunta que abre la frase siguiente ni nada que cuente un hecho. Lo normal es que haya una o ninguna.
"""


SHOTS = {"tiro_final": None, "entra": "in", "no_entra": "out"}
TENSION = {"tiro_final": ("casi sin respirar, cada vez más rápido", 0.8), "entra": ("gritando con todas sus fuerzas, la voz rota", 1.0), "no_entra": ("gritando, sin creérselo", 1.0)}  # (tono, segundos de silencio detrás)


def plain(text: str) -> str:
    return unicodedata.normalize("NFD", text.lower()).encode("ascii", "ignore").decode()


def _ask(model: str, body: dict, schema: dict) -> dict | None:
    r = httpx.post(f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent", json=body, timeout=90,
                   headers={"x-goog-api-key": publicar.secret("GEMINI_API_KEY")}).raise_for_status()  # fmt: skip
    out = json.loads(r.json()["candidates"][0]["content"]["parts"][-1]["text"])
    print(model, "·", schema["required"][0])
    return out if all(k in out for k in schema["required"]) else None


def free(now: float) -> list[str]:
    return [m for m in WRITERS if m not in spent and resting.get(m, 0) <= now]


def call(prompt: str, schema: dict, heat: float, spare: tuple = ()) -> dict:
    body = {"contents": [{"parts": [{"text": prompt}]}], "generationConfig": {"temperature": heat, "responseMimeType": "application/json", "responseSchema": schema}}
    for wait in (0, REST, 300):  # se saturan a ratos
        if set(WRITERS) <= spent:
            break
        time.sleep(wait)
        for model in free(time.time()):
            try:
                if out := _ask(model, body, schema):
                    return out
            except (httpx.HTTPError, KeyError, IndexError, ValueError) as e:
                answer = getattr(e, "response", None)
                print(model, type(e).__name__, getattr(answer, "status_code", ""))
                if answer is not None and answer.status_code == 429 and "PerDay" in answer.text:
                    spent.add(model)
                resting[model] = time.time() + REST
    for model in spare:
        if out := _ask(model, body, schema):
            return out
    raise SystemExit("las IA gratuitas no responden o han gastado el cupo de hoy (se renueva a las 9:00)")


VALUE = {tiktok.spell(n): n for n in range(200)} | {tiktok.spell(n)[:-1]: n for n in range(21, 200) if tiktok.spell(n).endswith("uno")} | {tiktok.spell(n): n for n in range(200, 1000, 100)}


def numbers(text: str) -> set[str]:
    """Los números de una frase, en cifras o en letra: "treinta y dos", "14,2", "101-97"."""
    words, out, i = re.findall(r"\d+(?:[.,]\d+)?|[a-z]+", plain(text)), set(), 0
    while i < len(words):
        if words[i][0].isdigit():
            out.add(words[i].replace(".", ","))
        else:
            size = next((k for k in (4, 3, 2, 1) if "".join(words[i:i + k]) in VALUE and words[i] != "y" and words[min(i + k, len(words)) - 1] != "y"), 0)
            if size:
                out.add(str(VALUE["".join(words[i:i + size])]))
                i += size - 1
        i += 1
    return out


def allowed(facts: str) -> set[str]:
    known = numbers(facts) | {"1", "2"}  # «uno» y «dos» son también formas de hablar; si mienten, lo ve `review`
    return known | {str(f(float(n.replace(",", ".")))) for n in known if "," in n for f in (int, round)}


def problems(script: dict, facts: str, scenes: dict, cast: dict) -> list[str]:
    """Lo que el código puede comprobar solo."""
    out, beats, known, words = [], script["escenas"], allowed(facts), set(re.findall(r"[a-z0-9]+", plain(facts)))
    said = " ".join(b["texto"] for b in beats)
    long = any(b.get("escena") == "tiro_final" for b in beats)
    if not 9 <= len(beats) <= (22 if long else 18):
        out.append(f"Tiene {len(beats)} escenas: tienen que ser entre 10 y {20 if long else 16}.")
    if not 75 <= len(said.split()) <= (185 if long else 140):
        out.append(f"Tiene {len(said.split())} palabras: tienen que ser entre 90 y {170 if long else 125}.")
    if re.match(r"\W*(tu no|tu nunca|imagina)", plain(said)):
        out.append(f"«{beats[0]['texto']}»: así empiezan ya muchos vídeos. Otro gancho.")
    if not re.search(r"\byo\b|\bsoy\b", plain(facts)):  # en nuestras predicciones y en «¿Quién soy?» sí se habla en primera persona
        out += [f"«{b['texto']}»: el narrador no habla de sí mismo ni dice lo que haría él. Quita esa frase o cámbiala por algo de la historia." for b in beats if ME.search(plain(b["texto"]))]
    for b, after in zip([{}, *beats], [*beats, {}]):
        if (b.get("escena") == "tiro_final") != (after.get("escena") in ("entra", "no_entra")):
            out.append(f"«{(b or after)['texto']}»: detrás de «tiro_final» va siempre «entra» o «no_entra», y esas dos solo van detrás de «tiro_final».")
    for b in [*beats, {"texto": script["texto_del_post"]}, {"texto": script["titulo"]}]:
        text = " ".join([b["texto"], *b.get("lineas", []), b.get("rotulo", ""), str(b.get("numero") or "")])
        if bad := numbers(text) - known:
            out.append(f"«{b['texto']}»: el número {', '.join(sorted(bad))} no está en los datos.")
        # nombres propios: las mayúsculas que no abren frase
        names = {w for w in re.findall(r"(?<![.!?…¿¡:»«\"] )(?<![¿¡«\"])(?<!^)\b[A-ZÁÉÍÓÚÑ][a-záéíóúñü']{2,}", b["texto"]) if not set(re.findall(r"[a-z0-9]+", plain(w))) <= words}
        if names and b["texto"] != script["titulo"]:
            out.append(f"«{b['texto']}»: {', '.join(sorted(names))} no sale en los datos.")
        if bad := FORBIDDEN.search(text):
            out.append(f"«{b['texto']}»: no se puede decir «{bad[0]}».")
        if re.search(r"[<>\[\]#*_\n]", b["texto"]) or not re.search(r"\w", b["texto"]):
            out.append(f"«{b['texto']}»: sin símbolos raros ni escenas mudas.")
        kind = b.get("escena")
        if kind and kind not in scenes and kind not in ("texto", "jugador", "numero", "tiro", *SHOTS):
            out.append(f"La escena «{kind}» no existe.")
        if kind == "texto" and not (b.get("lineas") and len(b["lineas"]) <= 3 and all(0 < len(x) <= 22 for x in b["lineas"])):
            b["lineas"] = textwrap.wrap(b["texto"], 22)  # sin letras gigantes buenas, sale la frase entera
        if kind == "texto" and not 1 <= len(b["lineas"]) <= 4:
            out.append(f"«{b['texto']}»: a la escena «texto» le faltan `lineas` cortas.")
        if kind == "jugador" and not (b.get("quien") and len(b["quien"]) <= 2 and set(b["quien"]) <= set(cast)):
            out.append(f"«{b['texto']}»: `quien` tiene que ser uno o dos de {', '.join(cast)}.")
        if kind in SHOTS and not set(b.get("quien") or []) <= set(cast):
            out.append(f"«{b['texto']}»: `quien` tiene que ser de {', '.join(cast)}, o ir vacío.")
        if kind == "numero" and not (b.get("numero") and b.get("rotulo")):
            out.append(f"«{b['texto']}»: a la escena «numero» le falta `numero` o `rotulo`.")
    if script["escenas"] and re.search(r"\?.*\b(tu|vosotros|opinas|crees|dirias|comentarios?)\b|\b(tu|vosotros|opinas|crees|dirias|comentarios?)\b.*\?", plain(script["escenas"][-1]["texto"])):
        out.append("El cierre no le pregunta nada al que mira: cierra la historia del gancho.")
    return out


def review(script: dict, facts: str, picky: bool = True) -> list[str]:
    """Otra IA compara cada frase, y lo que se lee en pantalla, con los datos. Con `picky`, caza también las gracias forzadas."""
    lines = [f"{i}. {b['texto']}" + (f" [en pantalla: {' '.join([*b.get('lineas', []), str(b.get('numero') or ''), b.get('rotulo', '')]).strip()}]" if b["escena"] in ("texto", "numero", "jugador", *SHOTS) else "")
             for i, b in enumerate(script["escenas"], 1)]  # fmt: skip
    text = {"type": "STRING"}
    schema = {"type": "OBJECT", "required": ["errores", "forzadas"], "properties": {"forzadas": {"type": "ARRAY", "items": {"type": "OBJECT", "required": ["frase", "motivo"], "properties": {"frase": text, "motivo": text}}}, "errores": {"type": "ARRAY", "items": {"type": "OBJECT", "required": ["frase", "motivo", "es_falso"], "propertyOrdering": ["frase", "motivo", "es_falso"], "properties": {"frase": text, "motivo": text, "es_falso": {"type": "BOOLEAN"}}}}}}
    found = call(f"{REVIEW}\nDATOS\n{facts}\n\nGUION\n" + "\n".join(lines) + f"\nTexto del post: {script['texto_del_post']}", schema, 0, (SPARE,))
    return [f"«{e['frase']}»: {e['motivo']}" for e in found["errores"] if e["es_falso"]] + [f"«{e['frase']}»: suena forzada y no cuenta nada. Quítala y une la de antes con la de después; no la cambies por otra gracia." for e in found["forzadas"] if picky]


def viz(b: dict, scenes: dict, cast: dict) -> dict:
    """El dibujo de una escena (src/tiktok/types.ts)."""
    if b["escena"] in scenes:
        return scenes[b["escena"]]
    if b["escena"] in SHOTS:
        who = {"who": cast[b["quien"][0]]} if b.get("quien") else {}
        if end := SHOTS[b["escena"]]:
            return {"kind": "last", "end": end} | who
        return {"kind": "last"} | who | ({"clock": [b["numero"] + 1.4, b["numero"]]} if b.get("numero") else {})  # ESPN apunta el tiro cuando llega al aro
    label = b.get("rotulo", "").upper()
    if b["escena"] == "jugador":
        first, *other = b["quien"]
        pose = b.get("pose") or "stand"
        return {"kind": "dolls", "who": [cast[first] | {"pose": pose}, *(cast[o] | {"pose": "sad" if pose == "cheer" else "stand"} for o in other)]} | ({"title": label[:26]} if label else {})
    if b["escena"] == "numero":
        return {"kind": "count", "from": 0, "to": b["numero"], "label": label}
    if b["escena"] == "tiro":
        return {"kind": "shot", "label": label[:12] or "¡DENTRO!"}
    return {"kind": "shout", "lines": [x.upper() for x in b["lineas"]]}


def act(scenes: list[dict], beats: list[dict]) -> None:
    """Los silencios; y cómo se vive el tiro decisivo, que sin esto la voz lo cuenta de pasada."""
    for done in [done for b, done in zip(scenes[:-1], beats) if b.get("silencio")][:2]:
        done["hold"] = SILENCE
    asked = [0 < i < len(scenes) - 1 and b["escena"] not in SHOTS and bool(b.get("tension") or scenes[i + 1]["escena"] == "tiro_final") for i, b in enumerate(scenes)]
    if any(asked):  # un solo momento de tensión, y corto: si hay tiro decisivo, el que lleva hasta él
        shot = next((i for i, b in enumerate(scenes) if b["escena"] == "tiro_final"), 0)
        end = shot if shot and asked[shot - 1] else next(i for i in range(asked.index(True), len(asked)) if not asked[i])
        for done in [done for i, done in enumerate(beats) if end - 3 <= i < end and all(asked[i:end])]:
            done["tense"] = True
    kinds = ["", *(b["escena"] for b in scenes), ""]
    for (before, kind, after), b, done in zip(zip(kinds, kinds[1:], kinds[2:]), scenes, beats):
        if kind in TENSION:
            style, hold = TENSION[kind]
            done |= {"style": b.get("tono") or style, "hold": 0 if SHOTS[kind] and after == "tiro_final" else hold, "power": 0}  # fallan y sigue viva: sin respiro
        elif before in TENSION:
            done["style"] = b.get("tono") or "sin aliento, casi sin voz"
        if SHOTS.get(before):
            done["text"] = ("<gasp> " if kind == "tiro_final" else "<exhales> ") + done["text"]


def write(guion: dict, before: list[str] = ()) -> dict | None:
    """El guion listo para grabar, o None si con estos datos no hay historia. `before`: lo que ya se contó en las otras versiones."""
    told = [b["text"] or (b["options"][0][0] if b["viz"]["kind"] != "shout" else "") for b in guion["beats"]]
    facts = "\n".join([f"El tema: {guion['about']}.", *(t for t in told if t), *guion.get("facts", [])])
    scenes = {f"plano_{i}": b["viz"] for i, b in enumerate(guion["beats"], 1) if b["viz"]["kind"] not in ("shout", "web", "dolls", "last")} | guion.get("scenes", {})
    cast = {w["name"]: {k: v for k, v in w.items() if k in ("name", "team", "num", "skin")} for b in guion["beats"] if b["viz"]["kind"] in ("dolls", "split") for w in (b["viz"]["who"] if isinstance(b["viz"]["who"], list) else [b["viz"]["who"]])} | guion.get("cast", {})
    drawn = "\n".join(f"- {k}: {json.dumps({x: y for x, y in v.items() if x != 'who'}, ensure_ascii=False)}" for k, v in scenes.items())
    task = f"{PROMPT}\nDATOS\n{facts}\n\nESCENAS YA HECHAS\n{drawn or 'ninguna'}\n\nJUGADORES PARA «jugador»: {', '.join(cast) or 'ninguno: no uses esa escena'}\n"
    if before:
        task += "\nYA HAY ESTAS VERSIONES Y NO HAN CONVENCIDO. Cuenta OTRA historia con los mismos datos: otro ángulo, otro gancho y otro final.\n" + "\n---\n".join(before)
    text, many = {"type": "STRING"}, lambda x: {"type": "ARRAY", "items": x}
    beat = {"type": "OBJECT", "required": ["texto", "escena", "cara", "fondo", "tension"], "properties": {
        "texto": text, "tono": text, "silencio": {"type": "BOOLEAN"}, "tension": {"type": "BOOLEAN"}, "efecto": {"type": "STRING", "enum": [*SOUNDS]}, "escena": {"type": "STRING", "enum": ["texto", *(["jugador"] if cast else []), "numero", "tiro", *SHOTS, *scenes]}, "lineas": many(text),
        "quien": many({"type": "STRING", "enum": [*cast] or ["-"]}), "pose": {"type": "STRING", "enum": POSES}, "numero": {"type": "INTEGER"}, "rotulo": text,
        "cara": {"type": "STRING", "enum": MOODS}, "fondo": {"type": "STRING", "enum": COLORS}}}  # fmt: skip
    order = ["angulos", "elegido", "hay_historia", "arco", "titulo", "escenas", "texto_del_post", "lecturas"]
    schema = {"type": "OBJECT", "required": order, "propertyOrdering": order, "properties": {
        "angulos": many(text), "elegido": text, "hay_historia": {"type": "BOOLEAN"}, "arco": text, "titulo": text, "escenas": many(beat), "texto_del_post": text,
        "lecturas": many({"type": "OBJECT", "required": ["nombre", "lectura"], "properties": {"nombre": text, "lectura": text}})}}  # fmt: skip
    fix = ""
    for turn in range(ROUNDS):
        script = call(task + fix, schema, 1.0)
        if not script["hay_historia"]:
            print("sin historia:", script["elegido"])
            return None
        wrong = problems(script, facts + "\n" + drawn, scenes, cast) or review(script, facts + "\n" + drawn, turn < ROUNDS - 2)  # al final, mejor un vídeo con una gracia de más que ninguno
        if not wrong:
            break
        print(f"vuelta {turn + 1}, a corregir:", *wrong, sep="\n  ")
        fix = "\n\nTU VERSIÓN ANTERIOR\n" + json.dumps(script["escenas"], ensure_ascii=False) + "\n\nTIENE ESTOS FALLOS. Arréglalos sin perder la gracia y sin tocar lo que estaba bien:\n- " + "\n- ".join(wrong)
    else:
        raise SystemExit("el guion sigue diciendo cosas que no están en los datos")
    beats = [{"text": b["texto"].strip(), "bg": b["fondo"], "mood": b["cara"], "viz": viz(b, scenes, cast)} | ({"style": b["tono"]} if b.get("tono") else {})
             | ({"sfx": [SOUNDS[b["efecto"]]]} if b.get("efecto") else {}) for b in script["escenas"]]  # fmt: skip
    act(script["escenas"], beats)
    beats[0].setdefault("style", "contándole una historia a un amigo, rápido y con guasa")
    if web := next((b for b in guion["beats"] if b["viz"]["kind"] == "web"), None):  # la mención a la web, al final: en medio corta la historia
        beats.append({k: web[k] for k in ("bg", "mood", "viz")} | {"text": random.choice(web["options"])[0]})
    everything = " ".join(b["text"] for b in beats)
    say = {k: v for k, v in SAY.items() if k in everything} | {p["nombre"]: p["lectura"] for p in script["lecturas"]
           if p["nombre"] in everything and not any(k in p["nombre"] for k in SAY) and 2 < len(p["nombre"]) and re.fullmatch(r"[A-Za-zÁÉÍÓÚÜÑáéíóúüñ' -]{2,40}", p["lectura"])}  # fmt: skip
    hashtags = " ".join(re.findall(r"#\w+", guion["caption"]))
    caption = " ".join([script["texto_del_post"].replace("🏀", "").strip(), *(["Más datos en gipsy365.com"] if web else []), "🏀", hashtags])
    return {k: guion[k] for k in LOOK if k in guion} | {"slug": guion["slug"], "song": SONGS[(guion.get("start", 0) // 3600 + guion.get("start", 0) // 86400 + len(before)) % len(SONGS)], "title": script["titulo"].upper()[:28], "caption": caption, "say": say, "beats": beats}


def check() -> None:
    resting[WRITERS[0]] = 100
    assert free(99) == [*WRITERS[1:]] and free(100) == [*WRITERS]
    resting.clear()
    assert numbers("Metió treinta y dos puntos, 14,2 de media, 101-97, y veintiún rebotes") == {"32", "14,2", "101", "97", "21"}
    assert numbers("ciento diecinueve a ciento once") == {"119", "111"} and numbers("yo y tú, uno y otro") == {"1"}
    assert {"14", "28"} <= allowed("14,2 puntos y 28,0") and "15" not in allowed("14,2 puntos")
    ok = {"titulo": "LA REVANCHA", "texto_del_post": "Mira esto 😳", "escenas": [{"texto": f"Pues mira lo que hizo Suggs esta noche tan rara {'a' * (i + 1)}.", "escena": "tiro"} for i in range(9)]}
    facts, wrong = "Suggs metió 45 puntos.", lambda **kw: problems(ok | {"escenas": [ok["escenas"][0] | kw, *ok["escenas"][1:]]}, facts, {}, {"Suggs": {}})
    assert not wrong() and not wrong(texto="Suggs metió cuarenta y cinco puntos de los suyos, y tan tranquilo.")
    assert wrong(texto="Suggs metió cuarenta y seis puntos de los suyos, y tan tranquilo.") and wrong(texto="Esto lo vio hasta Curry desde el sofá de su casa.")
    assert wrong(texto="Yo ahí me voy a casa y no vuelvo.") and wrong(texto="A mí me pasa eso y no salgo de la cama.") and not wrong(texto="Se me olvidaba lo mejor: Suggs acabó con cuarenta y cinco.")
    assert wrong(texto="¿Tú no tienes el típico colega que nunca destaca?") and not problems(ok | {"escenas": [ok["escenas"][0] | {"texto": "Yo digo que Suggs mete cuarenta y cinco."}, *ok["escenas"][1:]]}, "Yo dije que Suggs metió 45.", {}, {})
    assert not FORBIDDEN.search("para rematar, un balón disputado") and FORBIDDEN.search("lo va a matar")
    assert wrong(texto="Yo aposté por él desde el primer día, que conste.") and wrong(escena="numero", numero=46, rotulo="PUNTOS") and wrong(escena="jugador", quien=["Curry"])
    last = lambda *kinds: problems(ok | {"escenas": [b | {"escena": k} for b, k in zip(ok["escenas"], [*kinds, *["tiro"] * 9])]}, facts, {}, {"Suggs": {}})
    assert not last("tiro_final", "no_entra", "tiro_final", "entra") and last("tiro_final", "tiro") and last("entra")
    ending = lambda text: problems(ok | {"escenas": [*ok["escenas"][:-1], ok["escenas"][-1] | {"texto": text}]}, facts, {}, {"Suggs": {}})
    assert not ending("¿Será esta la vez? ¿O le sigue teniendo la misma manía de siempre?") and ending("¿Y tú qué opinas de todo esto que ha hecho Suggs?") and ending("¿Racha o casualidad? Te leo en los comentarios, venga.")
    global call
    real, call = call, lambda *_: {"errores": [{"frase": "a", "motivo": "b", "es_falso": False}], "forzadas": [{"frase": "¡Ni los Reyes Magos!", "motivo": "c"}]}
    assert len(review(ok, facts)) == 1 and not review(ok, facts, picky=False)
    call = real
    said = [{"text": k, "mood": "worried"} for k in ("tiro_final", "no_entra", "tiro_final", "entra", "texto")]
    act([{"escena": b["text"]} for b in said], said)
    assert [b.get("power") for b in said] == [0, 0, 0, 0, None]
    asked = [{"text": "¿Sabes cuántos ha perdido?", "mood": "worried"}, {"text": "¡Ninguno!", "mood": "shocked"}]
    act([{"escena": "texto", "silencio": True}, {"escena": "texto", "silencio": True}], asked)
    assert asked[0] | {"hold": SILENCE} == asked[0] and "hold" not in asked[1]
    assert [b["text"].split()[0] for b in said] == ["tiro_final", "no_entra", "<gasp>", "entra", "<exhales>"] and [b.get("hold") for b in said] == [0.8, 0, 0.8, 1.0, None]
    tense = lambda *scenes: (lambda beats: act([{"escena": e, "tension": x} for e, x in scenes], beats) or "".join("x" if b.get("tense") else "." for b in beats))([{"text": "a", "mood": "calm"} for _ in scenes])
    T, F = ("texto", True), ("texto", False)
    assert tense(T, T, T, F, T, F) == ".xx..." and tense(F, T, T, T, T, F) == "..xxx." and tense(F, F, T) == "..." and tense(F, F) == ".."
    assert tense(F, T, F, ("tiro_final", True), ("entra", False), F) == ".xx..." and tense(F, T, F, F, ("tiro_final", False), ("entra", False), F) == "...x..."
    assert viz({"escena": "tiro_final", "quien": ["Suggs"], "numero": 2}, {}, {"Suggs": {"num": "4"}}) == {"kind": "last", "who": {"num": "4"}, "clock": [3.4, 2]}


if __name__ == "__main__":
    check()
    for path in sys.argv[1:]:
        done = write(json.loads(Path(path).read_text(encoding="utf-8")))
        print("\n#####", Path(path).stem, "|", done and done["title"], "|", done and done["caption"])
        for b in done["beats"] if done else []:
            print(f"  {b['text']}   · {b['viz']['kind']} {b.get('style', '')}")
