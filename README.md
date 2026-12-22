# GoalieVault 🥅

A self-hosted stats tracker for hockey goalies. One small Docker container, your data in a JSON file you own.

## Features

- Career, season, team and per-rink stats: GP, record, SA, GA, saves, SV%, GAA, shutouts
- Save-percentage-by-season chart, personal bests and your last five games
- Game list with search, filters, sortable columns and a totals row for whatever you've filtered (handy for "how do I do against this team?")
- Regular season and playoff games marked separately, with stats for each
- Bulk edit: tick games (or every game matching your filters) and set season, team, game type, rink, location or division for all of them at once, with undo
- Add and **edit** games, with a live preview of exactly what will be saved and checks that stop impossible entries
- Pick-or-add menus for season, rink, division and opponent, so names stay consistent
- Rinks with locations under them (e.g. an organization with several arenas), stats by rink and by location, and a period length per rink so new games record minutes played automatically
- Season and team are separate, so one season can have games for two teams. Rename a season or change the team for a whole season in one step, and a one-click tool splits old names like "Blue Line Fall 2024" into team and season
- Import and export (JSON and CSV)
- Automatic backup before every change, with one-click restore
- Works on phones

## How the stats are counted

| Stat | Rule |
|------|------|
| Counted games | Games with 0 shots recorded are saved but left out of every stat (the scorekeeper didn't enter shots). |
| GA | Goals charged to the goalie: goals against **minus empty-net goals**, and minus the shootout winner when you lose in a shootout (it's added to the final score but never charged to the goalie). |
| SA | Shots on the goalie. Empty-net shots and shootout attempts aren't included. |
| SV / SV% | SA − GA, and SV ÷ SA, shown hockey-style (`.912`). |
| GAA | GA ÷ games played. |
| Shutout | A counted game with **no** goals against at all. An empty-net goal ends the shutout, as in the NHL. |
| Record | W–L–OTL, plus ties when you have any. "No decision" games count toward GP and stats but not the record. |

## Run it

### Unraid (Docker template)

| Field | Value |
|-------|-------|
| Repository | `ghcr.io/thorin29/goalie-vault:latest` |
| Port | container `8000` → any free host port |
| Path | container `/data` → `/mnt/user/appdata/goalie-vault` |

Open `http://SERVER-IP:PORT`. To update later, use **Force update** on the container.

### Docker Compose

```bash
docker compose up -d --build
```

Edit the Traefik labels in `docker-compose.yml` (domain, Authelia middleware, network) first if you use them, or remove them.

## Your data

Everything lives in the `/data` volume:

```
/data/games.json      your games
/data/settings.json   rinks: period length and locations
/data/backups/        the last 50 versions of games.json
```

To bring in existing games, use **Data & settings → Import**, or drop a `games.json` into the folder and restart the container. Nothing personal ships in this repository: `static/seed.json` is an empty list.

### Game record

```json
{
  "id": "a1b2c3d4e5",
  "date": "2026-10-12",
  "season": "Winter 2026",
  "team": "Blue Line",
  "playoff": false,
  "venue": "City Ice",
  "rink": "North",
  "div": "DU",
  "opponent": "Chaos",
  "gf": 4,
  "ga": 2,
  "en": 1,
  "sa": 28,
  "result": "W",
  "ot": "",
  "mp": "60:00",
  "notes": ""
}
```

`team` is your team (optional). `playoff` is `true` for playoff games. `venue` is the rink or organization and `rink` is the location within it (optional). `ga` is every goal on the scoreboard and `en` is how many of those were empty-net. `result` is `W`, `L`, `OTL`, `T` or `ND`. `ot` is `""`, `OT` or `SO`. `mp` is minutes played as `MM:SS`; new games get 3 × the rink's period length. It's stored for reference and doesn't affect any stat.

## API

| Method | Path | Does |
|--------|------|------|
| GET | `/api/games` | List games |
| POST | `/api/games` | Add one game |
| PUT | `/api/games/{id}` | Update one game |
| DELETE | `/api/games/{id}` | Delete one game |
| PUT | `/api/games` | Replace the whole list (import, rename, delete all) |
| GET | `/api/backups` | List backups |
| POST | `/api/backups/{name}/restore` | Restore a backup (the current list is backed up first) |
| GET / PUT | `/api/settings` | Rinks, e.g. `{"rinks": {"City Ice": {"period": 17, "locations": ["North", "South"]}}}` |
| GET | `/api/health` | Status, version and game count |

## Releases

The version lives in `VERSION` and shows in the page footer. Every push to `main` builds the image through GitHub Actions and tags it `latest` and with that version.
