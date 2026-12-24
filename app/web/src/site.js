// Web de Gipsy365 en la nube (Worker gipsy365-web). Sirve la web (archivos estáticos) y sus datos:
// - cuentas (/api/auth, /api/me, /api/open-picks) → al Worker gipsy365 por un "service binding" (llamada interna, gratis)
// - el resto de GET /api/... → el JSON que el motor exporta en cada pasada (bet321/web_export.py) a public/data
const ACCOUNT = /^\/api\/(auth|me|open-picks|vip-picks)(\/|$)/;

const SECURITY_HEADERS = {
  "X-Content-Type-Options": "nosniff",
  "X-Frame-Options": "DENY",
  "Referrer-Policy": "strict-origin-when-cross-origin",
};

const json = (body, status = 200) =>
  new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json; charset=utf-8", ...SECURITY_HEADERS },
  });

// Mismo nombre que data_name() de web_export.py: SHA-1 de la ruta sin %XX más la query.
export async function dataName(url) {
  const u = new URL(url);
  const text = decodeURIComponent(u.pathname) + u.search;
  const hash = await crypto.subtle.digest("SHA-1", new TextEncoder().encode(text));
  const hex = [...new Uint8Array(hash)].map((b) => b.toString(16).padStart(2, "0")).join("");
  return `${hex.slice(0, 20)}.json`;
}

export const fold = (s) => s.normalize("NFKD").replace(/[̀-ͯ]/g, "").toLowerCase();

// Como GET /api/players?search= del backend, sobre la lista de jugadores con ficha.
export function searchPlayers(players, search, limit) {
  const needle = fold(search);
  return players
    .filter((p) => fold(p.name).includes(needle))
    .sort((a, b) => a.name.localeCompare(b.name))
    .slice(0, Math.min(Math.max(limit || 20, 1), 100));
}

// --- Página para buscadores y lectores sin JavaScript ---------------------------------------------------------
// La web es una SPA: sin esto un bot solo ve <div id="root"></div>. El Worker pone título, descripción y el
// contenido real dentro de #root; React (createRoot en main.tsx) lo sustituye al arrancar.
const SITE_URL = "https://gipsy365.com";
const LEGAL = "Solo mayores de 18 años. Juega con responsabilidad.";

// vista → [título, descripción]; textos sin prometer ganancias (la publicidad del juego está regulada en España)
export const VIEWS = {
  home: ["Picks NBA gratis, en la casa que mejor los paga", "La misma apuesta de NBA paga 2,90 en una casa y 2,10 en otra. Te digo en cuál. Los picks de hoy, gratis y con los fallos a la vista."],
  picks: ["Picks NBA de hoy", "Las apuestas del día que pasan nuestros filtros de racha, cuota y mercado, con la mejor cuota de las casas españolas."],
  insights: ["Rachas e insights", "Rachas y datos de jugadores y equipos para los próximos partidos de la NBA."],
  props: ["Props de jugadores", "Todas las apuestas de jugadores con su cuota y cuántas veces se cumplen."],
  games: ["Partidos y cuotas", "Los partidos de los próximos 3 días y las cuotas de cada casa de apuestas española."],
  live: ["Partidos en directo", "El marcador, el tiempo y cómo van nuestros picks en los partidos que se están jugando."],
  value: ["Cuotas de valor y surebets", "Cuotas que pagan más de lo que deberían y surebets entre casas de apuestas."],
  players: ["Jugadores", "Busca un jugador: sus partidos, sus líneas y cuántas veces las supera."],
  news: ["Noticias y lesionados", "Últimas noticias y lesionados de la NBA."],
  bank: ["Resultados e historial", "Cómo les va a nuestros picks: aciertos, unidades y el historial de cada pick, ganados y perdidos."],
  health: ["Nuestras cuotas frente al cierre", "Si nuestras cuotas baten a las de cierre (CLV), por casa y por mercado."],
  help: ["Ayuda", "Cómo funciona Gipsy365 y cómo leer cada sección."],
  game: ["Partido", "Cuotas, picks y datos del partido."],
  recap: ["Resumen del partido", "El marcador por cuartos, quién mandó y las estadísticas de todos los jugadores."],
};

