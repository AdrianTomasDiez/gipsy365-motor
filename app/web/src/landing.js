// Páginas con dirección propia para Google (27/12): una por cada cosa que busca la gente (picks NBA hoy, props, cuotas, bajas), una por
// partido y una por jugador, con datos nuestros y no solo el título. La web es la misma: React arranca encima en la vista de `query` y
// deja a la vista, sobre el pie, el bloque #seo (app/frontend/src/landing.ts).
const SITE_URL = "https://gipsy365.com";
// <main> lo sustituye la web al arrancar (enseña lo mismo a su manera); lo que solo está aquí va en #seo, para que lo vean todos.
const PAGES = { "/picks-nba-hoy": "picks", "/props-nba": "props", "/cuotas-nba": "games", "/bajas-nba-hoy": "news" };
const LINKS = [["/picks-nba-hoy", "Picks NBA hoy"], ["/props-nba", "Props NBA"], ["/cuotas-nba", "Mejores cuotas NBA"], ["/bajas-nba-hoy", "Bajas NBA hoy"]];
const STATS = { player_points: "puntos", player_rebounds: "rebotes", player_assists: "asistencias", player_threes: "triples", player_steals: "robos",
  player_blocks: "tapones", player_points_rebounds_assists: "puntos, rebotes y asistencias", player_points_rebounds: "puntos y rebotes",
  player_points_assists: "puntos y asistencias", player_rebounds_assists: "rebotes y asistencias" };
const SUMS = { pra: ["pts", "reb", "ast"], pr: ["pts", "reb"], pa: ["pts", "ast"], ra: ["reb", "ast"] };

export const escapeHtml = (s) =>
  String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
const e = escapeHtml;
export const slug = (s) => String(s).normalize("NFKD").replace(/[̀-ͯ]/g, "").toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "");
export const gamePath = (g) => `/partido/${slug(g.home.name)}-${slug(g.away.name)}-${Number(g.id)}`;
export const playerPath = (p) => `/jugador/${slug(p.name)}-${Number(p.id)}`;

const fmt = (options) => new Intl.DateTimeFormat("es-ES", { timeZone: "Europe/Madrid", ...options });
const DAY = fmt({ day: "numeric", month: "long" });
const WHEN = fmt({ weekday: "long", day: "numeric", month: "long", hour: "2-digit", minute: "2-digit" });
const SHORT = fmt({ day: "numeric", month: "short" });
const num = (x) => String(x).replace(".", ",");
const odd = (x) => Number(x).toFixed(2).replace(".", ",");
const bet = (label, market) => `${num(label).toLowerCase()} ${STATS[market] || ""}`.trim(); // «Más de 2.5» → «más de 2,5 asistencias»
const link = (path, text) => `<a href="${e(path)}">${e(text)}</a>`;
const list = (items, empty) => (items.length ? `<ul>${items.map((i) => `<li>${i}</li>`).join("")}</ul>` : `<p>${empty}</p>`);
const section = (title, body) => `<h2>${e(title)}</h2>${body}`;
const faq = (rows) => rows.map(([q, a]) => `<h3>${e(q)}</h3><p>${a}</p>`).join("");

// La página que pide la dirección: {view, id} o null
export function route(pathname) {
  if (PAGES[pathname]) return { view: PAGES[pathname] };
  const [, kind, id] = pathname.match(/^\/(partido|jugador)\/(?:[a-z0-9-]*-)?(\d{1,9})$/) || [];
  return kind ? { view: kind === "partido" ? "game" : "players", id: Number(id) } : null;
}
// Las vistas de antes (?view=picks, ?view=game&game=1692) enseñan lo mismo, con la dirección buena como canónica
export function oldRoute(params) {
  const view = params.get("view");
  const id = Number(view === "game" ? params.get("game") : params.get("player"));
  return pathOf(view) ? { view } : (view === "game" || view === "players") && Number.isInteger(id) && id > 0 ? { view, id } : null;
}
// La dirección buena de una vista antigua (?view=picks → /picks-nba-hoy), para no tener la misma página dos veces en Google
const pathOf = (view) => Object.keys(PAGES).find((p) => PAGES[p] === view);

