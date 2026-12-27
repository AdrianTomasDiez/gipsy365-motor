import assert from "node:assert/strict";
import { test } from "node:test";
import { landing, oldRoute, route } from "../src/landing.js";

const NOW = new Date("2026-12-27T19:00:00Z");
const game = { id: 7, sport: "nba", start_time: "2026-12-27T20:30:00+00:00", home: { name: "Houston Rockets" }, away: { name: "Miami Heat" },
  best_h2h: { home: { bookmaker: "Kirolbet", price: 1.8 }, away: { bookmaker: "Paf", price: 2.1 } } };
const prop = { game: 7, player: { id: 3, name: "Luka Dončić" }, label: "Más de 2.5", market: "player_assists", price: 2.9, bookmaker: "Paf", low: { price: 2.1, bookmaker: "Winamax" }, hits: [6, 10] };
const DATA = {
  "/api/picks": [{ vip: true, title: "secreto", game: { id: -1, sport: "nba" } }, { title: "x", player: { id: 3, name: "<b>Luka" }, label: "Menos de 10.5", market: "player_points", price: 1.9, bookmaker: "Paf", game }],
  "/api/games?sport=nba&days=3": [game],
  "/api/injuries?sport=nba": [{ player: { id: 4, name: "Jimmy Butler" }, team: { name: "Miami Heat" }, status_es: "Baja", comment: "Rodilla", points: 18.1 }, { player: { id: 5, name: "Otro" }, team: { name: "Utah Jazz" }, status_es: "Duda" }],
  seo: { props: [prop], games: { 7: [prop] } },
  "/api/players/3/games?limit=200": { player: { id: 3, name: "Luka Dončić", sport: "nba", team: { name: "Los Angeles Lakers" } },
    games: [30, 20].map((pts) => ({ date: "2026-12-25T02:00:00+00:00", home: true, opponent: { short_name: "HOU" }, minutes: 34.6, stats: { pts, reb: 8, ast: 9 } })) },
  "/api/players/3/props": { props: [{ stat: "pra", market: "player_points_rebounds_assists", line: 44.5, best_over: { price: 1.95, bookmaker: "Paf" }, best_under: null }] },
};
const open = (path) => landing(route(path), async (p) => DATA[p] ?? null, NOW);

test("each address opens its view and the old ones point to it", async () => {
  assert.deepEqual([route("/picks-nba-hoy"), route("/partido/a-b-7"), route("/jugador/luka-doncic-3"), route("/nada"), route("/partido/a-b")], [{ view: "picks" }, { view: "game", id: 7 }, { view: "players", id: 3 }, null, null]);
  assert.deepEqual(["view=news", "view=game&game=7", "view=players", "view=bank"].map((q) => oldRoute(new URLSearchParams(q))), [{ view: "news" }, { view: "game", id: 7 }, null, null]);
  assert.equal((await landing({ view: "game", id: 7 }, async (p) => DATA[p] ?? null, NOW)).canonical, "https://gipsy365.com/partido/houston-rockets-miami-heat-7");
});

test("picks and injuries carry their data, without VIP picks or HTML from outside", async () => {
  const picks = await open("/picks-nba-hoy");
  assert.equal(picks.title, "Picks NBA hoy, 27 de diciembre: pronósticos gratis | Gipsy365");
  assert.ok(picks.root.includes("menos de 10,5 puntos") && picks.root.includes("cuota 1,90 en Paf") && picks.root.includes("&lt;b&gt;Luka"));
  assert.ok(!picks.root.includes("secreto") && !picks.root.includes("<b>"));
  assert.ok(picks.root.includes('data-query="view=picks"') && !picks.root.includes('href="/picks-nba-hoy"')); // no se enlaza a sí misma
  const out = await open("/bajas-nba-hoy");
  assert.ok(out.root.includes("<h2>Miami Heat</h2>") && out.root.includes("Jimmy Butler</a></strong>: Baja. Rodilla. 18,1 puntos por partido"));
});

test("the game page has odds, picks, injuries of both teams and the bets that change most", async () => {
  const { root } = await open("/partido/houston-rockets-miami-heat-7");
  for (const bit of ["Houston Rockets 1,80 en Kirolbet", "menos de 10,5 puntos", "Jimmy Butler", "2,90 en Paf y 2,10 en Winamax. Lo ha cumplido en 6 de sus últimos 10 partidos", "21:30"]) assert.ok(root.includes(bit), bit);
  assert.ok(!root.includes("Otro"));
  assert.equal(await open("/partido/viejo-99"), null); // ya no hay datos: site.js lleva a otra página
});

test("the player page counts how often he passes each line", async () => {
  const p = await open("/jugador/luka-doncic-3");
  assert.ok(p.description.includes("25 puntos, 8 rebotes y 9 asistencias"));
  assert.ok(p.root.includes("44,5 puntos, rebotes y asistencias</strong>: más, a 1,95 en Paf. Pasó de ahí en 1 de sus últimos 2"));
});

test("without data the pages still open", async () => {
  for (const path of ["/picks-nba-hoy", "/props-nba", "/cuotas-nba", "/bajas-nba-hoy"]) assert.ok((await landing(route(path), async () => null, NOW)).root.includes("<h1>"), path);
});
