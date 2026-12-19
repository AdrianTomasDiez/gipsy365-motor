"""Los vídeos del día de TikTok, en la nube (.github/workflows/tiktok.yml). Desde app/video:

  python diario.py make      el guion que manda el motor (variable GUION) → vídeo, borrador en Buffer y mensaje en Discord
  python diario.py again     otro vídeo con los mismos datos (botón «Otro»; variable MESSAGE)
  python diario.py publish   publica el borrador (botón «Publicar»; variables POST y MESSAGE)
  python diario.py failed    avisa en Discord de que el vídeo no ha salido

El guion llega con los datos ya puestos (app/backend/bet321/notify/tiktok.py). Aquí una IA gratuita le da otra forma a las
frases, pero solo puede tocar las palabras de relleno (FILLER): la que cambie algo más se queda como estaba. Cada vídeo guarda su guion
y su borrador en tiktok-<mensaje de Discord>.json, en la release "db". «Otro» no borra nada: las versiones de un vídeo comparten `group`
(el mensaje de la primera) y, al publicar una, se van las demás.
"""
import json, os, random, re, subprocess, sys, time, unicodedata
from pathlib import Path

import httpx

import publicar
import tiktok

SLUG = Path("out/auto.json")
WRITERS = ("gemini-3.8-flash", "gemini-3.6-flash", "gemini-3.5-flash-lite")  # si uno no va o llega a su tope gratis, el siguiente
MAX_MB = 9  # Discord deja 10 MB por archivo a un bot
FORBIDDEN = re.compile(publicar.BANNED.pattern + r"|gilipollas|cabr[oó]n|put[ao]|mierda|imb[eé]cil|idiota|subnormal|desgraciad|muerto|matar|racis", re.I)
# lo único que la IA puede poner o quitar. El 19/12/2026 cambió «¡y 11!» por «¡y mete 11!»: el número es el mismo y es mentira.
# Nunca van aquí «no», «ni», «casi», verbos de jugar ni cantidades.
FILLER = set("a ah ahora al asi aqui bueno chaval claro claramente con cuidado de digo dije eh el en encima entonces es eso ese este fijo hombre hoy la lo "
             "me mi mira mirad mismo mucho muy ojito ojo oye para pero por porque pues que sabes si sumando tio toca un va vale vamos ver voy y ya yo".split())
LOOK = ("title", "set", "cut", "wear", "ticker", "tempo")  # lo que cambia de un formato a otro (src/tiktok/types.ts)
# nombres que la voz leía mal y ya están comprobados; los demás los propone la IA
SAY = {"Gipsy365": "Yipsi tres seis cinco", "Jalen": "Yéilen", "Suggs": "Sags", "Giddey": "Guídi", "Wizards": "Uízards", "Thunder": "Zánder", "Brunson": "Bránson", "Reaves": "Rívs",
       "Austin": "Óstin", "Stephen": "Stéfen", "Curry": "Cárri", "Banchero": "Bankéro", "Luka Doncic": "Luka Dónchich", "Caleb": "Kéileb", "Kyshawn": "Kaishon", "George": "Yorch"}
PROMPT = """Eres el guionista de un TikTok de NBA en español de España. Quien lo cuenta es un aficionado joven. Tono de hoy: {tono}.
Frases cortas, habladas, con chispa, como a un amigo. Nada de locutor, nada de «brutal» ni «increíble».

Te paso las frases del vídeo, en orden. Las que llevan [FIJA] no se tocan: están para que sepas qué viene antes y después.
Reescribe las demás para que suenen más naturales y distintas cada día, sin cambiar lo que dicen:
- Los mismos números, con cifras, y los mismos nombres, verbos y negaciones, en el mismo orden.
- Solo puedes quitar, poner o cambiar coletillas de hablar: pues, mira, ojo, oye, tío, vale, eh, claro, bueno, que yo digo que…
- Como mucho una coletilla cada tres frases, y nunca al final de la frase. Las demás, déjalas casi igual.
- Igual de largas o más cortas. Que enlacen entre ellas.
- Sin insultos, sin tacos y sin nada de apuestas, cuotas, dinero ni casas.
Devuelve todas las frases, también las fijas, en el mismo orden. En `say`, cómo se lee en español de España cada nombre propio
extranjero que aparezca, si un español lo leería mal (por ejemplo Giannis → Yánis, Goga Bitadze → Goga Bitádze).

"""


