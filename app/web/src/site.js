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

export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    if (ACCOUNT.test(url.pathname)) return env.API.fetch(request);
    if (request.method !== "GET") return json({ detail: "Solo en la versión local" }, 405);
    // un archivo que no existe devuelve la página (modo SPA): solo vale si es JSON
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
