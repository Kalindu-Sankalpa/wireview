"""Local history and alerts."""
from calendar import monthrange
from datetime import datetime
import sqlite3

from .ranges import RETENTION
TOTAL = ""
UNATTRIBUTED = "?"


def period_start(timestamp, reset_day):
    current = datetime.fromtimestamp(timestamp)
    year, month = current.year, current.month
    day = min(reset_day, monthrange(year, month)[1])
    if current.day < day:
        if month == 1:
            year, month = year - 1, 12
        else:
            month -= 1
        day = min(reset_day, monthrange(year, month)[1])
    return int(datetime(year, month, day).timestamp())


class History:
    def __init__(self, path):
        self.db = sqlite3.connect(path)
        self.db.row_factory = sqlite3.Row
        self.db.create_function("casefold", 1, str.casefold, deterministic=True)
        self.db.executescript("""
            PRAGMA journal_mode=WAL;
            CREATE TABLE IF NOT EXISTS traffic (
                time INTEGER NOT NULL, app TEXT NOT NULL,
                rx INTEGER NOT NULL, tx INTEGER NOT NULL,
                PRIMARY KEY (time, app)
            ) WITHOUT ROWID;
            CREATE TABLE IF NOT EXISTS recent (
                time INTEGER NOT NULL, app TEXT NOT NULL,
                rx INTEGER NOT NULL, tx INTEGER NOT NULL,
                PRIMARY KEY (time, app)
            ) WITHOUT ROWID;
            CREATE INDEX IF NOT EXISTS traffic_app_time ON traffic(app, time);
            CREATE INDEX IF NOT EXISTS recent_app_time ON recent(app, time);
            CREATE TABLE IF NOT EXISTS sample_coverage (
                time INTEGER PRIMARY KEY, links REAL NOT NULL, apps REAL NOT NULL
            );
            CREATE TABLE IF NOT EXISTS recent_destinations (
                time INTEGER NOT NULL, app TEXT NOT NULL, address TEXT NOT NULL,
                port INTEGER NOT NULL, protocol INTEGER NOT NULL,
                rx INTEGER NOT NULL, tx INTEGER NOT NULL,
                PRIMARY KEY (time, app, address, port, protocol)
            ) WITHOUT ROWID;
            CREATE TABLE IF NOT EXISTS destinations (
                time INTEGER NOT NULL, app TEXT NOT NULL, address TEXT NOT NULL,
                port INTEGER NOT NULL, protocol INTEGER NOT NULL,
                rx INTEGER NOT NULL, tx INTEGER NOT NULL, seen INTEGER NOT NULL,
                PRIMARY KEY (time, app, address, port, protocol)
            ) WITHOUT ROWID;
            CREATE TABLE IF NOT EXISTS applications (
                app TEXT PRIMARY KEY, name TEXT NOT NULL, path TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS rules (app TEXT PRIMARY KEY);
            CREATE TABLE IF NOT EXISTS alerts (
                id INTEGER PRIMARY KEY AUTOINCREMENT, time INTEGER NOT NULL,
                kind TEXT NOT NULL, title TEXT NOT NULL, body TEXT NOT NULL,
                event TEXT UNIQUE
            );
            CREATE TABLE IF NOT EXISTS settings (
                id INTEGER PRIMARY KEY CHECK (id = 1), bytes INTEGER, reset INTEGER
            );
            INSERT OR IGNORE INTO settings VALUES (1, 0, 1);
            CREATE TABLE IF NOT EXISTS notification_settings (
                kind TEXT PRIMARY KEY,
                enabled INTEGER NOT NULL,
                resume_after INTEGER NOT NULL DEFAULT 0
            ) WITHOUT ROWID;
            INSERT OR IGNORE INTO notification_settings (kind, enabled)
                VALUES ('desktop', 1), ('app', 1), ('limit', 1);
        """)

    def purge(self, now):
        cutoff = now - RETENTION
        with self.db:
            self.db.execute("DELETE FROM traffic WHERE time < ?", (cutoff,))
            self.db.execute("DELETE FROM alerts WHERE time < ?", (cutoff,))
            self.db.execute("DELETE FROM destinations WHERE time < ?", (cutoff,))

    def ingest(self, now, total, traffic, applications, *, link_ok, attributed,
               destinations=(), elapsed=None):
        with self.db:
            for table in ("recent", "recent_destinations", "sample_coverage"):
                self.db.execute(f"DELETE FROM {table} WHERE time < ?", (now - 360,))
            if elapsed is not None:
                self.db.execute("""
                    INSERT INTO sample_coverage VALUES (?, ?, ?)
                    ON CONFLICT(time) DO UPDATE SET links = links + excluded.links,
                                                    apps = apps + excluded.apps
                """, (now, elapsed if link_ok else 0, elapsed if attributed else 0))
            for app, (name, path) in applications.items():
                added = self.db.execute(
                    "INSERT OR IGNORE INTO applications VALUES (?, ?, ?)", (app, name, path))
                if added.rowcount:
                    self.alert(now, "app", "New network application", name)
            if link_ok:
                self.add_traffic(now, TOTAL, total)
            if attributed:
                self.add_traffic(now, UNATTRIBUTED, traffic.get(UNATTRIBUTED, (0, 0)))
                for app, data in traffic.items():
                    if app != UNATTRIBUTED:
                        self.add_traffic(now, app, data)
                self.db.executemany("""
                    INSERT INTO destinations VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(time, app, address, port, protocol)
                        DO UPDATE SET rx = rx + excluded.rx, tx = tx + excluded.tx,
                                      seen = MAX(seen, excluded.seen)
                """, ((now - now % 60, *row, now) for row in destinations))
                self.db.executemany("""
                    INSERT INTO recent_destinations VALUES (?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(time, app, address, port, protocol)
                        DO UPDATE SET rx = rx + excluded.rx, tx = tx + excluded.tx
                """, ((now, *row) for row in destinations))
            if link_ok and self.db.execute("SELECT bytes FROM settings WHERE id = 1").fetchone()[0]:
                budget = self.budget(now)
                if budget["used"] >= budget["limit"]:
                    self.alert(now, "limit", "Monthly network limit reached",
                               "Uploads and downloads reached your monthly allowance.",
                               f'{budget["start"]}:{budget["limit"]}')

    def add_traffic(self, now, app, data):
        self.db.execute("""
            INSERT INTO traffic VALUES (?, ?, ?, ?)
            ON CONFLICT(time, app) DO UPDATE SET rx = rx + excluded.rx, tx = tx + excluded.tx
        """, (now - now % 60, app, *data))
        self.db.execute("""
            INSERT INTO recent VALUES (?, ?, ?, ?)
            ON CONFLICT(time, app) DO UPDATE SET rx = rx + excluded.rx, tx = tx + excluded.tx
        """, (now, app, *data))

    def alert(self, now, kind, title, body, event=None):
        self.db.execute("INSERT OR IGNORE INTO alerts(time, kind, title, body, event) VALUES (?, ?, ?, ?, ?)",
                        (now, kind, title, body, event))

    def alerts(self, after=None):
        if after is None:
            result = self.db.execute("SELECT * FROM alerts ORDER BY id DESC LIMIT 200")
        else:
            result = self.db.execute("SELECT * FROM alerts WHERE id > ? ORDER BY id LIMIT 100",
                                     (after,))
        return [dict(row) for row in result]

    def desktop_alerts(self, after):
        return [dict(row) for row in self.db.execute("""
            SELECT alerts.* FROM alerts
            JOIN notification_settings AS category ON category.kind = alerts.kind
            JOIN notification_settings AS desktop ON desktop.kind = 'desktop'
            WHERE alerts.kind IN ('app', 'limit') AND alerts.id > ?
              AND desktop.enabled AND alerts.id > desktop.resume_after
              AND category.enabled AND alerts.id > category.resume_after
            ORDER BY alerts.id LIMIT 100
        """, (after,))]

    def notification_preferences(self):
        return {kind: bool(enabled) for kind, enabled in self.db.execute(
            "SELECT kind, enabled FROM notification_settings")}

    def set_notification(self, kind, enabled):
        with self.db:
            self.db.execute("""
                UPDATE notification_settings SET enabled = ?,
                    resume_after = CASE WHEN ? AND NOT enabled
                        THEN COALESCE((SELECT MAX(id) FROM alerts), 0) ELSE resume_after END
                WHERE kind = ?
            """, (enabled, enabled, kind))

    def activity(self, kind="", search="", before=None, limit=100):
        rows = self.db.execute("""
            SELECT * FROM alerts
            WHERE (? = '' OR kind = ?)
              AND instr(casefold(title || ' ' || body || ' ' || kind), casefold(?)) > 0
              AND (? IS NULL OR id < ?)
            ORDER BY id DESC LIMIT ?
        """, (kind, kind, search, before, before, limit + 1)).fetchall()
        return {"alerts": [dict(row) for row in rows[:limit]],
                "next": rows[limit - 1]["id"] if len(rows) > limit else None}

    def budget(self, now):
        limit, reset = self.db.execute("SELECT bytes, reset FROM settings").fetchone()
        start = period_start(now, reset)
        used, = self.db.execute("""
            SELECT COALESCE(SUM(rx + tx), 0) FROM traffic
            WHERE time >= ? AND time <= ? AND app = ''
        """, (start, now)).fetchone()
        return {"limit": limit, "reset": reset, "used": used, "start": start}

    def set_budget(self, limit, reset):
        with self.db:
            self.db.execute("UPDATE settings SET bytes = ?, reset = ? WHERE id = 1", (limit, reset))

    def rules(self):
        return {row[0] for row in self.db.execute("SELECT app FROM rules")}

    def set_rule(self, app, blocked, event=None):
        with self.db:
            if blocked:
                self.db.execute("INSERT OR IGNORE INTO rules VALUES (?)", (app,))
            else:
                self.db.execute("DELETE FROM rules WHERE app = ?", (app,))
            if event:
                now, name = event
                self.alert(now, "firewall", "Application blocked" if blocked else "Application unblocked", name)

    def app_path(self, app):
        row = self.db.execute("SELECT path FROM applications WHERE app = ?", (app,)).fetchone()
        return row[0] if row else None

    def usage(self, start, end, live=False):
        table = "recent" if live else "traffic"
        if not live:
            start -= start % 60
        records = self.db.execute(f"""
            SELECT a.app AS id, a.name, a.path,
                   COALESCE(SUM(t.rx), 0) AS rx, COALESCE(SUM(t.tx), 0) AS tx
            FROM applications AS a
            LEFT JOIN {table} AS t ON t.app = a.app AND t.time BETWEEN ? AND ?
            GROUP BY a.app
            ORDER BY COALESCE(SUM(t.rx + t.tx), 0) DESC, a.name
        """, (start, end))
        rows = [dict(row) for row in records]
        rx, tx = self.db.execute(f"""
            SELECT COALESCE(SUM(rx), 0), COALESCE(SUM(tx), 0) FROM {table}
            WHERE time BETWEEN ? AND ? AND app = '?'
        """, (start, end)).fetchone()
        if rx or tx:
            rows.append({"id": UNATTRIBUTED, "name": "Unattributed", "path": "", "rx": rx, "tx": tx})
        return rows

    def graph(self, start, end, width, app=TOTAL, recent=None, *, include_bounds=False):
        """Read graph buckets, with optional recorded bounds for minute aggregates."""
        live = end - start <= 300 if recent is None else recent
        table, seconds = ("recent", 1) if live else ("traffic", 60)
        width = max(width, seconds)
        if not live:
            start -= start % 60
        origin = start - start % width
        rows = self.db.execute(f"""
            SELECT (time - ?) / ? AS bucket, SUM(rx), SUM(tx), COUNT(*) * ?, MIN(time), MAX(time)
            FROM {table}
            WHERE time BETWEEN ? AND ? AND app = ?
            GROUP BY bucket ORDER BY bucket
        """, (origin, width, seconds, start, end, app))
        buckets, bounds = {}, []
        for bucket, rx, tx, samples, first, last in rows:
            buckets[bucket] = [rx, tx, samples]
            if include_bounds:
                bounds.append([first, min(last + seconds, end + 1)])
        if live:
            duration_column = "links" if app == TOTAL else "apps"
            ticks = self.db.execute(f"""
                SELECT (time - ?) / ?, SUM({duration_column})
                FROM sample_coverage WHERE time BETWEEN ? AND ?
                GROUP BY 1 HAVING SUM({duration_column}) > 0
            """, (origin, width, start, end))
            for bucket, seconds in ticks:
                buckets.setdefault(bucket, [0, 0, 0])[2] = seconds
        graph = [[origin + bucket * width, *buckets[bucket]] for bucket in sorted(buckets)]
        return (graph, bounds) if include_bounds else graph

    def graph_gaps(self, start, end, app=TOTAL):
        column = "links" if app == TOTAL else "apps"
        return [row[0] for row in self.db.execute(f"""
            SELECT time FROM sample_coverage
            WHERE time BETWEEN ? AND ? AND {column} = 0
        """, (start, end))]

    def destinations(self, start, end, app=TOTAL, live=False, recent=False):
        table = "recent_destinations" if recent or live else "destinations"
        if live:
            start = max(start, end - 30)
        elif not recent:
            start -= start % 60
        return self.db.execute(f"""
            SELECT address, port, protocol, SUM(rx), SUM(tx)
            FROM {table}
            WHERE time BETWEEN ? AND ? AND (? = '' OR app = ?)
            GROUP BY address, port, protocol
        """, (start, end, app, app))

    def destination_totals(self, start, end, app=TOTAL, recent=False):
        table = "recent_destinations" if recent else "destinations"
        if not recent:
            start -= start % 60
        return self.db.execute(f"""
            SELECT address, SUM(rx), SUM(tx)
            FROM {table}
            WHERE time BETWEEN ? AND ? AND (? = '' OR app = ?)
            GROUP BY address
        """, (start, end, app, app))