const propRow = (r) =>
  `<strong>${link(playerPath(r.player), r.player.name)}, ${e(bet(r.label, r.market))}</strong>: ${odd(r.price)} en ${e(r.bookmaker)}${r.low ? ` y ${odd(r.low.price)} en ${e(r.low.bookmaker)}` : ""}${r.hits ? `. Lo ha cumplido en ${r.hits[0]} de sus últimos ${r.hits[1]} partidos` : ""}`;
const pickRow = (p) =>
  `<strong>${p.player ? link(playerPath(p.player), p.player.name) + ", " + e(bet(p.label, p.market)) : e(p.title)}</strong>: cuota ${odd(p.price)} en ${e(p.bookmaker)}. ${link(gamePath(p.game), `${p.game.home.name} - ${p.game.away.name}`)}${p.withdrawn ? " (ya no está a esta cuota)" : ""}`;
const when = (g) => WHEN.format(new Date(g.start_time));
const bestOdds = (g) => {
  const { home, away } = g.best_h2h || {};
  return home && away ? `. Mejor cuota: ${e(g.home.name)} ${odd(home.price)} en ${e(home.bookmaker)}; ${e(g.away.name)} ${odd(away.price)} en ${e(away.bookmaker)}` : "";
};
const gameRow = (g) => `<strong>${link(gamePath(g), `${g.home.name} - ${g.away.name}`)}</strong>, ${e(when(g))}${bestOdds(g)}`;
const plural = (n, one) => `${n} ${one}${n === 1 ? "" : "s"}`;
// los que ya no están a su cuota, al final
const openFirst = (rows) => nba(rows).sort((a, b) => !!a.withdrawn - !!b.withdrawn).map(pickRow);
const outRow = (i) => `<strong>${link(playerPath(i.player), i.player.name)}</strong>: ${e(i.status_es || i.status)}${i.comment ? `. ${e(i.comment)}` : ""}${i.points ? `. ${num(i.points)} puntos por partido` : ""}`;
const nba = (rows) => (Array.isArray(rows) ? rows : []).filter((r) => r && !r.vip && (r.game?.sport ?? r.sport ?? "nba") === "nba");

function picks(d, day) {
  return {
    title: `Picks NBA hoy, ${day}: pronósticos gratis`,
    description: `Los picks de NBA de hoy, ${day}, gratis: jugador, línea, cuota y la casa española que mejor la paga. Con todos los resultados a la vista.`,
    h1: `Picks NBA de hoy, ${day}`,
    main: list(openFirst(d.picks), "Ahora mismo no hay picks publicados: van saliendo durante la tarde y la noche."),
    more: section("Cómo salen los picks de NBA", faq([
      ["¿De dónde sale cada pick?", "De los partidos reales del jugador: cuántas veces ha cumplido esa línea en sus últimos 5, 10 y 20 partidos, los minutos que está jugando y quién falta en su equipo. Después se compara con lo que paga cada casa."],
      ["¿A qué hora se publican?", "Según las casas van abriendo las líneas, casi siempre por la tarde y por la noche, hora española. Esta página se renueva cada 15 minutos."],
      ["¿Son gratis?", `Sí, todos los de esta lista. Cómo ha acabado cada uno, los acertados y los fallados, está en ${link("/?view=bank", "Resultados")}.`],
    ])),
  };
}

function props(d, day) {
  return {
    title: "Props NBA hoy: qué casa paga más cada apuesta",
    description: `Props de jugadores NBA de hoy, ${day}: puntos, rebotes, asistencias y triples, con lo que paga cada casa española y cuántas veces lo ha cumplido el jugador.`,
    h1: `Props NBA de hoy, ${day}`,
    main: "<p>La misma apuesta de jugador no paga igual en todas partes.</p>",
    more: section("Donde más cambia la misma apuesta", list((d.seo?.props || []).slice(0, 25).map(propRow), "Ahora mismo no hay props abiertos.")) + section("Preguntas sobre los props de la NBA", faq([
      ["¿Qué es un prop de la NBA?", "Una apuesta sobre lo que hace un jugador y no sobre quién gana: si meterá más o menos de 22,5 puntos, por ejemplo. También los hay de rebotes, asistencias, triples, robos y tapones."],
      ["¿Qué es PRA?", "La suma de puntos, rebotes y asistencias del jugador en el partido. Con 20 puntos, 6 rebotes y 5 asistencias, el PRA es 31."],
      ["¿Por qué la misma apuesta paga distinto en cada casa?", "Cada casa pone su precio y lo mueve a su ritmo. A la larga, apostar siempre donde más paga es la diferencia más fácil de conseguir."],
      ["¿Qué pasa si el jugador no juega?", `Lo normal es que la casa devuelva el dinero, pero mira sus reglas. Antes de apostar, mira las ${link("/bajas-nba-hoy", "bajas de hoy")}.`],
    ])),
  };
}

