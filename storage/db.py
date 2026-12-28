import sqlite3
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
from pathlib import Path

DB_PATH = Path("data.db")


def get_connection():
    return sqlite3.connect(DB_PATH, check_same_thread=False)


def now_iso_minutes() -> str:
    """Local time (Europe/Riga) formatted to minutes, matching your PC clock."""
    return datetime.now(ZoneInfo("Europe/Riga")).strftime("%Y-%m-%d %H:%M")


def init_db():
    conn = get_connection()
    cur = conn.cursor()

    cur.execute("""
        CREATE TABLE IF NOT EXISTS listings (
            listing_id TEXT PRIMARY KEY,
            url TEXT,

            posted_at TEXT,

            first_seen_at TEXT,
            last_seen_at TEXT,
            last_checked_at TEXT,

            status TEXT,

            make TEXT,
            model TEXT,
            year INTEGER,

            engine_size TEXT,
            fuel_type TEXT,
            transmission TEXT,
            mileage INTEGER,

            color TEXT,
            body_type TEXT,
            tech_inspection TEXT,

            location TEXT,
            visits INTEGER,

            price REAL,
            currency TEXT
        )
    """)

    cur.execute("""
        CREATE TABLE IF NOT EXISTS price_history (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            listing_id TEXT NOT NULL,
            price REAL,
            currency TEXT,
            seen_at TEXT
        )
    """)

    # Which brand lists each listing was seen in
    cur.execute("""
        CREATE TABLE IF NOT EXISTS listing_sources (
            listing_id TEXT NOT NULL,
            source TEXT NOT NULL,
            PRIMARY KEY (listing_id, source)
        )
    """)

    # Columns added later, so databases made before them keep working
    existing = {row[1] for row in cur.execute("PRAGMA table_info(listings)")}
    for column in ("missing_since", "removed_at"):
        if column not in existing:
            cur.execute(f"ALTER TABLE listings ADD COLUMN {column} TEXT")

    cur.execute("CREATE INDEX IF NOT EXISTS idx_listings_status ON listings(status)")
    cur.execute("CREATE INDEX IF NOT EXISTS idx_listings_last_checked ON listings(last_checked_at)")
    cur.execute("CREATE INDEX IF NOT EXISTS idx_price_history_listing_seen ON price_history(listing_id, seen_at)")

    conn.commit()
    conn.close()


def get_all_listing_ids():
    conn = get_connection()
    cur = conn.cursor()
    cur.execute("SELECT listing_id FROM listings")
    rows = cur.fetchall()
    conn.close()
    return {r[0] for r in rows} if rows else set()


def listing_exists(conn, listing_id: str) -> bool:
    cur = conn.cursor()
    cur.execute("SELECT 1 FROM listings WHERE listing_id = ? LIMIT 1", (listing_id,))
    return cur.fetchone() is not None


def get_listing_price(conn, listing_id: str):
    cur = conn.cursor()
    cur.execute("SELECT price FROM listings WHERE listing_id = ?", (listing_id,))
    row = cur.fetchone()
    return row[0] if row else None


def upsert_listing(listing_id: str, url: str, data: dict):
    now = now_iso_minutes()
    posted_at = data.get("posted_at")

    conn = get_connection()
    cur = conn.cursor()

    try:
        exists = listing_exists(conn, listing_id)

        if not exists:
            cur.execute("""
                INSERT INTO listings (
                    listing_id, url,
                    posted_at,
                    first_seen_at, last_seen_at, last_checked_at,
                    status,
                    make, model, year,
                    engine_size, fuel_type, transmission, mileage,
                    color, body_type, tech_inspection,
                    location, visits,
                    price, currency
                ) VALUES (
                    ?,?,
                    ?,
                    ?,?,?,
                    ?,
                    ?,?,?,
                    ?,?,?,?,
                    ?,?,?,
                    ?,?,
                    ?,?
                )
            """, (
                listing_id, url,
                posted_at,
                now, now, now,
                "active",
                data.get("make"),
                data.get("model"),
                data.get("year"),
                data.get("engine_size"),
                data.get("fuel_type"),
                data.get("transmission"),
                data.get("mileage"),
                data.get("color"),
                data.get("body_type"),
                data.get("tech_inspection"),
                data.get("location"),
                data.get("visits"),
                data.get("price"),
                data.get("currency"),
            ))

            if data.get("price") is not None:
                cur.execute("""
                    INSERT INTO price_history (listing_id, price, currency, seen_at)
                    VALUES (?,?,?,?)
                """, (listing_id, data.get("price"), data.get("currency"), now))

        else:
            cur.execute("""
                UPDATE listings
                SET
                    url = ?,
                    posted_at = ?,
                    last_seen_at = ?,
                    last_checked_at = ?,
                    status = 'active',

                    make = ?,
                    model = ?,
                    year = ?,

                    engine_size = ?,
                    fuel_type = ?,
                    transmission = ?,
                    mileage = ?,

                    color = ?,
                    body_type = ?,
                    tech_inspection = ?,

                    location = ?,
                    visits = ?,

                    currency = ?
                WHERE listing_id = ?
            """, (
                url,
                posted_at,
                now,
                now,

                data.get("make"),
                data.get("model"),
                data.get("year"),

                data.get("engine_size"),
                data.get("fuel_type"),
                data.get("transmission"),
                data.get("mileage"),

                data.get("color"),
                data.get("body_type"),
                data.get("tech_inspection"),

                data.get("location"),
                data.get("visits"),

                data.get("currency"),
                listing_id
            ))

            old_price = get_listing_price(conn, listing_id)
            new_price = data.get("price")

            if new_price is not None and old_price != new_price:
                cur.execute("""
                    UPDATE listings
                    SET price = ?, currency = ?
                    WHERE listing_id = ?
                """, (new_price, data.get("currency"), listing_id))

                cur.execute("""
                    INSERT INTO price_history (listing_id, price, currency, seen_at)
                    VALUES (?,?,?,?)
                """, (listing_id, new_price, data.get("currency"), now))

        conn.commit()

    finally:
        conn.close()


