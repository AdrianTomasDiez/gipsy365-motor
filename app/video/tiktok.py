"""Vídeo diario de la predicción NBA: Gemini pone la voz y Remotion pinta y monta.

Uso, desde app/video:  python tiktok.py guiones/<slug>.json [--voz]   →  out/tiktok-<slug>.mp4
1. Gemini (plan gratis, GEMINI_API_KEY en app/backend/.env) lee el guion entero en UNA sola toma → out/voz-<slug>.wav.
   El plan gratis da 3 audios por minuto y 10 al día por modelo; si uno se acaba, se prueba con el otro.
   Si ya existe no se repite; para otra toma, bórrala. Con --voz se queda aquí, para escucharla antes de montar.
2. Whisper, en el PC, dice cuándo suena cada palabra; con eso se colocan escenas y subtítulos (src/tiktok/actual.json).
3. Remotion pinta el vídeo con la voz, la música y los efectos (src/tiktok/Sonido.tsx), y se deja al volumen de TikTok.
En el guion, `band` es el estilo de la música (carpeta de public/music, hecha con musica.py), `music` la que suena desde esa escena y `sfx`, efectos
sueltos (public/sfx, hechos con sfx.py). `style` es el tono desde esa escena: en español, corto y con pocos cambios, que si no suena forzado. Dentro de
`text` valen etiquetas de voz como <scream> o <exhales>, que no salen escritas. `say`: los nombres que la voz lee mal.
"""
import array, base64, difflib, json, math, os, re, subprocess, sys, unicodedata, urllib.error, urllib.request, wave
from pathlib import Path

from publicar import secret

VOICE, MODELS, FPS = "es-es-training-9", ("gemini-3.8-flash-tts", "gemini-3.8-flash-lite-tts"), 30  # el primero actúa; el lite lee más plano
ON_PC = os.name == "nt"
WHISPER = "C:/MoneyPrinterTurbo/.venv/Scripts/python.exe" if ON_PC else sys.executable  # ese programa ya trae faster-whisper
LISTEN = """import json, sys
from faster_whisper import WhisperModel
m = WhisperModel("Systran/faster-whisper-small", device="cpu", compute_type="int8")
print(json.dumps([[w.word, w.start, w.end] for s in m.transcribe(sys.argv[1], language="es", word_timestamps=True)[0] for w in s.words]))"""


