"""Keep local fare observations and make each notification decision atomically."""

from contextlib import closing
from decimal import Decimal
import os
from pathlib import Path
import sqlite3


def history_path():
    """Use the same private state directory across CLI and MCP invocations."""
    base = os.environ.get("XDG_STATE_HOME")
    root = Path(base) if base and Path(base).is_absolute() else Path.home() / ".local/state"
    return root / "flights-skill" / "prices.sqlite3"


def _status(amount, low, drop, *, min_drop, max_price):
    if low is None:
        return "baseline"
    if amount >= low:
        return "no_new_low"
    if max_price is not None and amount > max_price:
        return "over_budget"
    if drop < min_drop:
        return "below_threshold"
    return "price_drop"


def _record(db, key, checked_at, amount, **policy):
    previous = db.execute(
        "SELECT checked_at, amount FROM prices WHERE watch = ? ORDER BY checked_at DESC LIMIT 1",
        (key,),
    ).fetchone()
    if previous and previous[0] >= checked_at:
        return {"status": "stale", "should_notify": False}

    # Baselines and alerts are strictly decreasing. A series of small drops can
    # reach min_drop cumulatively, but returning to an old low never alerts.
    low, reference = db.execute(
        """SELECT MIN(amount), MIN(amount) FILTER (WHERE status IN ('baseline', 'price_drop'))
           FROM prices WHERE watch = ?""", (key,),
    ).fetchone()
    drop = Decimal(str(reference)) - Decimal(str(amount)) if previous else None
    status = _status(amount, low, drop, **policy)
    db.execute("INSERT INTO prices (watch, checked_at, amount, status) VALUES (?, ?, ?, ?)",
               (key, checked_at, amount, status))
    return {
        "status": status, "should_notify": status == "price_drop",
        "previous_amount": previous[1] if previous else None, "previous_low": low,
        "reference_amount": reference, "drop_amount": float(max(0, drop)) if previous else None,
    }


def record_prices(quotes, *, min_drop, max_price):
    """Commit a batch only after all live lookups finish, serializing concurrent checks."""
    if not quotes:
        return {}
    path = history_path()
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    if not path.exists():
        path.touch(mode=0o600)
    with closing(sqlite3.connect(path)) as db:
        with db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("""CREATE TABLE IF NOT EXISTS prices (
                watch TEXT NOT NULL, checked_at TEXT NOT NULL, amount NUMERIC NOT NULL,
                status TEXT NOT NULL, PRIMARY KEY (watch, checked_at)
            )""")
            return {
                key: _record(db, key, checked_at, amount, min_drop=min_drop, max_price=max_price)
                for key, (checked_at, amount) in quotes.items()
            }


def read_history(keys, limit):
    """Read recent observations in descending order without creating state."""
    path = history_path()
    if not path.exists():
        return {key: [] for key in keys}
    with closing(sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True)) as db:
        # A concurrent or rolled-back first write can leave a file with no schema yet.
        db.execute("BEGIN")
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name = 'prices'").fetchone():
            return {key: [] for key in keys}
        db.row_factory = sqlite3.Row
        return {
            key: [dict(row) for row in db.execute(
                """SELECT checked_at, amount AS price_amount, status FROM prices
                   WHERE watch = ? ORDER BY checked_at DESC LIMIT ?""", (key, limit),
            )] for key in keys
        }