// Copia corta de MARKETS de app/frontend/src/odds.ts (el Worker no importa TypeScript)
const MARKETS = {
  h2h: "Ganador", spreads: "Hándicap", totals: "Más/menos", player_points: "Puntos", player_rebounds: "Rebotes",
  player_assists: "Asistencias", player_threes: "Triples", player_points_rebounds_assists: "PRA",
  player_points_rebounds: "Puntos+rebotes", player_points_assists: "Puntos+asistencias",
  player_rebounds_assists: "Rebotes+asistencias", player_steals: "Robos", player_blocks: "Tapones",
  player_goals: "Goles", player_shots_on_target: "Tiros a puerta", player_cards: "Tarjetas", corners_totals: "Córners",
};

export const escapeHtml = (s) =>
  String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);

const madrid = new Intl.DateTimeFormat("es-ES", {
  timeZone: "Europe/Madrid", weekday: "short", day: "numeric", month: "short", hour: "2-digit", minute: "2-digit",
});

// La vista pedida (las desconocidas cuentan como la portada) y su URL canónica.
// textos legales: ?legal=<pestaña> abre la ventana legal en esa pestaña (LegalModal.tsx)
export const LEGAL_PAGES = {
  aviso: ["Aviso legal", "Titular, contacto y naturaleza del servicio de Gipsy365."],
  privacidad: ["Política de privacidad", "Qué datos trata Gipsy365, para qué, con quién y cómo ejercer tus derechos."],
  cookies: ["Política de cookies", "Gipsy365 solo usa cookies técnicas y almacenamiento local, y cuenta visitas sin cookies; sin publicidad ni seguimiento."],
  terminos: ["Términos de uso (+18)", "Condiciones de uso de Gipsy365: solo mayores de 18, sin garantía de ganancias."],
  premium: ["Condiciones del Premium", "Qué incluye el VIP de Gipsy365, precio, renovación, baja y desistimiento."],
  juego: ["Juego seguro", "Consejos de juego responsable, señales de alerta y dónde pedir ayuda."],
};

export function pageMeta(url) {
  const asked = url.searchParams.get("view");
  const view = VIEWS[asked] ? asked : "home";
  const digits = (name) => (url.searchParams.get(name) || "").replace(/\D/g, "");
  const [game, event] = [digits("game"), digits("event")];
  const query = view === "game" ? (game ? `?view=game&game=${game}` : "") : view === "recap" ? (event ? `?view=recap&event=${event}` : "") : view === "home" ? "" : `?view=${view}`;
  const legal = LEGAL_PAGES[url.searchParams.get("legal")];
  // el aviso legal lleva los datos del titular: accesible, pero fuera de Google (17/12)
  if (legal) return { view, title: `${legal[0]} | Gipsy365`, description: legal[1], canonical: `${SITE_URL}/?legal=${url.searchParams.get("legal")}`, noindex: url.searchParams.get("legal") === "aviso" };
  const [title, description] = VIEWS[view];
  return { view, title: `${title} | Gipsy365`, description, canonical: `${SITE_URL}/${query}` };
}

// Datos de cada vista para los buscadores (los mismos JSON que usa la web); la portada, los picks públicos.
export const SEO_DATA = {
  home: ["/api/picks"],
  picks: ["/api/picks"],
  props: ["/api/props?sport=nba", "/api/props?sport=football"],
  insights: ["/api/insights?sport=nba", "/api/insights?sport=football"],
  games: ["/api/games?sport=nba&days=3", "/api/games?sport=football&days=3"],
};
const SEO_MAX = 40; // filas por página: bastan para que Google vea de qué va sin mandar páginas enormes

const when = (g) => (g?.start_time ? ` · <time datetime="${escapeHtml(g.start_time)}">${escapeHtml(madrid.format(new Date(g.start_time)))}</time>` : "");
const match = (g) => `${escapeHtml(g?.away?.name)} @ ${escapeHtml(g?.home?.name)}`;
const price = (p) => (typeof p.price === "number" ? `<p>Cuota ${p.price.toFixed(2)} en ${escapeHtml(p.bookmaker)}</p>` : "");
const ROW = {
  picks: (p) => `<h2>${escapeHtml(p.player?.name || p.title)}: ${escapeHtml(p.label)}</h2><p>${escapeHtml(MARKETS[p.market] || p.market)} · ${match(p.game)}${when(p.game)}</p>${price(p)}${p.withdrawn ? "<p>Ya no está a esta cuota</p>" : ""}`,
  props: (p) => `<h2>${escapeHtml(p.player?.name)}: ${escapeHtml(p.label)} ${escapeHtml(MARKETS[p.market] || p.market)}</h2><p>${match(p.game)}${when(p.game)}</p>${price(p)}`,
  insights: (i) => `<h2>${escapeHtml(i.player?.name || match(i.game))}</h2><p>${escapeHtml(i.text)}</p><p>${escapeHtml(i.label)} ${escapeHtml(MARKETS[i.market] || i.market)}${when(i.game)}</p>`,
  games: (g) => `<h2><a href="/?view=game&amp;game=${Number(g.id)}">${match(g)}</a></h2><p>${g.sport === "nba" ? "NBA" : "Fútbol"}${when(g)}</p>`,
};
const EMPTY = { picks: "Ahora mismo no hay picks publicados.", props: "Ahora mismo no hay props.", insights: "Ahora mismo no hay rachas.", games: "No hay partidos en los próximos días." };

