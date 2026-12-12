"""Local history and alerts."""
from calendar import monthrange
from datetime import datetime
import sqlite3

DAY = 24 * 60 * 60
RETENTION = 90 * DAY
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
        """)

    def purge(self, now):
        cutoff = now - RETENTION
        with self.db:
            self.db.execute("DELETE FROM traffic WHERE time < ?", (cutoff,))
            self.db.execute("DELETE FROM alerts WHERE time < ?", (cutoff,))
            self.db.execute("DELETE FROM destinations WHERE time < ?", (cutoff,))

    def ingest(self, now, total, traffic, applications, *, link_ok, attributed, destinations=()):
        with self.db:
            self.db.execute("DELETE FROM recent WHERE time < ?", (now - 360,))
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
            budget = self.budget(now)
            if link_ok and budget["limit"] and budget["used"] >= budget["limit"]:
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

    def graph(self, start, end, width, app=TOTAL, recent=None):
        live = end - start <= 300 if recent is None else recent
        table, seconds = ("recent", 1) if live else ("traffic", 60)
        width = max(width, seconds)
        if not live:
            start -= start % 60
        rows = self.db.execute(f"""
            SELECT (time - ?) / ? AS bucket, SUM(rx), SUM(tx), COUNT(*) * ?
            FROM {table}
            WHERE time BETWEEN ? AND ? AND app = ?
            GROUP BY bucket ORDER BY bucket
        """, (start, width, seconds, start, end, app))
        return [[start + bucket * width, rx, tx, samples] for bucket, rx, tx, samples in rows]

    def destinations(self, start, end, app=TOTAL, live=False):
        start -= start % 60
        minimum_seen = end - 30 if live else start
        return self.db.execute("""
            SELECT address, port, protocol, SUM(rx), SUM(tx)
            FROM destinations
            WHERE time BETWEEN ? AND ? AND seen >= ? AND (? = '' OR app = ?)
            GROUP BY address, port, protocol
        """, (start, end, minimum_seen, app, app))

    def destination_totals(self, start, end, app=TOTAL):
        return self.db.execute("""
            SELECT address, SUM(rx), SUM(tx)
            FROM destinations
            WHERE time BETWEEN ? AND ? AND (? = '' OR app = ?)
            GROUP BY address
        """, (start - start % 60, end, app, app))
