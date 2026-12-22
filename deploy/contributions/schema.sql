-- Applied once with `wrangler d1 execute <database> --remote --file schema.sql`; safe to run again.
CREATE TABLE IF NOT EXISTS items (
  seq         INTEGER PRIMARY KEY AUTOINCREMENT,  -- never reused, so the export cursor cannot miss a later item
  id          TEXT NOT NULL UNIQUE,
  contributor TEXT NOT NULL,                      -- SHA-256 of the contributor value, never the value itself
  received    TEXT NOT NULL,                      -- ISO 8601, UTC
  size        INTEGER NOT NULL,                   -- bytes, for the total cap
  body        TEXT NOT NULL                       -- the validated item as JSON
);
CREATE INDEX IF NOT EXISTS items_contributor ON items (contributor);
CREATE INDEX IF NOT EXISTS items_received ON items (received);

-- one row per UTC day (the daily cap) plus the row 'total' (bytes stored now)
CREATE TABLE IF NOT EXISTS quota (k TEXT PRIMARY KEY, n INTEGER NOT NULL DEFAULT 0, bytes INTEGER NOT NULL DEFAULT 0);
INSERT OR IGNORE INTO quota (k) VALUES ('total');