ROW.home = ROW.picks;
EMPTY.home = EMPTY.picks;

// Contenido de #root: título, frase y, en las vistas con datos, la lista (sin picks VIP).
export function rootHtml(view, rows, text = VIEWS[view]) {
  const [title, description] = text;
  const head = `<main><h1>${escapeHtml(title)}</h1><p>${escapeHtml(description)}</p>`;
  if (!ROW[view]) return `${head}<p>${LEGAL}</p></main>`;
  const items = (Array.isArray(rows) ? rows : []).filter((r) => r && !r.vip).slice(0, SEO_MAX).map((r) => `<li><article>${ROW[view](r)}</article></li>`);
  const list = items.length ? `<ul>${items.join("")}</ul>` : `<p>${EMPTY[view]}</p>`;
  return `${head}${list}<p>${LEGAL}</p></main>`;
}

export function headHtml(meta) {
  const e = escapeHtml;
  const ld = JSON.stringify({ "@context": "https://schema.org", "@type": "WebSite", name: "Gipsy365", url: `${SITE_URL}/`, inLanguage: "es-ES" });
  return [
    meta.noindex ? `<meta name="robots" content="noindex">` : "",
    `<link rel="canonical" href="${e(meta.canonical)}">`,
    `<meta property="og:title" content="${e(meta.title)}">`,
    `<meta property="og:description" content="${e(meta.description)}">`,
    `<meta property="og:type" content="website">`,
    `<meta property="og:url" content="${e(meta.canonical)}">`,
    `<meta property="og:image" content="${SITE_URL}/og.png">`,
    `<meta property="og:image:width" content="1200">`,
    `<meta property="og:image:height" content="630">`,
    `<meta property="og:image:alt" content="Gipsy365: picks de NBA en la casa que mejor los paga">`,
    `<meta property="og:locale" content="es_ES">`,
    `<meta property="og:site_name" content="Gipsy365">`,
    `<meta name="twitter:card" content="summary_large_image">`, // 17/12: imagen grande al compartir en X
    `<meta name="twitter:title" content="${e(meta.title)}">`,
    `<meta name="twitter:description" content="${e(meta.description)}">`,
    `<meta name="twitter:image" content="${SITE_URL}/og.png">`,
    `<script type="application/ld+json">${ld.replace(/</g, "\\u003c")}</script>`,
  ].join("");
}

// Página de un partido: título y descripción con los equipos, para que cada una sea distinta en Google (17/12).
export function gameText(g) {
  const sport = g.sport === "nba" ? "NBA" : "fútbol";
  const day = g.start_time ? ` del ${madrid.format(new Date(g.start_time))}` : "";
  return [`${g.home.name} - ${g.away.name}: cuotas, picks y rachas`,
    `${g.home.name} contra ${g.away.name} (${sport}${day}): cuotas de las casas españolas, picks y rachas de los dos equipos.`];
}

