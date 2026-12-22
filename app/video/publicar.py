"""Publica en TikTok, con Buffer (plan gratis, BUFFER_API_KEY en app/backend/.env), el vídeo que ha montado tiktok.py.

Uso, desde app/video:
  python publicar.py guiones/<slug>.json   sube out/tiktok-<slug>.mp4 con el texto `caption` del guion y lo deja en BORRADOR
  python publicar.py --ya <id>             publica ese borrador. Solo cuando el dueño ha visto el vídeo y ha dicho que sí
  python publicar.py --hora guiones/<slug>.json   lo deja programado en TikTok y en X a la hora `at` del guion, en X con su texto `tweet`. También solo con su sí
"""
import base64, json, os, re, sys, time, urllib.error, urllib.request
from datetime import UTC, datetime
from pathlib import Path

POST = "... on PostActionSuccess { post { id status } } ... on MutationError { message }"
# TikTok no deja promocionar apuestas: estas palabras no pueden ir en el texto
BANNED = re.compile(r"apuest|apost|cuota|\bpicks?\b|\bvip\b|telegram|t\.me|unidades|bet365|stake", re.I)


def secret(name: str) -> str:
    """La clave: en la nube es una variable de entorno; en el PC está en app/backend/.env."""
    env = Path("../backend/.env")
    found = os.environ.get(name) or (env.exists() and re.search(rf"^{name}=(.+)$", env.read_text(encoding="utf-8"), re.M) or [0, ""])[1]
    return found.strip().strip('"') or sys.exit(f"Falta {name} (en el PC, en app/backend/.env)")


def call(url: str, data: bytes, headers: dict) -> dict:
    req = urllib.request.Request(url, data, {"Authorization": "Bearer " + secret("BUFFER_API_KEY"), "User-Agent": "Mozilla/5.0", **headers})
    try:
        with urllib.request.urlopen(req, timeout=300) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        sys.exit(f"Buffer responde {e.code}: {e.read().decode()[:500]}")


def gql(query: str, **variables) -> dict:
    r = call("https://api.buffer.com", json.dumps({"query": query, "variables": variables}).encode(), {"Content-Type": "application/json"})
    if r.get("errors"):
        sys.exit(f"Buffer no lo acepta: {json.dumps(r['errors'], ensure_ascii=False)[:500]}")
    for v in r["data"].values():
        if isinstance(v, dict) and v.get("message"):
            sys.exit(f"Buffer no lo acepta: {v['message']}")
    return r["data"]


def channel(service: str) -> tuple[str, dict]:
    org = gql("query { account { organizations { id } } }")["account"]["organizations"][0]["id"]
    channels = gql("query($o: OrganizationId!) { channels(input: {organizationId: $o}) { id service name isDisconnected } }", o=org)["channels"]
    return org, next((c for c in channels if c["service"] == service and not c["isDisconnected"]), None) or sys.exit(f"{service} no está conectado en Buffer")


def draft(path: str, **extra) -> str:
    guion = json.loads(Path(path).read_text(encoding="utf-8"))
    caption, video = guion["caption"], Path(f"out/tiktok-{guion['slug']}.mp4")
    if bad := BANNED.search(caption):
        sys.exit(f"El texto lleva «{bad[0]}», que en TikTok no puede ir")
    org, tiktok = channel("tiktok")
    b64 = lambda s: base64.b64encode(s.encode()).decode()
    data = video.read_bytes()  # shortcut: de una vez caben 100 MB; si un vídeo pesa más, subirlo por partes (tus)
    asset = call("https://uploads.buffer.com/uploads", data, {
        "Tus-Resumable": "1.0.0", "Content-Type": "application/offset+octet-stream", "Upload-Length": str(len(data)),
        "Upload-Metadata": f"filename {b64(video.name)},organizationId {b64(org)}"})
    post = gql("mutation($i: CreatePostInput!) { createPost(input: $i) { " + POST + " } }", i={
        "channelId": tiktok["id"], "text": caption, "schedulingType": "automatic", "mode": "addToQueue", "saveToDraft": True,
        "assets": [{"video": {"id": asset["id"]}}],
        "metadata": {"tiktok": {"isAiGenerated": True, "isBrandOrganic": True}}, **extra})["createPost"]["post"]
    print(f"Guardado en @{tiktok['name']}: {post['id']} ({post['status']}) | vídeo {asset.get('video')}")
    return post["id"]


def remove(post_id: str) -> None:
    """Borra un borrador que ya no sirve. Si ya se publicó, no se toca."""
    if gql("query($i: PostInput!) { post(input: $i) { status } }", i={"id": post_id})["post"]["status"] == "draft":
        gql("mutation($i: DeletePostInput!) { deletePost(input: $i) { ... on DeletePostSuccess { id } ... on VoidMutationError { message } } }", i={"id": post_id})


def publish(post_id: str) -> dict:
    gql("mutation($i: EditPostInput!) { editPost(input: $i) { " + POST + " } }", i={"id": post_id, "mode": "shareNow", "saveToDraft": False})
    return wait(post_id)


def to_x(post_id: str, tweet: str = "", **extra) -> str:
    """Publica en X el mismo vídeo que en TikTok, con `tweet` o con su mismo texto y dos hashtags como mucho."""
    post = gql("query($i: PostInput!) { post(input: $i) { text assets { id } } }", i={"id": post_id})["post"]
    tags = re.findall(r"#\w+", post["text"])
    text = " ".join([re.sub(r"\s*#\w+", "", post["text"]).strip(), *tags[:2]])
    made = gql("mutation($i: CreatePostInput!) { createPost(input: $i) { " + POST + " } }", i={
        "channelId": channel("twitter")[1]["id"], "text": tweet or text, "schedulingType": "automatic", "mode": "shareNow",
        "assets": [{"video": {"id": post["assets"][0]["id"]}}], "metadata": {"twitter": {"isAiGenerated": True}}, **extra})  # fmt: skip
    return made["createPost"]["post"]["id"]


def schedule(path: str, **extra) -> list[str]:
    """Programa el vídeo en TikTok y en X. Si luego hay que quitarlo (una baja), se borra desde Buffer."""
    guion = json.loads(Path(path).read_text(encoding="utf-8"))
    due = datetime.fromisoformat(guion["at"]).astimezone(UTC)
    if due < datetime.now(UTC):
        sys.exit(f"Ya han pasado las {guion['at']}")
    when = {"mode": "customScheduled", "dueAt": f"{due:%Y-%m-%dT%H:%M:%S.000Z}", "saveToDraft": False, **extra}
    post = draft(path, **when)
    return [post, to_x(post, guion["tweet"], **when)]


def wait(post_id: str) -> dict:
    """Hasta que la red lo acepta o lo rechaza."""
    for _ in range(20):
        time.sleep(6)
        p = gql("query($i: PostInput!) { post(input: $i) { status externalLink error { message } } }", i={"id": post_id})["post"]
        if p["status"] in ("sent", "error"):
            break
    print(p)
    return p


if __name__ == "__main__":
    assert BANNED.search("Pick gratis") and not BANNED.search("Predicción: ¿pasa de 10 o no? #NBA")
    {"--ya": publish, "--hora": schedule}[sys.argv[1]](sys.argv[2]) if sys.argv[1].startswith("--") else draft(sys.argv[1])
