-- One row per counter; the site uses id = 'visitors'.
CREATE TABLE IF NOT EXISTS counter (
  id    TEXT PRIMARY KEY,
  count INTEGER NOT NULL DEFAULT 0
);

INSERT OR IGNORE INTO counter (id, count) VALUES ('visitors', 0);
