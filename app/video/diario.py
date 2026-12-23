"""Los vídeos del día de TikTok, en la nube (.github/workflows/tiktok.yml). Desde app/video:

  python diario.py make      el guion que manda el motor (variable GUION) → vídeo, borrador en Buffer y mensaje en Discord
  python diario.py again     otra historia con los mismos datos (botón «Otro»; variable MESSAGE)
  python diario.py publish   publica el borrador (botón «Publicar»; variables POST y MESSAGE)
  python diario.py failed    avisa en Discord de que el vídeo no ha salido
  python diario.py ready guiones/<slug>.json [mensaje de la versión anterior]   desde el PC: deja en Discord, con su botón, un vídeo hecho a mano y ya montado (tiktok.py).
                             El guion lleva además `about` (partido y nombres completos: el motor avisa si uno es baja), `start` y `tweet`

Del motor llega un dosier con los datos (app/backend/bet321/notify/tiktok.py y dossier.py) y guionista.py lo convierte en una historia,
o en nada si no la hay. Cada vídeo guarda su dosier, lo que se contó (`told`) y su borrador en tiktok-<mensaje de Discord>.json, en la release "db". «Otro» no borra nada: las versiones de un vídeo comparten `group`
(el mensaje de la primera) y, al publicar una, se van las demás.
"""
import json, os, re, subprocess, sys, time, wave
from datetime import datetime
from pathlib import Path

import httpx

import guionista
import publicar
import tiktok

SLUG = Path("out/auto.json")
MAX_MB = 9  # Discord deja 10 MB por archivo a un bot


def discord(method: str, path: str, body: dict | None = None, video: Path | None = None) -> dict:
    files = {"files[0]": (video.name, video.read_bytes(), "video/mp4")} if video else None
    r = httpx.request(method, "https://discord.com/api/v10" + path, timeout=120, headers={"Authorization": "Bot " + publicar.secret("DISCORD_BOT_TOKEN")},
                      **({"data": {"payload_json": json.dumps(body)}, "files": files} if files else {"json": body}))  # fmt: skip
    if r.status_code != 404:
        r.raise_for_status()
    return r.json() if r.content else {}


def messages() -> str:
    return f"/channels/{publicar.secret('DISCORD_TIKTOK_CHANNEL')}/messages"


def buttons(start: int, post: str = "", again: bool = True) -> list[dict]:
    """Los botones del mensaje; los atiende el Worker de Cloudflare, que no deja publicar con el partido empezado."""
    ok = {"type": 2, "style": 3, "label": "Publicar", "emoji": {"name": "✅"}, "custom_id": f"tt:ok:{start}:{post}"}
    new = {"type": 2, "style": 2, "label": "Otro", "emoji": {"name": "🔄"}, "custom_id": f"tt:new:{start}"}
    return [{"type": 1, "components": [ok, new] if post and again else [ok] if post else [new]}]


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
        discord("PATCH", f"{messages()}/{message}", {"content": text, "components": buttons(state["guion"]["start"], state["post"], "tweet" not in state)})


def offer(path: Path, text: str, start: int, again: bool = True) -> tuple[str, str]:
    """Un vídeo montado: borrador en Buffer y mensaje en Discord con su botón. Devuelve (mensaje, borrador)."""
    guion, small = json.loads(path.read_text(encoding="utf-8")), Path("out/para-discord.mp4")
    slug = guion["slug"]
    with wave.open(f"out/voz-{slug}.wav") as w:
        seconds = w.getnframes() / w.getframerate() + sum(b.get("hold", 0) for b in guion["beats"])  # el vídeo dura esto o algo menos
    subprocess.run(["npx", "remotion", "ffmpeg", "-y", "-loglevel", "error", "-i", f"out/tiktok-{slug}.mp4", "-vf", "scale=720:-2", "-c:v", "libx264", "-b:v",
                    f"{int(MAX_MB * 8000 / seconds) - 160}k", "-maxrate", f"{int(MAX_MB * 8000 / seconds) - 100}k", "-bufsize", "2M", "-c:a", "aac", "-b:a", "96k",
                    str(small)], check=True, shell=tiktok.ON_PC)  # fmt: skip
    post = publicar.draft(str(path))
    return discord("POST", messages(), {"content": f"{text} Se puede publicar hasta <t:{start}:f>", "components": buttons(start, post, again)}, small)["id"], post