# «acabé con 35 puntos, bueno.»: la IA de reserva lo pone en todas las frases y suena a robot
TAIL = re.compile(r",\s*(ah|bueno|chaval|claro|hombre|mira|ojo|oye|pues|t[ií]o|vale)[.!?…]*$", re.I)


def plain(text: str) -> str:
    return unicodedata.normalize("NFD", text.lower()).encode("ascii", "ignore").decode()


def keeps(old: str, new: str, names: list[str]) -> bool:
    """¿La frase nueva dice lo mismo que la de los datos? Las palabras que no son de relleno, las mismas y en el mismo orden."""
    filler = FILLER - {w for n in names for w in plain(n).split()}  # «da» o «de» pueden ser parte de un nombre
    facts = lambda t: [w for w in re.findall(r"[a-z0-9]+(?:['-][a-z0-9]+)*", plain(t)) if w not in filler]
    return bool(facts(old) == facts(new) and len(new) <= len(old) * 1.4 + 12 and not FORBIDDEN.search(new) and (TAIL.search(old) or not TAIL.search(new)) and not re.search(r"[<>\[\]#*_\n]", new))  # fmt: skip


def ask(lines: list[str], tone: str) -> dict:
    schema = {"type": "OBJECT", "required": ["frases", "say"], "properties": {
        "frases": {"type": "ARRAY", "items": {"type": "STRING"}},
        "say": {"type": "ARRAY", "items": {"type": "OBJECT", "required": ["nombre", "lectura"],
                                           "properties": {"nombre": {"type": "STRING"}, "lectura": {"type": "STRING"}}}}}}  # fmt: skip
    body = {"contents": [{"parts": [{"text": PROMPT.replace("{tono}", tone) + "\n".join(f"{i}. {t}" for i, t in enumerate(lines, 1))}]}],
            "generationConfig": {"temperature": 1.1, "responseMimeType": "application/json", "responseSchema": schema}}  # fmt: skip
    for model in WRITERS:
        try:
            r = httpx.post(f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent", json=body, timeout=90,
                           headers={"x-goog-api-key": publicar.secret("GEMINI_API_KEY")}).raise_for_status()  # fmt: skip
            out = json.loads(r.json()["candidates"][0]["content"]["parts"][-1]["text"])
            if len(out["frases"]) == len(lines):
                return out
            print(model, "ha devuelto otro número de frases")
        except (httpx.HTTPError, KeyError, IndexError, ValueError) as e:
            print(model, type(e).__name__, getattr(getattr(e, "response", None), "status_code", ""))
    return {"frases": lines, "say": []}  # sin IA sale con las frases de los datos


def write(guion: dict) -> dict:
    """El guion listo para grabar: elige el gancho y demás frases con opciones, y reescribe las otras."""
    beats = json.loads(json.dumps(guion["beats"]))
    for b in beats:
        if options := b.pop("options", None):
            b["text"], lines = random.choice(options)
            if lines:
                b["viz"]["lines"] = lines
        b["fixed"] = b.pop("fixed", False) or b["viz"]["kind"] == "shout"  # lo que sale en gigante tiene que ser lo que se oye
    out = ask([f"[FIJA] {b['text']}" if b["fixed"] else b["text"] for b in beats], next((b["style"] for b in beats if b.get("style")), "cabreado pero gracioso"))
    for b, new in zip(beats, out["frases"]):
        new = new.strip()
        if not b.pop("fixed"):
            good = keeps(b["text"], new, guion["names"])
            print("✔" if good else "✘", b["text"], "→", new)
            b["text"] = new if good else b["text"]
    everything = " ".join(b["text"] for b in beats)
    say = {k: v for k, v in SAY.items() if k in everything} | {p["nombre"]: p["lectura"] for p in out["say"]
           if p["nombre"] in everything and not any(k in p["nombre"] for k in SAY) and 2 < len(p["nombre"]) and re.fullmatch(r"[A-Za-zÁÉÍÓÚÜÑáéíóúüñ' -]{2,40}", p["lectura"])}  # fmt: skip
    return {k: guion[k] for k in LOOK if k in guion} | {"slug": guion["slug"], "caption": guion["caption"], "say": say, "beats": beats}


def discord(method: str, path: str, body: dict | None = None, video: Path | None = None) -> dict:
    files = {"files[0]": (video.name, video.read_bytes(), "video/mp4")} if video else None
    r = httpx.request(method, "https://discord.com/api/v10" + path, timeout=120, headers={"Authorization": "Bot " + publicar.secret("DISCORD_BOT_TOKEN")},
                      **({"data": {"payload_json": json.dumps(body)}, "files": files} if files else {"json": body}))  # fmt: skip
    if r.status_code != 404:
        r.raise_for_status()
    return r.json() if r.content else {}