// index.html con título, metas y contenido; si algo falla, el index tal cual (nunca un error).
export async function page(url, env) {
  const index = await env.ASSETS.fetch(new URL("/", url));
  try {
    const meta = pageMeta(url);
    const rows = [];
    for (const path of SEO_DATA[meta.view] || []) {
      const res = await env.ASSETS.fetch(new URL(`/data/${await dataName(new URL(path, url))}`, url));
      if (res.ok && (res.headers.get("Content-Type") || "").includes("json")) {
        const data = await res.json();
        if (Array.isArray(data)) rows.push(...data);
      }
    }
    let text = VIEWS[meta.view];
    const id = (url.searchParams.get("game") || "").replace(/\D/g, "");
    if (meta.view === "game" && id) {
      const res = await env.ASSETS.fetch(new URL(`/data/${await dataName(new URL(`/api/games/${id}/odds`, url))}`, url));
      const g = res.ok && (res.headers.get("Content-Type") || "").includes("json") ? (await res.json()).game : null;
      if (g?.home?.name && g?.away?.name) {
        text = gameText(g);
        meta.title = `${text[0]} | Gipsy365`;
        meta.description = text[1];
      }
    }
    const root = rootHtml(meta.view, rows, text);
    const head = headHtml(meta);
    const headers = new Headers(index.headers);
    headers.delete("ETag"); // el HTML ya no es el del archivo
    return new HTMLRewriter()
      .on("title", { element: (el) => el.setInnerContent(meta.title) })
      .on('meta[name="description"]', { element: (el) => el.setAttribute("content", meta.description) })
      .on("head", { element: (el) => el.append(head, { html: true }) })
      .on("#root", { element: (el) => el.setInnerContent(root, { html: true }) })
      .transform(new Response(index.body, { status: index.status, headers }));
  } catch {
    return index;
  }
}

// sitemap.xml fijo (secciones y textos legales) más la página de cada partido de los próximos 3 días (17/12)
export async function sitemap(url, env) {
  const base = await env.ASSETS.fetch(new URL("/sitemap.xml", url));
  const xml = await base.text();
  const urls = [];
  for (const path of SEO_DATA.games) {
    const res = await env.ASSETS.fetch(new URL(`/data/${await dataName(new URL(path, url))}`, url));
    if (res.ok && (res.headers.get("Content-Type") || "").includes("json")) {
      for (const g of await res.json()) {
        if (Number(g.id)) urls.push(`  <url><loc>${SITE_URL}/?view=game&amp;game=${Number(g.id)}</loc></url>\n`);
      }
    }
  }
  return new Response(xml.replace("</urlset>", `${urls.join("")}</urlset>`), {
    headers: { "Content-Type": "application/xml; charset=utf-8", "Cache-Control": "public, max-age=3600" },
  });
}

export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    if (ACCOUNT.test(url.pathname)) return env.API.fetch(request);
    // quien llega por las direcciones viejas (workers.dev, pages.dev) pasa a gipsy365.com. Lo que viene de Amazon no se
    // redirige (Amazon pide justo a workers.dev y sería un bucle): trae la clave secreta y siempre X-Amz-Cf-Id, por si un
    // día la clave faltara. Fingir X-Amz-Cf-Id solo evita la redirección. Sin secreto no se redirige nada
    const viaAmazon = request.headers.get("X-Front-Key") === env.FRONT_KEY || request.headers.has("X-Amz-Cf-Id");
    if (env.FRONT_KEY && !viaAmazon && ["GET", "HEAD"].includes(request.method) && !url.pathname.startsWith("/api/")) {
      return Response.redirect(SITE_URL + url.pathname + url.search, 301);
    }
    if (url.pathname === "/sitemap.xml") {
      try {
        return await sitemap(url, env);
      } catch {
        return env.ASSETS.fetch(request); // si falla, el fijo
      }
    }
    // navegación a la página (no /api ni archivos con extensión)
    if (["GET", "HEAD"].includes(request.method) && !url.pathname.startsWith("/api/") && !/\.[a-z0-9]+$/i.test(url.pathname)) {
      const res = await page(url, env);
      // una dirección que no existe enseña la portada, pero con 404: Google no la guarda como una página más
      return url.pathname === "/" ? res : new Response(res.body, { status: 404, headers: res.headers });
    }
    if (request.method !== "GET") return json({ detail: "No se puede hacer en la web" }, 405);
    // solo vale si es JSON
    const asset = async (name) => {
      const res = await env.ASSETS.fetch(new URL(`/data/${name}`, url));
      return res.ok && (res.headers.get("Content-Type") || "").includes("json") ? res : null;
    };
    if (url.pathname === "/api/players") {
      const res = await asset("players.json");
      const players = res ? await res.json() : [];
      return json(searchPlayers(players, url.searchParams.get("search") || "", Number(url.searchParams.get("limit"))));
    }
    const res = await asset(await dataName(url));
    if (!res) return json({ detail: "No hay datos" }, 404);
    // los datos cambian en cada pasada del motor: el navegador puede guardarlos solo 1 minuto
    return new Response(res.body, {
      headers: { "Content-Type": "application/json; charset=utf-8", "Cache-Control": "public, max-age=60", ...SECURITY_HEADERS },
    });
  },
};