def prepared(path: Path, group: str = "") -> str:
    """Un vídeo hecho a mano. Sin «Otro», que no hay dosier del que sacar otra historia. `group`: el mensaje de la versión a la que sustituye."""
    guion = json.loads(path.read_text(encoding="utf-8"))
    start = int(datetime.fromisoformat(guion["start"]).timestamp())
    assert start > time.time(), "ese partido ya ha empezado"
    quote = "\n".join(f"> {line}" for line in guion["tweet"].split("\n"))
    message, post = offer(path, f"🎄 **{guion['title']}** · {guion['about']}\n{guion['caption']}\n\n**En X, con este texto:**\n{quote}\n-# Publícalo el día del partido; si lo haces antes, en X sale el texto de TikTok, porque ese dice «hoy». «Publicar» lo sube a TikTok y a X.", start, again=False)
    save(message, {"guion": {"start": start, "about": guion["about"]}, "post": post, "x": True, "tweet": guion["tweet"], "group": group or message})
    return message


def make(guion: dict, group: str = "", number: int = 1, before: list[str] = ()) -> str:
    """El mensaje de Discord con el vídeo, o "" si con estos datos no hay nada que contar. `before`: lo contado en las otras versiones."""
    assert guion["start"] > time.time(), "este vídeo ya ha caducado"
    if not (ready := guionista.write(guion, before)):
        discord("POST", messages(), {"content": f"💤 Hoy no hago el vídeo de {guion['about']}: {'no le encuentro otra historia' if before else 'no hay una buena historia'}, y para publicar por publicar, mejor nada."})
        return ""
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
    message, post = offer(SLUG, f"🎬 **{ready['title']}** · {guion['about']}{f' · versión {number}' if number > 1 else ''}\n{ready['caption']}\n\n"
                                "-# Míralo con sonido. «Otro» cuenta otra historia con los mismos datos y guarda esta; al publicar una, se borran las demás. «Publicar» lo sube a TikTok y a X.", guion["start"])  # fmt: skip
    save(message, {"guion": guion, "post": post, "group": group or message, "number": number, "x": True, "told": re.sub(r"<[^>]+> ?", "", " / ".join(b["text"] for b in ready["beats"]))})
    return message


def publish(post: str, message: str) -> None:
    assert re.fullmatch(r"[0-9a-f]{24}", post) and message.isdigit(), "botón raro"
    found = cards()  # antes de publicar: si esto falla, aún no ha pasado nada
    done = publicar.publish(post)
    if done["status"] == "sent":
        drop(message, "")  # sin ficha no pueden volver los botones: así no se publica dos veces
        discord("PATCH", f"{messages()}/{message}", {"content": f"✅ **Publicado en TikTok:** {done['externalLink'] or 'lo verás en tu perfil'}", "components": []})
        if found.get(message, {}).get("x"):  # solo los vídeos cuyo mensaje ya decía que también salían en X
            try:
                state = found[message]  # `tweet` dice «hoy»: solo vale el día del partido
                x = publicar.to_x(post, state.get("tweet", "") if time.gmtime(state["guion"]["start"])[:3] == time.gmtime()[:3] else "")
                note = f"✅ **Y en X:** {x['externalLink'] or 'lo verás en tu perfil'}" if x["status"] == "sent" else f"⚠️ En X no consta: {((x.get('error') or {}).get('message') or 'Buffer sigue en ello')[:300]}"
            except (Exception, SystemExit) as e:  # en TikTok ya está: que X no lo estropee
                note = f"⚠️ En X no ha salido: {str(e)[:300]}"
            discord("POST", messages(), {"content": note})
        for other in versions(found, message):  # publicada una, las demás versiones sobran
            if other != message:
                drop(other, found[other]["post"])
                discord("DELETE", f"{messages()}/{other}")
    else:
        why = (done.get("error") or {}).get("message") or "Buffer sigue en ello, mira tu perfil dentro de un rato"
        discord("POST", messages(), {"content": f"⚠️ No consta como publicado: {why[:300]}"})


if __name__ == "__main__":
    Path("out").mkdir(exist_ok=True)
    guionista.check()
    three = {"5": {"group": "5"}, "9": {"group": "5"}, "7": {}, "12": {"group": "5"}}
    assert versions(three, "9") == versions(three, "5") == ["5", "9", "12"] and versions(three, "7") == ["7"]
    assert [len(buttons(1, *a)[0]["components"]) for a in (("p",), ("p", False), ("",))] == [2, 1, 1]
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
        new = make(old["guion"], same[0] if "group" not in old else old["group"], max(found[m].get("number", 1) for m in same) + 1, [found[m]["told"] for m in same if found[m].get("told")])
        if load(message):
            restore(message, old)
        elif new:  # mientras se hacía se ha publicado otra versión: esta ya no pinta nada
            drop(new, load(new)["post"])
            discord("DELETE", f"{messages()}/{new}")
    elif action == "publish":
        publish(os.environ["POST"], message)
    elif action == "ready":
        os.environ.setdefault("GH_REPO", "AdrianTomasDiez/gipsy365-motor")  # la ficha va donde la busca el botón
        print(prepared(Path(sys.argv[2]), *sys.argv[3:]))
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
