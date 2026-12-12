import sqlite3
from contextlib import closing, contextmanager


class Store:
    def __init__(self, path):
        self.path = path

    @contextmanager
    def connect(self):
        with closing(sqlite3.connect(self.path)) as connection, connection:
            connection.row_factory = sqlite3.Row
            yield connection

    def initialize(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("""
                CREATE TABLE IF NOT EXISTS messages (
                    id TEXT PRIMARY KEY,
                    sender TEXT NOT NULL,
                    body TEXT NOT NULL,
                    received_at INTEGER NOT NULL,
                    state TEXT NOT NULL DEFAULT 'queued',
                    draft TEXT,
                    reason TEXT,
                    sent_id TEXT
                )
            """)
            db.execute("CREATE INDEX IF NOT EXISTS message_sender ON messages (sender, received_at)")
            db.execute("CREATE INDEX IF NOT EXISTS message_state ON messages (state)")

    def recover(self):
        with self.connect() as db:
            db.execute("UPDATE messages SET state = 'queued' WHERE state = 'drafting'")
            db.execute("""
                UPDATE messages SET state = 'delivery_unknown',
                    reason = 'Interrupted during delivery. Check WhatsApp before taking further action.'
                WHERE state = 'sending'
            """)

    def enqueue(self, messages):
        with self.connect() as db:
            db.executemany("""
                INSERT INTO messages (id, sender, body, received_at) VALUES (?, ?, ?, ?)
                ON CONFLICT (id) DO NOTHING
            """, messages)

    def next_message(self):
        with self.connect() as db:
            row = db.execute("""
                UPDATE messages SET state = 'drafting'
                WHERE rowid = (SELECT rowid FROM messages WHERE state = 'queued' ORDER BY rowid LIMIT 1)
                RETURNING *
            """).fetchone()
            return dict(row) if row else None

    def history(self, sender, current_id):
        with self.connect() as db:
            rows = db.execute("""
                SELECT body, CASE WHEN state = 'sent' THEN draft END AS reply
                FROM messages WHERE sender = ?
                AND rowid < (SELECT rowid FROM messages WHERE id = ?)
                ORDER BY rowid DESC LIMIT 8
            """, (sender, current_id)).fetchall()
            return [dict(row) for row in reversed(rows)]

    def transition(self, message_id, expected, state, *, draft=None, reason=None, sent_id=None):
        with self.connect() as db:
            row = db.execute("""
                UPDATE messages
                SET state = ?, draft = COALESCE(?, draft), reason = ?, sent_id = ?
                WHERE id = ? AND state = ? RETURNING *
            """, (state, draft, reason, sent_id, message_id, expected)).fetchone()
            return dict(row) if row else None

    def inbox(self):
        with self.connect() as db:
            rows = db.execute("""
                SELECT id, sender, body, received_at, state, draft, reason, sent_id
                FROM messages WHERE state IN ('review', 'delivery_unknown')
                ORDER BY rowid DESC LIMIT 100
            """).fetchall()
            return [dict(row) for row in rows]
