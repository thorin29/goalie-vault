"""GoalieVault backend: a small JSON-file store for goalie game logs.

Data lives in DATA_DIR (a Docker volume):
  games.json      the game list
  settings.json   rinks: period length and locations for each rink or organization
  backups/        a timestamped copy of games.json is kept before every change
"""
from __future__ import annotations

import json
import os
import secrets
import tempfile
import threading
from datetime import datetime
from pathlib import Path
from typing import Literal, Optional

from fastapi import FastAPI, HTTPException, Request
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field, field_validator

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = Path(os.environ.get("DATA_DIR", "/data"))
STATIC_DIR = Path(os.environ.get("STATIC_DIR", BASE_DIR / "static"))
DATA_FILE = DATA_DIR / "games.json"
SETTINGS_FILE = DATA_DIR / "settings.json"
BACKUP_DIR = DATA_DIR / "backups"
SEED_FILE = STATIC_DIR / "seed.json"
MAX_BACKUPS = int(os.environ.get("MAX_BACKUPS", "50"))

VERSION_FILE = BASE_DIR / "VERSION"
APP_VERSION = VERSION_FILE.read_text().strip() if VERSION_FILE.exists() else "dev"

DEFAULT_SETTINGS = {"rinks": {}}

app = FastAPI(title="GoalieVault API", version=APP_VERSION)
_lock = threading.Lock()


# ── Models ───────────────────────────────────────────────────────────────────

class Game(BaseModel):
    """One game. `ga` is every goal against on the scoreboard; `en` is how many
    of those went into an empty net (not charged to the goalie)."""

    model_config = ConfigDict(extra="allow")  # keep unknown fields from imports

    id: Optional[str] = None
    date: str = ""
    season: str = Field(min_length=1)   # e.g. "Fall 2026"
    team: str = ""                       # your team that season, e.g. "Blue Line" (optional)
    playoff: bool = False                # playoff game (False = regular season)
    venue: str = ""          # rink or organization, e.g. "City Ice"
    rink: str = ""           # location within it, e.g. "North" (optional)
    div: str = ""
    opponent: str = Field(min_length=1)
    gf: Optional[int] = Field(default=None, ge=0)
    sa: int = Field(default=0, ge=0)
    ga: int = Field(default=0, ge=0)
    en: int = Field(default=0, ge=0)
    result: Literal["W", "L", "OTL", "T", "ND", "?"] = "?"
    ot: Literal["", "OT", "SO"] = ""
    mp: str = ""
    notes: str = ""

    @field_validator("season", "team", "opponent", "venue", "rink", "div", "notes", "date", "mp", mode="before")
    @classmethod
    def _strip(cls, v):
        return v.strip() if isinstance(v, str) else ("" if v is None else str(v))

    @field_validator("en")
    @classmethod
    def _en_not_more_than_ga(cls, v, info):
        ga = info.data.get("ga", 0)
        if v > ga:
            raise ValueError("empty-net goals can't be more than total goals against")
        return v


class RinkInfo(BaseModel):
    period: Optional[int] = Field(default=None, ge=1, le=60)   # minutes per period
    locations: list[str] = Field(default_factory=list)       # e.g. ["North", "South"]

    @field_validator("locations")
    @classmethod
    def _clean_locations(cls, v):
        out, seen = [], set()
        for name in v:
            name = str(name).strip()
            if name and name.lower() not in seen:
                seen.add(name.lower())
                out.append(name)
        return sorted(out, key=str.lower)


class Settings(BaseModel):
    # Each rink or organization, e.g.
    # {"City Ice": {"period": 17, "locations": ["North", "South"]}}.
    # New games there get 3 × the period length as minutes played.
    rinks: dict[str, RinkInfo] = Field(default_factory=dict)

    @field_validator("rinks", mode="before")
    @classmethod
    def _upgrade_and_clean(cls, v):
        out = {}
        for name, info in (v or {}).items():
            name = str(name).strip()
            if not name:
                continue
            if isinstance(info, (int, float)):  # v2.1 stored just the period length
                info = {"period": int(info)}
            out[name] = info
        return out


# ── Storage helpers ──────────────────────────────────────────────────────────

def _atomic_write(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=path.name, suffix=".tmp")
    try:
        with os.fdopen(fd, "w") as f:
            json.dump(data, f, indent=2)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def _read_json(path: Path):
    try:
        return json.loads(path.read_text())
    except json.JSONDecodeError as e:
        # Never silently start over: an empty list would overwrite real data.
        raise HTTPException(
            status_code=500,
            detail=f"{path.name} is not valid JSON ({e}). Restore a copy from {BACKUP_DIR}.",
        )