function games(d) {
  return {
    title: "Mejores cuotas NBA hoy: qué casa paga más",
    description: "Las cuotas de los próximos partidos de la NBA en las casas de apuestas españolas: quién paga más por cada equipo y dónde cambia más la misma apuesta.",
    h1: "Mejores cuotas NBA de hoy",
    main: list(nba(d.games).map(gameRow), "No hay partidos en los próximos días."),
    more: section("Donde más cambia la misma apuesta", list((d.seo?.props || []).slice(0, 10).map(propRow), "Ahora mismo no hay props abiertos.")) + section("Cómo comparar cuotas de la NBA", faq([
      ["¿Qué quiere decir una cuota de 2,00?", "Que si aciertas recibes 2 € por cada euro apostado, contando el tuyo. También es una probabilidad: 1 dividido entre la cuota, o sea, un 50 %."],
      ["¿Tanto importa la casa?", "Sí. Quien apuesta a 1,90 lo que otra casa paga a 2,00 tiene que acertar un 52,6 % de las veces para no perder, en vez de un 50 %."],
      ["¿Cada cuánto se actualizan?", "La página se renueva cada 15 minutos. Antes de apostar comprueba la cuota en la casa: cambian en cualquier momento."],
    ])),
  };
}

const byTeam = (rows) => Object.entries(Object.groupBy(rows, (i) => i.team.name)).sort(([a], [b]) => a.localeCompare(b));
function news(d, day) {
  const teams = byTeam(d.injuries || []);
  return {
    title: `Bajas NBA hoy, ${day}: lesionados y dudas`,
    description: `Quién no juega hoy en la NBA (${day}): bajas y dudas de cada equipo, qué tienen y cuándo se espera que vuelvan.`,
    h1: `Bajas NBA de hoy, ${day}`,
    main: teams.length ? teams.map(([team, rows]) => section(team, list(rows.map(outRow)))).join("") : "<p>Ahora mismo no hay bajas en el parte.</p>",
    more: section("Cómo leer las bajas de la NBA", faq([
      ["¿Qué diferencia hay entre baja y duda?", "Una baja no juega. Una duda se decide el mismo día, a veces media hora antes del partido."],
      ["¿Por qué importan para apostar?", `Cuando falta un titular, sus tiros y sus minutos se reparten entre los demás, y las casas mueven las líneas de todos. Lo que paga cada una está en ${link("/props-nba", "props NBA")}.`],
      ["¿Cada cuánto se actualiza?", "Cada 15 minutos, con el último parte publicado."],
    ])),
  };
}

function game(d, day, id) {
  const g = (d.games || []).find((x) => x.id === id);
  if (!g) return null;
  const name = `${g.home.name} - ${g.away.name}`;
  const out = byTeam((d.injuries || []).filter((i) => [g.home.name, g.away.name].includes(i.team.name)));
  return {
    path: gamePath(g),
    title: `${name}: pronóstico, cuotas y bajas`,
    description: `${name}, ${when(g)} (hora española): qué casa paga más, picks gratis, bajas y las apuestas de jugadores que más cambian de una casa a otra.`,
    h1: `${name}: pronóstico, cuotas y bajas`,
    main: `<p>${e(when(g))} (hora española)${bestOdds(g)}.</p>`,
    more: section("Nuestros picks de este partido", list(openFirst((d.picks || []).filter((p) => p.game.id === id)), "Todavía no hay ninguno gratis publicado."))
      + section("Quién no juega", out.map(([team, rows]) => `<h3>${e(team)}</h3>${list(rows.map(outRow))}`).join("") || "<p>Ninguna baja en el último parte.</p>")
      + section("La misma apuesta, según la casa", list((d.seo?.games?.[id] || []).map(propRow), "Las casas aún no han abierto apuestas de jugadores.")),
  };
}

