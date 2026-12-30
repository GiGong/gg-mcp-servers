# GG-MCP-LostArk

A **read-only** MCP server over the official
[Lost Ark Open API](https://developer-lostark.game.onstove.com) (Korean service).
It is built for talking about a character with a model: where to grow next,
which build others run, and what an upgrade costs on the market.

Shared setup (the workspace, authentication, running a server and connecting a
client) is in the [repository README](../../README.md). This page covers what is
specific to Lost Ark.

> **Read-only.** The Open API offers nothing that changes game state, and the
> client only allows the inquiry paths listed below. The only thing this server
> writes is a local snapshot database. Only the `collect` command writes to it;
> the server opens it read-only.

---

## Tools

Paths and models were taken from the developer portal's Swagger documents
(`/swagger-doc/endpoints/{category}`) and its changelog (V11.0.0), then checked
against live responses.

| Tool | API | What it returns |
|---|---|---|
| `character_overview` | `GET /armories/characters/{name}` | One-screen summary, about 2 KB |
| `character_detail` | same call, from cache | Chosen sections at `brief` / `standard` / `full` depth |
| `character_roster` | `GET /characters/{name}/siblings` | Every character on the account |
| `market_search` | `POST /markets/items` | Market listings with per-unit prices |
| `market_prices` | `POST /markets/items` | Prices by exact name, or a saved preset (gems, growth materials, ark grid gems, infusion scrolls) |
| `market_history` | `GET /markets/items/{id}` | 14 days of daily averages, with a summary |
| `stats_builds` | local snapshots | Build statistics over your ranker list |

Not wrapped: news, events and alarms (out of scope), and `POST /markets/trades`,
which returns the same rows as `/markets/items` minus the current price. The API
has no guild, ranking or character-search endpoint.

V11 came with Lost Ark Part 2 and dropped the auction house, cards, skill runes
and the older combat stats. The tools and sections that covered them are gone.
Gems now trade on the market, so `market_prices(preset="보석")` prices them.

## Controlling context size

One full armory response is several hundred KB, nearly all tooltip markup.
Passing it through is not an option, so the character is fetched once, cached,
and every view is cut from that copy:

- `character_overview` — about 2 KB.
- `character_detail(sections=[...], detail=..., match=[...])` — choose sections
  finer than the API's own, filter by slot or name, and pick the depth. Gear is
  split by how it grows: `equipment` (refined: weapon, armour, 완갑, 허리띠),
  `accessories` (infused: necklace, earrings, rings, 팔찌, 인장, 성물) and
  `misc_equipment` (보주 and any slot this server does not know yet).
  - `brief`: one line per item
  - `standard`: parsed fields (`refine` 재련, `infusion` 마력 주입 phase,
    `polish` 연마, effects by source, engraving levels, tripods, gem slot and
    effect, ark passive styles, ark grid options with active flags)
  - `full`: standard plus the tooltip as plain-text lines
- Drill-down calls reuse the cached character and cost **no quota**.
- Responses over 40 000 characters fall back from `full` to `standard`, then
  trim lists, and say what was cut.

## Cache and refresh

| Data | TTL |
|---|---|
| Character | 3 min |
| Roster | 5 min |
| Market search | 1 min |
| Market history | 10 min |
| Market categories | 24 h |

Every tool takes `refresh=true`. A refresh within 10 s of the last fetch is
served from cache and flagged `refresh_suppressed`. Responses with game
data carry `cache.age_sec`, and most carry `quota.remaining`.

## Things the live API does that the docs do not warn you about

Handled in code:

| Behaviour | Handling |
|---|---|
| A missing character returns **200** with `null` (siblings: `[]`), not 404 | Converted to `kind: not_found` |
| Searches without `CategoryCode` return 400 with an empty body | Categories resolved by name; name-only look-ups try likely categories in turn |
| Tooltip `Element_NNN` numbering differs per item, slots can be null, and one field can be `'106000'` on one item and `63000` on the next | Parsed by element type and label text, never by number; every number coerced |
| Markup appears outside tooltips too | Every string is cleaned |
| Tooltip labels carry the step, e.g. `[연마] 5단계`, and an infused piece at phase 1 words its label differently | The step becomes a field and the effects get one stable name |
| `EnhanceLevel` is 0 both for +0 gear and for gear that cannot be refined | `EnhanceTier` tells them apart |
| Gems are listed on the skills that hold them, and each tooltip shows the effects of both slots | Only the effects of the slot in use are returned |
| Engravings have an `EnhanceLevel` the docs do not explain | Passed through as `enhance_level` |
| `CombatPower`, `ItemAvgLevel` are strings like `"1,234.56"`; roster and profile item levels can differ by 0.01 | Parsed to numbers; profile is authoritative |
| Market prices and history averages are **per bundle** (`BundleCount` 1, 10 or 100) | `unit_price` / `unit_avg_price` added |
| Empty result pages return `Items: null` | Treated as empty |
| One market name can be several rows: another grade has another id, another remaining trade count shares the id | Look-ups by name return every row; `market_history` asks for an id when grades differ |
| `YDayAvgPrice` and the daily average are 0 when nothing was traded | Dropped, and left out of the summary |
| Skill tooltips end with a "next level" preview | Cut |

Not yet observed: the response body during maintenance (documented as 503;
handled as `kind: maintenance` with a 60 s pause), and how soon an in-game change
reaches the armory.

## Rate limit

| Item | Value |
|---|---|
| API quota | 100 requests per minute per key (`X-RateLimit-*` headers) |
| Server throttle | `LOSTARK_RATE_LIMIT_PER_MIN`, default 90; startup fails above 100 |
| 429 handling | Waits for the reset if it is within `LOSTARK_MAX_WAIT_SEC`, else returns `rate_limited` with `retry_after_sec` |
| Collector | Its own 50/min share, and pauses while the API reports 30 or fewer left, so a running server keeps headroom |

The throttle combines a local sliding window with the server's own counter, so
other processes spending the same key are accounted for.

## Ranker statistics

There is no ranking API, so statistics come from names you list yourself:

1. Put character names in `servers/lostark/local/rankers.txt`, one per line
   (`#` starts a comment). `local/` is gitignored.
2. Run the collector. It snapshots each character's parsed sections into
   `local/snapshots.sqlite3`, skipping names collected in the last 20 hours:

   ```bash
   uv run gg-mcp-lostark collect             # all due names
   uv run gg-mcp-lostark collect --dry-run   # just report what is due
   ```

3. Ask through `stats_builds(character_class=..., aspect=...)`. Aspects:
   `summary`, `build`, `arkpassive`, `engravings`, `skills`, `gems`, `stats`,
   `accessories`, `arkgrid`, `equipment`. Every response reports the sample size
   and snapshot age.

Snapshots saved before the V11 change have other fields. They are ignored, and
the collector fetches those characters again.

## Market presets

`data/market_presets.toml` holds saved market searches by category name. Add your
own; `market_prices` lists the names in its description when the server starts.

---

## Setup

```bash
cp servers/lostark/.env.example servers/lostark/.env
chmod 600 servers/lostark/.env
$EDITOR servers/lostark/.env
```

Fill in your JWT and generate the connector token (`AUTH_MODE=bearer`, the
default in the example):

```bash
python3 -c "import secrets; print('MCP_BEARER_TOKEN=' + secrets.token_urlsafe(32))"
```

In Claude, add a custom connector with the URL `https://<your-host>/mcp`, choose
**No sign-in**, and add the request header `Authorization` with the value
`Bearer <MCP_BEARER_TOKEN>`. Register the exact `/mcp` URL: a redirect to another
host drops the header.

ChatGPT and the Gemini app cannot send fixed headers; they connect with OAuth
only. To serve them as well, set `AUTH_MODE=both` and also generate
`OAUTH_PASSPHRASE` (`token_urlsafe(32)`) and `OAUTH_SIGNING_SECRET`
(`token_urlsafe(48)`). Claude keeps using the header; in ChatGPT, turn on
developer mode, create a connector with the same `/mcp` URL and OAuth
authentication, and type the passphrase on the login page that opens. The cost
is that the login page and OAuth routes are public again. `AUTH_MODE=oauth`
drops the header and keeps only the passphrase flow.

Then, from the repository root:

```bash
uv sync
./deploy/install.sh lostark
```

### Checks

```bash
# Parsing and statistics against the fixtures, no network
uv run python servers/lostark/check_parsing.py

# Every tool against the live API (about 10 requests)
uv run python servers/lostark/smoke_test.py <character name>
```

`fixtures/` copies the shape of real responses. Characters, levels and prices in it
are made up.

---

## Disclaimer

- **Unofficial.** Not affiliated with, endorsed by, or supported by Smilegate.
  Lost Ark is a trademark of Smilegate.
- **You supply your own key.** No API key is contained in or distributed with
  this repository. You are responsible for keeping it safe and for complying
  with the Lost Ark Open API terms of use.
- **No game data is redistributed.** This is a client wrapper; data comes from
  your own key at request time. The fixtures hold test values.
- Provided as-is under the MIT License, with no warranty as to accuracy or
  timeliness.
