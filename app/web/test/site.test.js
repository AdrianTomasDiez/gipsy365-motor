import assert from "node:assert/strict";
import { test } from "node:test";
import { dataName, escapeHtml, page, pageMeta, rootHtml, searchPlayers, sitemap, gameText } from "../src/site.js";

test("same file name as web_export.data_name", async () => {
  // nombres calculados con bet321.web_export.data_name
  const cases = {
    "/api/props?sport=nba": "12279f4b5c059e97854f.json",
    "/api/props/2729%3A252%3Aplayer_assists%3A4.5%3Aover?sport=nba": "1248d227b32baf40d04b.json",
    "/api/props/2729:252:player_assists:4.5:over?sport=nba": "1248d227b32baf40d04b.json",
    "/api/arbitrage?": "7161172d69fc88c37a76.json",
    "/api/value-bets?min_ev=0.02&": "52d3f9df07886e956f05.json",
  };
  for (const [path, name] of Object.entries(cases)) assert.equal(await dataName(`https://x.dev${path}`), name, path);
});

test("player search ignores accents and case", () => {
  const players = [{ name: "Luka Dončić" }, { name: "Jayson Tatum" }, { name: "Jae'Sean Tate" }];
  assert.deepEqual(searchPlayers(players, "doncic", 10).map((p) => p.name), ["Luka Dončić"]);
  assert.deepEqual(searchPlayers(players, "TAT", 1).map((p) => p.name), ["Jae'Sean Tate"]);
});

test("escapes HTML in pick text", () => {
  assert.equal(escapeHtml(`<script>"a" & 'b'</script>`), "&lt;script&gt;&quot;a&quot; &amp; &#39;b&#39;&lt;/script&gt;");
  const html = rootHtml("picks", [
    { player: { name: "<img src=x onerror=alert(1)>" }, label: "Más de 5.5", market: "player_points", price: 1.8, bookmaker: "Paf",
      game: { start_time: "2026-12-09T00:00:00+00:00", home: { name: "Atlanta Hawks" }, away: { name: "Boston Celtics" } } },
    { vip: true, title: "secreto VIP", game: {} },
  ]);
  assert.ok(!html.includes("<img"));
  assert.ok(html.includes("&lt;img src=x"));
  assert.ok(html.includes("Puntos · Boston Celtics @ Atlanta Hawks"));
  assert.ok(html.includes("9 dic") && html.includes("01:00"), html); // hora de Madrid, no UTC
  assert.ok(html.includes("Cuota 1.80 en Paf"));
  assert.ok(!html.includes("secreto VIP"));
});

test("title and canonical per view", () => {
  const m = (q) => pageMeta(new URL(`https://x.dev/${q}`));
  assert.equal(m("").title, "Picks NBA gratis, en la casa que mejor los paga | Gipsy365");
  assert.equal(m("").canonical, "https://gipsy365.com/");
  assert.equal(m("?view=home").canonical, "https://gipsy365.com/");
  assert.equal(m("?view=picks").canonical, "https://gipsy365.com/?view=picks");
  assert.equal(m("?view=recap&event=401910133x").canonical, "https://gipsy365.com/?view=recap&event=401910133");
  assert.equal(m("?view=bank").title, "Resultados e historial | Gipsy365");
  assert.equal(m("?view=bank").canonical, "https://gipsy365.com/?view=bank");
  assert.equal(m("?view=<x>").view, "home");
  assert.equal(m("?view=game&game=12<3").canonical, "https://gipsy365.com/?view=game&game=123");
});

test("serves index.html unchanged when there is no data or something fails", async () => {
  const index = "<html><head><title>Gipsy365</title></head><body><div id=\"root\"></div></body></html>";
  const env = { ASSETS: { fetch: async (u) => (new URL(u).pathname === "/" ? new Response(index) : new Response("no", { status: 404 })) } };
  // en Node no hay HTMLRewriter: el Worker tiene que caer en el index tal cual
  const res = await page(new URL("https://x.dev/?view=picks"), env);
  assert.equal(res.status, 200);
  assert.equal(await res.text(), index);
});

test("props, insights and games pages carry their rows for search engines", () => {
  const game = { id: 7, sport: "nba", start_time: "2026-12-18T00:00:00+00:00", home: { name: "Indiana Pacers" }, away: { name: "Portland Trail Blazers" } };
  const props = rootHtml("props", [{ player: { name: "Ivica Zubac" }, label: "Más de 2.5", market: "player_assists", price: 2.25, bookmaker: "Kirolbet", game }]);
  assert.ok(props.includes("Ivica Zubac: Más de 2.5 Asistencias") && props.includes("Cuota 2.25 en Kirolbet"));
  const ins = rootHtml("insights", [{ player: { name: "Andrew Nembhard" }, text: "10 partidos seguidos sin tapones.", label: "Menos de 0.5", market: "player_blocks", game }]);
  assert.ok(ins.includes("10 partidos seguidos sin tapones."));
  const games = rootHtml("games", [game]);
  assert.ok(games.includes('href="/?view=game&amp;game=7"') && games.includes("Portland Trail Blazers @ Indiana Pacers"));
  assert.equal(rootHtml("props", Array(60).fill({ player: { name: "X" }, label: "L", market: "m", game: {} })).match(/<li>/g).length, 40);
  assert.ok(rootHtml("news", []).includes("<h1>Noticias y lesionados</h1>"));
});

