"""Campaign registry (SQLite).

Only page metadata lives here: title, description, goal and the public
viewing key. Money, votes and reports are never stored: they are read from
the chain on every request.
"""

from __future__ import annotations

import re
import sqlite3
import threading
import time
from dataclasses import asdict, dataclass

from . import protocol as p

SCHEMA = """
CREATE TABLE IF NOT EXISTS campaigns (
    slug        TEXT PRIMARY KEY,
    title       TEXT NOT NULL,
    organizer   TEXT NOT NULL DEFAULT '',
    description TEXT NOT NULL DEFAULT '',
    goal_zat    INTEGER NOT NULL DEFAULT 0,
    deadline    TEXT NOT NULL DEFAULT '',
    ufvk        TEXT NOT NULL UNIQUE,
    birthday    INTEGER NOT NULL,
    wallet      TEXT NOT NULL,
    address     TEXT NOT NULL,
    cid         TEXT NOT NULL,
    created_at  INTEGER NOT NULL
);
"""

_TRANSLIT = str.maketrans({
    "а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "е": "e", "ё": "e", "ж": "zh", "з": "z",
    "и": "i", "й": "i", "к": "k", "л": "l", "м": "m", "н": "n", "о": "o", "п": "p", "р": "r",
    "с": "s", "т": "t", "у": "u", "ф": "f", "х": "h", "ц": "ts", "ч": "ch", "ш": "sh", "щ": "sch",
    "ъ": "", "ы": "y", "ь": "", "э": "e", "ю": "yu", "я": "ya", "ә": "a", "ғ": "g", "қ": "q",
    "ң": "n", "ө": "o", "ұ": "u", "ү": "u", "һ": "h", "і": "i",
})


def slugify(text: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", text.lower().translate(_TRANSLIT)).strip("-")
    slug = slug[:40].strip("-")
    return slug if len(slug) >= 3 else f"campaign-{slug}".strip("-")


@dataclass
class Campaign:
    slug: str
    title: str
    ufvk: str
    birthday: int
    wallet: str
    address: str
    organizer: str = ""
    description: str = ""
    goal_zat: int = 0
    deadline: str = ""
    cid: str = ""
    created_at: int = 0

    def __post_init__(self) -> None:
        if not self.cid:
            self.cid = p.campaign_id(self.ufvk)
        if not self.created_at:
            self.created_at = int(time.time())


class Store:
    def __init__(self, path: str = "adal.db"):
        self._db = sqlite3.connect(path, check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        self._lock = threading.Lock()
        with self._lock:
            self._db.executescript(SCHEMA)

    def add(self, c: Campaign) -> None:
        row = asdict(c)
        cols = ", ".join(row)
        marks = ", ".join(f":{k}" for k in row)
        with self._lock, self._db:
            self._db.execute(f"INSERT INTO campaigns ({cols}) VALUES ({marks})", row)

    def get(self, slug: str) -> Campaign | None:
        with self._lock:
            r = self._db.execute("SELECT * FROM campaigns WHERE slug = ?", (slug,)).fetchone()
        return Campaign(**dict(r)) if r else None

    def by_ufvk(self, ufvk: str) -> Campaign | None:
        with self._lock:
            r = self._db.execute("SELECT * FROM campaigns WHERE ufvk = ?", (ufvk,)).fetchone()
        return Campaign(**dict(r)) if r else None

    def by_cid(self, cid: str) -> Campaign | None:
        return next((c for c in self.all() if c.cid == cid), None)

    def all(self) -> list[Campaign]:
        with self._lock:
            rows = self._db.execute("SELECT * FROM campaigns ORDER BY created_at DESC").fetchall()
        return [Campaign(**dict(r)) for r in rows]

    def free_slug(self, base: str) -> str:
        slug, n = base, 2
        while self.get(slug) is not None:
            suffix = f"-{n}"
            slug = base[: 40 - len(suffix)] + suffix
            n += 1
        return slug