const value = (stats, stat) => (SUMS[stat] || [stat]).reduce((sum, k) => sum + (stats[k] ?? 0), 0);
function player(d) {
  const p = d.player?.player;
  if (!p || p.sport !== "nba" || !d.player.games?.length) return null;
  const last = d.player.games.slice(0, 10);
  const mean = (stat) => num(Math.round((10 * last.reduce((sum, g) => sum + value(g.stats, stat), 0)) / last.length) / 10);
  const averages = `${mean("pts")} puntos, ${mean("reb")} rebotes y ${mean("ast")} asistencias`;
  const lines = (d.lines?.props || []).filter((l) => STATS[l.market]).map((l) => {
    const over = last.filter((g) => value(g.stats, l.stat) > l.line).length;
    const pays = [["más", l.best_over], ["menos", l.best_under]].filter(([, b]) => b).map(([w, b]) => `${w}, a ${odd(b.price)} en ${e(b.bookmaker)}`).join("; ");
    return `<strong>${num(l.line)} ${STATS[l.market]}</strong>: ${pays}. Pasó de ahí en ${over} de sus últimos ${last.length}`;
  });
  return {
    path: playerPath(p),
    title: `${p.name}: últimos partidos y cuotas de hoy`,
    description: `${p.name}${p.team ? ` (${p.team.name})` : ""}: ${averages} de media en sus últimos ${last.length} partidos, y qué casa paga más por cada una de sus apuestas de hoy.`,
    h1: `${p.name}: últimos partidos y cuotas`,
    main: `<p>${e(p.team?.name || "")}. De media en sus últimos ${last.length} partidos: ${averages}.</p>`,
    more: section(`Apuestas de ${p.name} para su próximo partido`, list(lines, "Ahora mismo no hay ninguna abierta."))
      + section("Partido a partido", list(last.map((g) => `${e(SHORT.format(new Date(g.date)))}, ${g.home ? "en casa contra" : "fuera contra"} ${e(g.opponent.short_name)}: ${plural(g.stats.pts, "punto")}, ${plural(g.stats.reb, "rebote")} y ${plural(g.stats.ast, "asistencia")} en ${plural(Math.round(g.minutes), "minuto")}`))),
  };
}

const BUILD = { picks, props, games, news, game, players: player };
// los datos que necesita cada una; `seo` lo resume web_export.py: el JSON de props pesa 2,4 MB
const DATA = {
  picks: () => ({ picks: "/api/picks" }),
  props: () => ({ seo: "seo" }),
  games: () => ({ games: "/api/games?sport=nba&days=3", seo: "seo" }),
  news: () => ({ injuries: "/api/injuries?sport=nba" }),
  game: () => ({ games: "/api/games?sport=nba&days=3", picks: "/api/picks", injuries: "/api/injuries?sport=nba", seo: "seo" }),
  players: (id) => ({ player: `/api/players/${id}/games?limit=200`, lines: `/api/players/${id}/props` }),
};

// Título, descripción, dirección y contenido de una página, o null si ya no hay datos (un partido que ya pasó).
export async function landing({ view, id }, load, now = new Date()) {
  const wanted = Object.entries(DATA[view](id));
  const d = Object.fromEntries(await Promise.all(wanted.map(async ([k, path]) => [k, await load(path)])));
  const p = BUILD[view](d, DAY.format(now), id);
  if (!p) return null;
  const path = p.path || pathOf(view);
  const nav = section("Más de NBA en Gipsy365", list(LINKS.filter(([to]) => to !== path).map(([to, text]) => link(to, text))));
  const query = `view=${view}${view === "game" ? `&game=${id}` : view === "players" ? `&player=${id}` : ""}`;
  return {
    title: `${p.title} | Gipsy365`,
    description: p.description,
    canonical: SITE_URL + path,
    root: `<main><h1>${e(p.h1)}</h1>${p.main}</main><section id="seo" data-query="${e(query)}">${p.more}${nav}<p>Solo mayores de 18 años. Juega con responsabilidad.</p></section>`,
  };
}

// Direcciones para sitemap.xml: los partidos de los próximos días y los jugadores con apuestas abiertas
export const landingUrls = (gameList, seo) => [...gameList.filter((g) => Number(g.id) && g.home?.name && g.away?.name).map(gamePath), ...(seo?.players || []).map(playerPath)];