def messages() -> str:
    return f"/channels/{publicar.secret('DISCORD_TIKTOK_CHANNEL')}/messages"


def buttons(start: int, post: str = "") -> list[dict]:
    """Los botones del mensaje; los atiende el Worker de Cloudflare, que no deja publicar con el partido empezado."""
    ok = {"type": 2, "style": 3, "label": "Publicar", "emoji": {"name": "✅"}, "custom_id": f"tt:ok:{start}:{post}"}
    new = {"type": 2, "style": 2, "label": "Otro", "emoji": {"name": "🔄"}, "custom_id": f"tt:new:{start}"}
    return [{"type": 1, "components": [ok, new] if post else [new]}]


def gh(*args: str) -> bool:
    return subprocess.run(["gh", "release", *args], check=False).returncode == 0


def card(message: str) -> Path:
    return Path(f"out/tiktok-{message}.json")


def load(message: str) -> dict:
    card(message).unlink(missing_ok=True)
    gh("download", "db", "-p", card(message).name, "-O", str(card(message)), "--clobber")
    return json.loads(card(message).read_text(encoding="utf-8")) if card(message).exists() else {}


def save(message: str, state: dict) -> None:
    card(message).write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
    gh("upload", "db", str(card(message)), "--clobber")


def drop(message: str, post: str) -> None:
    """Fuera la ficha de un vídeo y su borrador (si se publicó, publicar.remove no lo toca)."""
    try:
        if post:
            publicar.remove(post)
    except SystemExit as e:  # si ya lo borraron a mano, vale igual
        print(e)
    gh("delete-asset", "db", card(message).name, "--yes")


def cards() -> dict[str, dict]:
    """{mensaje: ficha} de todos los vídeos sin publicar."""
    r = subprocess.run(["gh", "release", "view", "db", "--json", "assets", "-q", ".assets[].name"], capture_output=True, text=True, check=True)
    return {m: state for m in re.findall(r"^tiktok-(\d+)\.json$", r.stdout, re.MULTILINE) if (state := load(m))}


def versions(found: dict[str, dict], message: str) -> list[str]:
    """Los mensajes de todas las versiones del mismo vídeo, la primera delante."""
    group = found.get(message, {}).get("group", message)
    return sorted((m for m, state in found.items() if state.get("group", m) == group), key=int)


def tidy() -> None:
    """Los vídeos que ya han caducado sin publicarse."""
    for message, state in cards().items():
        if state["guion"]["start"] < time.time():
            drop(message, state["post"])


def restore(message: str, state: dict) -> None:
    """Devuelve los botones a un vídeo: el Worker los quita al pulsar y añade «⏳ …» al texto."""
    text = discord("GET", f"{messages()}/{message}").get("content", "").split("\n\n⏳")[0]
    if text:
        discord("PATCH", f"{messages()}/{message}", {"content": text, "components": buttons(state["guion"]["start"], state["post"])})


def make(guion: dict, group: str = "", number: int = 1) -> str:
    assert guion["start"] > time.time(), "este vídeo ya ha caducado"
    ready = write(guion)
    SLUG.write_text(json.dumps(ready, ensure_ascii=False, indent=1), encoding="utf-8")
    for attempt in range(3):  # a veces la voz se come una frase: se graba otra vez
        Path(f"out/voz-{ready['slug']}.wav").unlink(missing_ok=True)
        try:
            tiktok.main(str(SLUG))
            break
        except AssertionError as e:
            print("toma repetida:", e)
            if attempt == 2:
                raise
            time.sleep(25)  # el plan gratis da 3 audios por minuto
    video, small = Path(f"out/tiktok-{ready['slug']}.mp4"), Path("out/para-discord.mp4")
    seconds = json.loads(Path("src/tiktok/actual.json").read_text(encoding="utf-8"))["total"] / tiktok.FPS
    subprocess.run(["npx", "remotion", "ffmpeg", "-y", "-loglevel", "error", "-i", str(video), "-vf", "scale=720:-2", "-c:v", "libx264", "-b:v",
                    f"{int(MAX_MB * 8000 / seconds) - 160}k", "-maxrate", f"{int(MAX_MB * 8000 / seconds) - 100}k", "-bufsize", "2M", "-c:a", "aac", "-b:a", "96k",
                    str(small)], check=True, shell=tiktok.ON_PC)  # fmt: skip
    post = publicar.draft(str(SLUG))
    sent = discord("POST", messages(), {"content": f"🎬 **{guion.get('title', 'TIKTOK DE HOY')}** · {guion['about']}{f' · versión {number}' if number > 1 else ''}\n{ready['caption']}\n\n"
                                                   f"-# Míralo con sonido. «Otro» hace una versión más y guarda esta; al publicar una, se borran las demás. Se puede publicar hasta <t:{guion['start']}:f>", "components": buttons(guion["start"], post)}, small)  # fmt: skip
    save(sent["id"], {"guion": guion, "post": post, "group": group or sent["id"], "number": number})
    return sent["id"]