test("cada texto legal tiene su título y su dirección canónica; uno que no existe es la portada", () => {
  const m = pageMeta(new URL("https://x.dev/?legal=privacidad"));
  assert.equal(m.title, "Política de privacidad | Gipsy365");
  assert.match(m.canonical, /\/\?legal=privacidad$/);
  assert.equal(pageMeta(new URL("https://x.dev/?legal=nada")).title, "Picks NBA gratis, en la casa que mejor los paga | Gipsy365");
});

test("sitemap adds one url per upcoming game", async () => {
  const nba = await dataName("https://x.dev/api/games?sport=nba&days=3");
  const env = {
    ASSETS: {
      fetch: async (u) => {
        const path = new URL(u).pathname;
        if (path === "/sitemap.xml") return new Response('<urlset>\n  <url><loc>https://gipsy365.com/</loc></url>\n</urlset>');
        if (path === `/data/${nba}`) return Response.json([{ id: 1624 }, { id: "x" }]);
        return new Response("no", { status: 404, headers: { "Content-Type": "text/html" } });
      },
    },
  };
  const xml = await (await sitemap(new URL("https://x.dev/sitemap.xml"), env)).text();
  assert.match(xml, /\?view=game&amp;game=1624<\/loc>/);
  assert.equal((xml.match(/<url>/g) || []).length, 2);
  assert.ok(xml.trim().endsWith("</urlset>"));
});

test("each game page has its teams in the title", async () => {
  const g = { sport: "nba", start_time: "2026-12-18T01:00:00+00:00", home: { name: "Denver Nuggets" }, away: { name: "Atlanta Hawks" } };
  const file = await dataName("https://x.dev/api/games/1624/odds");
  const env = {
    ASSETS: {
      fetch: async (u) => {
        const path = new URL(u).pathname;
        if (path === "/") return new Response("<html><head><title>x</title><meta name=\"description\" content=\"\"></head><body><div id=\"root\"></div></body></html>", { headers: { "Content-Type": "text/html" } });
        if (path === `/data/${file}`) return Response.json({ game: g, markets: [] });
        return new Response("no", { status: 404, headers: { "Content-Type": "text/html" } });
      },
    },
  };
  assert.equal(gameText(g)[0], "Denver Nuggets - Atlanta Hawks: cuotas, picks y rachas");
  if (typeof HTMLRewriter === "undefined") return; // en Node no hay HTMLRewriter: solo el texto
  const html = await (await page(new URL("https://x.dev/?view=game&game=1624"), env)).text();
  assert.match(html, /<title>Denver Nuggets - Atlanta Hawks: cuotas, picks y rachas \| Gipsy365<\/title>/);
});

test("the legal notice with the owner's data is kept out of search engines", async () => {
  const { headHtml } = await import("../src/site.js");
  assert.match(headHtml(pageMeta(new URL("https://x.dev/?legal=aviso"))), /<meta name="robots" content="noindex">/);
  assert.doesNotMatch(headHtml(pageMeta(new URL("https://x.dev/?legal=privacidad"))), /noindex/);
});

test("las direcciones viejas llevan a gipsy365.com; lo que viene de Amazon y la API no", async () => {
  const { default: site } = await import("../src/site.js");
  const env = { FRONT_KEY: "k", ASSETS: { fetch: async () => new Response("<html></html>") }, API: { fetch: async () => new Response("api") } };
  const old = await site.fetch(new Request("https://gipsy365-web.x.workers.dev/?view=picks"), env);
  assert.equal(old.status, 301);
  assert.equal(old.headers.get("Location"), "https://gipsy365.com/?view=picks");
  const viaAmazon = await site.fetch(new Request("https://gipsy365-web.x.workers.dev/?view=picks", { headers: { "X-Front-Key": "k" } }), env);
  assert.equal(viaAmazon.status, 200);
  const amazonSinClave = await site.fetch(new Request("https://gipsy365-web.x.workers.dev/", { headers: { "X-Amz-Cf-Id": "abc" } }), env);
  assert.equal(amazonSinClave.status, 200);
  const api = await site.fetch(new Request("https://gipsy365.pages.dev/api/players?search=a"), env);
  assert.notEqual(api.status, 301);
  const noKey = await site.fetch(new Request("https://gipsy365-web.x.workers.dev/"), { ...env, FRONT_KEY: undefined });
  assert.equal(noKey.status, 200);
});

test("una dirección que no existe contesta 404, también si es un archivo", async () => {
  const { default: site } = await import("../src/site.js");
  const env = { ASSETS: { fetch: async (u) => (new URL(u).pathname === "/" ? new Response("<html></html>") : new Response("no", { status: 404 })) } };
  const status = async (path) => (await site.fetch(new Request(`https://gipsy365.com${path}`), env)).status;
  assert.equal(await status("/?view=picks"), 200);
  assert.equal(await status("/no-existe"), 404);
  assert.equal(await status("/assets/index-viejo.js"), 404);
});
