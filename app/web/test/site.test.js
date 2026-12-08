import assert from "node:assert/strict";
import { test } from "node:test";
import { dataName, searchPlayers } from "../src/site.js";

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