def publish(post: str, message: str) -> None:
    assert re.fullmatch(r"[0-9a-f]{24}", post) and message.isdigit(), "botón raro"
    found = cards()  # antes de publicar: si esto falla, aún no ha pasado nada
    done = publicar.publish(post)
    if done["status"] == "sent":
        drop(message, "")  # sin ficha no pueden volver los botones: así no se publica dos veces
        discord("PATCH", f"{messages()}/{message}", {"content": f"✅ **Publicado en TikTok:** {done['externalLink'] or 'lo verás en tu perfil'}", "components": []})
        for other in versions(found, message):  # publicada una, las demás versiones sobran
            if other != message:
                drop(other, found[other]["post"])
                discord("DELETE", f"{messages()}/{other}")
    else:
        why = (done.get("error") or {}).get("message") or "Buffer sigue en ello, mira tu perfil dentro de un rato"
        discord("POST", messages(), {"content": f"⚠️ No consta como publicado: {why[:300]}"})


if __name__ == "__main__":
    Path("out").mkdir(exist_ok=True)
    assert keeps("Y a falta de 7 minutos llevaba 10 justos.", "Pues mira, a falta de 7 minutos llevaba 10 justos.", [])
    assert not keeps("Va, tiro libre... ¡y 11!", "Va, tiro libre... ¡y mete 11!", []) and not keeps("Digo que no pasa de 30.", "Digo que pasa de 30.", [])
    assert not keeps("Llevaba 10 justos.", "Llevaba 11 justos.", []) and not keeps("Hoy voy con Goga Bitadze.", "Hoy voy con Goga.", ["Goga Bitadze"])
    assert not keeps("Y encima su equipo ganó.", "Y encima su equipo ganó por tres.", []) and not keeps("No pasa de 10.", "Mi pick: no pasa de 10.", [])
    assert not keeps("Acabé con 35 puntos.", "Acabé con 35 puntos, bueno.", [])
    three = {"5": {"group": "5"}, "9": {"group": "5"}, "7": {}, "12": {"group": "5"}}
    assert versions(three, "9") == versions(three, "5") == ["5", "9", "12"] and versions(three, "7") == ["7"]
    action = sys.argv[1]
    message = os.environ.get("MESSAGE", "")
    assert not message or message.isdigit(), "mensaje raro"
    if action == "make":
        make(json.loads(os.environ["GUION"]))
        tidy()
    elif action == "again":
        found = cards()
        assert message in found, "no encuentro los datos de ese vídeo"
        old, same = found[message], versions(found, message)
        new = make(old["guion"], same[0] if "group" not in old else old["group"], max(found[m].get("number", 1) for m in same) + 1)
        if load(message):
            restore(message, old)
        else:  # mientras se hacía se ha publicado otra versión: esta ya no pinta nada
            drop(new, load(new)["post"])
            discord("DELETE", f"{messages()}/{new}")
    elif action == "publish":
        publish(os.environ["POST"], message)
    elif action == "failed":
        old = load(message) if message else {}
        if old:  # el vídeo sigue ahí: se le devuelven los botones para probar otra vez
            restore(message, old)
        state = old or ({"guion": json.loads(os.environ["GUION"]), "post": ""} if os.environ.get("GUION") else {})
        about = f" ({state['guion']['about']})" if state else ""
        sent = discord("POST", messages(), {"content": f"⚠️ Este TikTok ha fallado{about}. Prueba otra vez con {'su' if old else 'el'} botón; si sigue igual, díselo a Claude.",
                                            "components": buttons(state["guion"]["start"], "") if state and not old else []})  # fmt: skip
        if state and not old:
            save(sent["id"], state)  # para que el botón «Otro» de este aviso sepa qué vídeo repetir