def load_games() -> list[dict]:
    if DATA_FILE.exists():
        data = _read_json(DATA_FILE)
    elif SEED_FILE.exists():
        data = json.loads(SEED_FILE.read_text())
        _atomic_write(DATA_FILE, data)
    else:
        data = []
    changed = False
    for g in data:  # older files may have games without an id
        if not g.get("id"):
            g["id"] = new_id()
            changed = True
    if changed:
        _atomic_write(DATA_FILE, data)
    return data


def _backup() -> None:
    if not DATA_FILE.exists():
        return
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    (BACKUP_DIR / f"games-{stamp}.json").write_bytes(DATA_FILE.read_bytes())
    for old in sorted(BACKUP_DIR.glob("games-*.json"))[:-MAX_BACKUPS]:
        old.unlink(missing_ok=True)


def save_games(games: list[dict]) -> None:
    _backup()
    _atomic_write(DATA_FILE, games)


def new_id() -> str:
    return secrets.token_hex(5)


def _dump(game: Game) -> dict:
    return game.model_dump()


# ── Game API ─────────────────────────────────────────────────────────────────

@app.get("/api/games")
def get_games():
    with _lock:
        return load_games()


@app.post("/api/games", status_code=201)
def add_game(game: Game):
    with _lock:
        games = load_games()
        data = _dump(game)
        if not data.get("id") or any(g.get("id") == data["id"] for g in games):
            data["id"] = new_id()
        games.append(data)
        save_games(games)
        return data


@app.put("/api/games/{game_id}")
def update_game(game_id: str, game: Game):
    with _lock:
        games = load_games()
        for i, g in enumerate(games):
            if g.get("id") == game_id:
                data = _dump(game)
                data["id"] = game_id
                games[i] = data
                save_games(games)
                return data
        raise HTTPException(status_code=404, detail="Game not found")


@app.delete("/api/games/{game_id}")
def delete_game(game_id: str):
    with _lock:
        games = load_games()
        keep = [g for g in games if g.get("id") != game_id]
        if len(keep) == len(games):
            raise HTTPException(status_code=404, detail="Game not found")
        save_games(keep)
        return {"ok": True, "deleted": game_id}


@app.put("/api/games")
def replace_all_games(games: list[Game]):
    """Bulk replace: used by import, season rename and delete-all."""
    with _lock:
        out, seen = [], set()
        for g in games:
            data = _dump(g)
            if not data.get("id") or data["id"] in seen:
                data["id"] = new_id()
            seen.add(data["id"])
            out.append(data)
        save_games(out)
        return {"ok": True, "count": len(out)}


# ── Backups ──────────────────────────────────────────────────────────────────

@app.get("/api/backups")
def list_backups():
    if not BACKUP_DIR.exists():
        return []
    items = []
    for p in sorted(BACKUP_DIR.glob("games-*.json"), reverse=True):
        try:
            count = len(json.loads(p.read_text()))
        except (json.JSONDecodeError, OSError):
            count = None
        items.append({"name": p.name, "games": count, "bytes": p.stat().st_size})
    return items


@app.post("/api/backups/{name}/restore")
def restore_backup(name: str):
    path = BACKUP_DIR / name
    if path.parent != BACKUP_DIR or not path.name.startswith("games-") or not path.exists():
        raise HTTPException(status_code=404, detail="Backup not found")
    with _lock:
        data = _read_json(path)
        save_games(data)  # the current file is backed up first, so this is undoable
        return {"ok": True, "count": len(data)}


# ── Settings & health ────────────────────────────────────────────────────────

@app.get("/api/settings")
def get_settings():
    data = _read_json(SETTINGS_FILE) if SETTINGS_FILE.exists() else {}
    try:
        return Settings.model_validate({"rinks": data.get("rinks") or {}}).model_dump()
    except ValueError:
        return {"rinks": {}}


@app.put("/api/settings")
def put_settings(settings: Settings):
    data = settings.model_dump()
    _atomic_write(SETTINGS_FILE, data)
    return data


@app.get("/api/health")
def health():
    with _lock:
        return {"status": "ok", "version": APP_VERSION, "games": len(load_games())}


# ── Frontend ─────────────────────────────────────────────────────────────────

@app.middleware("http")
async def no_stale_frontend(request: Request, call_next):
    """Make browsers re-check the page on every load, so a container update
    shows up right away instead of the old cached version."""
    response = await call_next(request)
    if not request.url.path.startswith("/api/"):
        response.headers["Cache-Control"] = "no-cache"
    else:
        response.headers["Cache-Control"] = "no-store"
    return response


app.mount("/", StaticFiles(directory=STATIC_DIR, html=True), name="static")