def set_removed(listing_id: str):
    now = now_iso_minutes()
    conn = get_connection()
    cur = conn.cursor()

    cur.execute("""
        UPDATE listings
        SET status = 'removed',
            last_checked_at = ?
        WHERE listing_id = ?
    """, (now, listing_id))

    conn.commit()
    conn.close()


def update_listing_statuses(seen: dict, complete_sources: set, all_sources: list):
    """
    Compare the brand lists with the database.

    seen:             {listing_id: set of sources it was listed in}
    complete_sources: sources that were read to the end in this run
    all_sources:      every source used in this run

    - Listed: last_seen_at is updated. If it was marked removed, it is active again.
    - Not listed: the first time we only note missing_since, because a listing can
      slip between two pages while we read. If the next run doesn't find it either,
      it is marked removed.
    - A listing is only judged if every list it was seen in was read to the end.

    Returns a dict with the counts.
    """
    now = now_iso_minutes()
    counts = {"returned": 0, "missing": 0, "removed": 0}

    conn = get_connection()
    cur = conn.cursor()

    try:
        # Listings saved before listing_sources existed: assume today's lists
        without_source = cur.execute("""
            SELECT listing_id FROM listings
            WHERE listing_id NOT IN (SELECT listing_id FROM listing_sources)
        """).fetchall()
        cur.executemany(
            "INSERT OR IGNORE INTO listing_sources (listing_id, source) VALUES (?,?)",
            [(row[0], source) for row in without_source for source in all_sources],
        )
        cur.executemany(
            "INSERT OR IGNORE INTO listing_sources (listing_id, source) VALUES (?,?)",
            [(lid, source) for lid, sources in seen.items() for source in sources],
        )

        sources_by_id = {}
        for lid, source in cur.execute("SELECT listing_id, source FROM listing_sources"):
            sources_by_id.setdefault(lid, set()).add(source)

        rows = cur.execute("SELECT listing_id, status, missing_since FROM listings").fetchall()
        for lid, status, missing_since in rows:
            if lid in seen:
                if status == "removed":
                    counts["returned"] += 1
                cur.execute("""
                    UPDATE listings
                    SET status = 'active', last_seen_at = ?,
                        missing_since = NULL, removed_at = NULL
                    WHERE listing_id = ?
                """, (now, lid))
            elif status == "active" and sources_by_id[lid] <= complete_sources:
                if missing_since is None:
                    counts["missing"] += 1
                    cur.execute(
                        "UPDATE listings SET missing_since = ? WHERE listing_id = ?",
                        (now, lid),
                    )
                else:
                    counts["removed"] += 1
                    cur.execute("""
                        UPDATE listings
                        SET status = 'removed', removed_at = missing_since
                        WHERE listing_id = ?
                    """, (lid,))

        conn.commit()
    finally:
        conn.close()

    return counts


def get_recent_active_listings(hours: int = 24, limit: int = 500):
    cutoff = (datetime.now(ZoneInfo("Europe/Riga")) - timedelta(hours=hours)).strftime("%Y-%m-%d %H:%M")

    conn = get_connection()
    cur = conn.cursor()
    cur.execute("""
        SELECT listing_id, url
        FROM listings
        WHERE status = 'active'
          AND posted_at IS NOT NULL
          AND posted_at >= ?
        ORDER BY posted_at DESC
        LIMIT ?
    """, (cutoff, limit))

    rows = cur.fetchall()
    conn.close()
    return [{"listing_id": r[0], "url": r[1]} for r in rows]


def get_active_listings_to_refresh(limit: int = 500):
    conn = get_connection()
    cur = conn.cursor()
    cur.execute("""
        SELECT listing_id, url
        FROM listings
        WHERE status = 'active'
        ORDER BY
            CASE WHEN last_checked_at IS NULL THEN 0 ELSE 1 END,
            last_checked_at ASC
        LIMIT ?
    """, (limit,))

    rows = cur.fetchall()
    conn.close()
    return [{"listing_id": r[0], "url": r[1]} for r in rows]