def record(guion: dict, out: Path) -> None:
    turns: list[list[str]] = []  # [tono, texto]: un turno por cada cambio de tono, todos en la misma petición
    for b in guion["beats"]:
        text = b["text"]
        for name, sound in guion.get("say", {}).items():
            text = text.replace(name, sound)
        if b.get("style") or not turns:
            turns.append([b.get("style", ""), text])
        else:
            turns[-1][1] += " " + text
    body = {"response_format": {"type": "audio"}, "generation_config": {"speech_config": [{"voice": VOICE}]},
            "input": [{"type": "user_input", "content": [
                {"type": "text", "text": t, "annotations": [{"type": "speech_metadata", "style": s}]} for s, t in turns]}]}
    for model in MODELS:  # cada uno tiene su tope gratis de audios al día
        req = urllib.request.Request("https://generativelanguage.googleapis.com/v1beta/interactions", json.dumps({"model": model} | body).encode(),
                                     {"x-goog-api-key": secret("GEMINI_API_KEY"), "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=180) as r:
                steps = json.load(r)["steps"]
            break
        except OSError as e:  # sin cupo, saturado o sin contestar a tiempo
            print(f"{model}: {e} {e.read().decode()[:200] if isinstance(e, urllib.error.HTTPError) else ''}")
            if model == MODELS[-1]:
                raise
    audio = [c["data"] for s in steps if s["type"] == "model_output" for c in s["content"] if c["type"] == "audio"]
    assert len(audio) == 1, "la voz no ha venido en una sola toma"
    out.write_bytes(base64.b64decode(audio[0]))


def polish(pcm: array.array, rate: int) -> array.array:
    """Acorta las pausas largas y deja la toma a un volumen normal. Sube los susurros, que en un móvil no se oyen, y casi no toca los gritos: esa distancia es la emoción."""
    n = rate // 50
    level = [math.sqrt(sum(v * v for v in pcm[i:i + n]) / n) for i in range(0, len(pcm) - n, n)]
    keep, i = [], 0
    while i < len(level):
        j = i
        while j < len(level) and level[j] < 350:
            j += 1
        keep += range(i, j) if j - i <= 24 else [*range(i, i + 12), *range(j - 12, j)]  # pausas de 0,48 s como mucho
        keep += [j] if j < len(level) else []
        i = j + 1
    spoken = [v for v in level if v >= 350] or [4000]
    mean, out, gain = sum(spoken) / len(spoken), array.array("h"), 1.0
    for k in keep:
        near = [level[x] for x in range(max(0, k - 50), min(len(level), k + 51)) if level[x] >= 350] or [mean]
        low = mean * len(near) / sum(near)  # más de 1: por debajo de lo normal
        peak = max(1, *map(abs, pcm[k * n:(k + 2) * n]))
        goal = min(3.0, 4000 / mean * low ** (0.45 if low > 1 else 0.1), 32000 / peak)
        out.extend(max(-32000, min(32000, round(v * (gain + (goal - gain) * x / n)))) for x, v in enumerate(pcm[k * n:(k + 1) * n]))
        gain = goal
    return out


SMALL = ("cero uno dos tres cuatro cinco seis siete ocho nueve diez once doce trece catorce quince dieciseis diecisiete dieciocho diecinueve "
         "veinte veintiuno veintidos veintitres veinticuatro veinticinco veintiseis veintisiete veintiocho veintinueve").split()
TENS = "treinta cuarenta cincuenta sesenta setenta ochenta noventa".split()
HUNDREDS = "ciento doscientos trescientos cuatrocientos quinientos seiscientos setecientos ochocientos novecientos".split()


def spell(n: int) -> str:
    """El número en letra y sin espacios, hasta 999.999: Whisper escribe «42» aunque el guion diga «cuarenta y dos»."""
    if n < 30:
        return SMALL[n]
    if n < 100:
        return TENS[n // 10 - 3] + ("y" + SMALL[n % 10] if n % 10 else "")
    if n < 1000:
        return "cien" if n == 100 else HUNDREDS[n // 100 - 1] + (spell(n % 100) if n % 100 else "")
    return (spell(n // 1000) if n >= 2000 else "") + "mil" + (spell(n % 1000) if n % 1000 else "")


def norm(s: str) -> str:
    plain = re.sub(r"[^a-z0-9]", "", unicodedata.normalize("NFD", s.lower()))
    return re.sub(r"\d{1,6}", lambda m: spell(int(m[0])), plain)


def align(words: list[str], heard: list[tuple[str, float, float]]) -> list[float]:
    """Segundo en que empieza cada palabra del guion, emparejando letra a letra con lo que se oye."""
    script = "".join(map(norm, words))
    at = [(c, a + (b - a) * i / len(norm(w))) for w, a, b in heard for i, c in enumerate(norm(w))]
    blocks = difflib.SequenceMatcher(None, "".join(c for c, _ in at), script, autojunk=False).get_matching_blocks()
    known = [(m.b + i, at[m.a + i][1]) for m in blocks for i in range(m.size)]
    assert len(known) > 0.85 * len(script), f"la voz no dice el guion: solo cuadra el {len(known) / len(script):.0%}"
    out, pos = [], 0
    for w in words:
        before = max((k for k in known if k[0] <= pos), default=known[0])
        after = min((k for k in known if k[0] >= pos), default=known[-1])
        gap = after[0] - before[0]
        out.append(before[1] + (after[1] - before[1]) * (pos - before[0]) / gap if gap else before[1])
        pos += len(norm(w))
    return out


def breathe(pcm: array.array, rate: int, at: list[float], holds: list[tuple[int, float]]) -> tuple[array.array, list[float]]:
    """Mete silencio delante de algunas palabras: [(cuál, segundos)]. Corta por lo más callado de justo antes, para no partir una sílaba."""
    n = rate // 50
    for k, seconds in sorted(holds, reverse=True):  # de atrás adelante: lo que falta por mirar no se mueve
        cut = min(range(max(0, int((at[k] - 0.3) * rate)), int(at[k] * rate) + 1, n), key=lambda i: sum(v * v for v in pcm[i:i + n]))
        pcm = pcm[:cut] + array.array("h", bytes(2 * round(seconds * rate))) + pcm[cut:]
        at = at[:k] + [s + seconds for s in at[k:]]
    return pcm, at


def write_wav(pcm: array.array, rate: int) -> None:
    with wave.open("public/voz.wav", "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(pcm.tobytes())


def main(path: str, only_voice: bool = False) -> None:
    guion = json.loads(Path(path).read_text(encoding="utf-8"))
    sounds = {f"music/{guion.get('band', 'cine')}/{b['music']}.mp3" for b in guion["beats"] if b.get("music", "nada") != "nada"} | {f"sfx/{s}.wav" for b in guion["beats"] for s in b.get("sfx", [])}
    if lost := [s for s in sounds if not Path("public", s).exists()]:  # antes de gastar una toma de voz
        sys.exit(f"faltan sonidos: {', '.join(lost)}")
    take = Path(f"out/voz-{guion['slug']}.wav")
    take.parent.mkdir(exist_ok=True)
    if not take.exists():
        record(guion, take)
    if only_voice:
        return print(take)
    with wave.open(str(take)) as w:
        assert w.getnchannels() == 1 and w.getsampwidth() == 2
        rate, pcm = w.getframerate(), array.array("h", w.readframes(w.getnframes()))
    pcm = polish(pcm, rate)
    write_wav(pcm, rate)
    r = subprocess.run([WHISPER, "-c", LISTEN, "public/voz.wav"], capture_output=True, text=True, env={**os.environ} | ({"HF_HUB_OFFLINE": "1"} if ON_PC else {}))
    if r.returncode:
        sys.exit(r.stderr[-2000:])
    words = [(w, i) for i, b in enumerate(guion["beats"]) for w in re.sub(r"<[^>]+>", "", b["text"]).split()]
    at = align([w for w, _ in words], json.loads(r.stdout))
    pcm, at = breathe(pcm, rate, at, [(next(k for k, (_, j) in enumerate(words) if j == i + 1), b["hold"]) for i, b in enumerate(guion["beats"][:-1]) if b.get("hold")])
    pcm += array.array("h", bytes(2 * round(guion["beats"][-1].get("hold", 0) * rate)))  # el de la última escena: que dé tiempo a leer el remate
    write_wav(pcm, rate)
    frame = [max(0, round(s * FPS) - 1) for s in at]

    step = rate // FPS
    loud = [math.sqrt(sum(v * v for v in pcm[i:i + step:4]) / (step / 4)) for i in range(0, len(pcm), step)]
    top = sorted(loud)[int(len(loud) * 0.95)] + 1
    amp = "".join(str(min(9, int(10 * v / top))) for v in loud)
    for i, (_, j) in enumerate(words):  # detrás de un silencio, el plano cambia justo cuando vuelve la voz: el balón entra con el grito
        if i and words[i - 1][1] != j and guion["beats"][j - 1].get("hold"):
            frame[i] = next((f for f in range(frame[i], min(frame[i] + 15, len(loud))) if loud[f] > 350), frame[i])

    cues: list[dict] = []
    for i, (w, beat) in enumerate(words):
        shown = w.rstrip(".,:")
        last = cues[-1]["words"] if cues else []
        if not last or words[i - 1][1] != beat or words[i - 1][0][-1] in ".,:?!" or len(last) == 3 or len(" ".join(x["text"] for x in last) + shown) > 17:
            last = []
            cues.append({"from": frame[i], "to": 0, "words": last})
        last.append({"from": frame[i], "text": shown})
    for c, n in zip(cues, [*cues[1:], {"from": len(loud)}]):
        c["to"] = min(n["from"], c["words"][-1]["from"] + 30)
    beats = [{**b, "from": next(f for f, (_, j) in zip(frame, words) if j == i) if i else 0} for i, b in enumerate(guion["beats"])]
    assert all(a["from"] < b["from"] for a, b in zip(beats, beats[1:])), "dos escenas caen en el mismo instante"
    partido = {**guion, "total": len(loud), "amp": amp, "beats": beats, "cues": cues}
    Path("src/tiktok/actual.json").write_text(json.dumps(partido, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")

    raw, out = f"out/bruto-{guion['slug']}.mp4", f"out/tiktok-{guion['slug']}.mp4"
    subprocess.run(["npx", "remotion", "render", "src/index.ts", "Partido", raw, "--crf=18", "--color-space=bt709", "--log=error"], check=True, shell=ON_PC)
    # -14 LUFS, como lo demás de TikTok. Con LRA alto solo sube y sujeta los picos: con uno normal igualaría susurros y gritos
    louder = subprocess.run(["npx", "remotion", "ffmpeg", "-y", "-loglevel", "error", "-i", raw, "-c:v", "copy", "-af", "loudnorm=I=-14:TP=-1.5:LRA=20", "-ar", "48000", "-c:a", "aac", "-b:a", "192k", out], shell=ON_PC)
    if louder.returncode:  # más vale un vídeo algo bajito que ninguno
        print("AVISO: el volumen se queda sin igualar")
        Path(raw).replace(out)
    Path(raw).unlink(missing_ok=True)
    print(f"{out}: {len(loud) / FPS:.1f} s")


if __name__ == "__main__":
    # comprobación rápida del reparto de tiempos, con un nombre mal oído
    heard = [("Hoy", 0, 0.3), ("seguro", 0.3, 0.5), ("Vitatse", 0.5, 1.2), ("no", 2, 2.2), ("pasa", 2.5, 3), ("de", 3, 3.1), ("10", 3.2, 3.5)]
    assert align("Hoy seguro Bitadze, no pasa de 10.".split(), heard)[3:] == [2, 2.5, 3, 3.2]
    assert [norm(x) for x in ("42", "26.959", "100", "Giddey,")] == ["cuarentaydos", "veintiseismilnovecientoscincuentaynueve", "cien", "giddey"]
    assert breathe(array.array("h", [9, 9, 0, 9]), 50, [0.0, 0.05], [(1, 0.04)]) == (array.array("h", [9, 9, 0, 0, 0, 9]), [0.0, 0.09])
    said = polish(array.array("h", [1000, -1000] * 1000 + [8000, -8000] * 1000), 1000)  # tras el pulido, el grito sigue muy por encima del susurro
    assert max(said[3000:]) > 3 * max(said[:1000])
    main(sys.argv[1], "--voz" in sys.argv)
