"""SQLite / Turso Cloud layer for Nha khoa NiBi - BS. Thắng."""
import contextlib
import json
import os
import sqlite3

try:
    import libsql_client
except ImportError:
    libsql_client = None

from .security import hash_secret
from .textutil import strip_accents

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DB_PATH = os.environ.get("NIBI_DB") or os.path.join(BASE_DIR, "data", "nibi.db")

# Load Turso Cloud DB credentials from env or local turso_config.json
def _get_turso_config():
    url = os.environ.get("TURSO_DATABASE_URL", "").strip()
    token = os.environ.get("TURSO_AUTH_TOKEN", "").strip()
    if not url or not token:
        cfg_file = os.path.join(BASE_DIR, "turso_config.json")
        if os.path.exists(cfg_file):
            try:
                with open(cfg_file, "r", encoding="utf-8") as f:
                    data = json.load(f)
                    url = url or data.get("TURSO_DATABASE_URL", "").strip()
                    token = token or data.get("TURSO_AUTH_TOKEN", "").strip()
            except Exception:
                pass
    return url, token

TURSO_URL, TURSO_TOKEN = _get_turso_config()

BRANCHES = ["Ninh Vân"]
CATEGORIES = ["Tổng quát", "Nhổ răng", "Điều trị tủy", "Răng giả", "Chỉnh nha", "Implant"]
METHODS = ["Tiền mặt", "Chuyển khoản"]
APPT_KINDS = ["hen_kham", "tai_kham"]
APPT_STATUSES = ["Chờ đến", "Đã đến", "Lỡ hẹn", "Hủy"]
SUPPLY_CATEGORIES = ["Vật liệu tiêu hao", "Thuốc & Tê", "Trám răng & Điều trị", "Chỉnh nha", "Răng giả & Labo", "Dụng cụ & Khác"]
SUPPLY_UNITS = ["Hộp", "Ống", "Tuýp", "Lọ", "Gói", "Chiếc", "Bộ", "Cuộn", "Cái"]

DEFAULT_ADMIN_PASSWORD = "123456"
DEFAULT_EDIT_PIN = "0000"

SCHEMA = """
CREATE TABLE IF NOT EXISTS users(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    username TEXT NOT NULL UNIQUE COLLATE NOCASE,
    password_hash TEXT NOT NULL,
    full_name TEXT NOT NULL,
    role TEXT NOT NULL CHECK(role IN ('admin','staff')),
    active INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL DEFAULT (datetime('now','localtime'))
);
CREATE TABLE IF NOT EXISTS sessions(
    token_hash TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    created_at TEXT NOT NULL DEFAULT (datetime('now','localtime')),
    expires_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT NOT NULL);

CREATE TABLE IF NOT EXISTS patients(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code TEXT UNIQUE,
    name TEXT NOT NULL,
    search_text TEXT NOT NULL DEFAULT '',
    phone TEXT NOT NULL DEFAULT '',
    phone_note TEXT NOT NULL DEFAULT '',
    yob INTEGER,
    address TEXT NOT NULL DEFAULT '',
    branch TEXT NOT NULL DEFAULT 'Ninh Vân',
    medical_history TEXT NOT NULL DEFAULT '',
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT (datetime('now','localtime')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now','localtime'))
);
CREATE INDEX IF NOT EXISTS ix_patients_branch ON patients(branch);
CREATE INDEX IF NOT EXISTS ix_patients_phone ON patients(phone);
CREATE INDEX IF NOT EXISTS ix_sessions_expires ON sessions(expires_at);
CREATE INDEX IF NOT EXISTS ix_sessions_user ON sessions(user_id);

CREATE TABLE IF NOT EXISTS treatments(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    patient_id INTEGER NOT NULL REFERENCES patients(id) ON DELETE CASCADE,
    visit_date TEXT,                         -- ISO yyyy-mm-dd, NULL for undated legacy rows
    branch TEXT NOT NULL,
    category TEXT NOT NULL,
    dentist TEXT NOT NULL DEFAULT '',
    procedure TEXT NOT NULL,
    tooth TEXT NOT NULL DEFAULT '',
    cost INTEGER NOT NULL DEFAULT 0,         -- VND
    notes TEXT NOT NULL DEFAULT '',
    source TEXT NOT NULL DEFAULT 'app',
    created_by TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT (datetime('now','localtime')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now','localtime'))
);
CREATE INDEX IF NOT EXISTS ix_treat_patient ON treatments(patient_id);
CREATE INDEX IF NOT EXISTS ix_treat_date ON treatments(visit_date);
CREATE INDEX IF NOT EXISTS ix_treat_patient_date ON treatments(patient_id, visit_date);

CREATE TABLE IF NOT EXISTS payments(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    treatment_id INTEGER NOT NULL REFERENCES treatments(id) ON DELETE CASCADE,
    patient_id INTEGER NOT NULL REFERENCES patients(id) ON DELETE CASCADE,
    amount INTEGER NOT NULL CHECK(amount > 0),   -- VND
    method TEXT NOT NULL DEFAULT '',
    paid_on TEXT,                                -- ISO date, NULL for undated legacy rows
    note TEXT NOT NULL DEFAULT '',
    created_by TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT (datetime('now','localtime'))
);
CREATE INDEX IF NOT EXISTS ix_pay_treat ON payments(treatment_id);
CREATE INDEX IF NOT EXISTS ix_pay_patient ON payments(patient_id);
CREATE INDEX IF NOT EXISTS ix_pay_date ON payments(paid_on);

CREATE TABLE IF NOT EXISTS appointments(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    patient_id INTEGER NOT NULL REFERENCES patients(id) ON DELETE CASCADE,
    kind TEXT NOT NULL CHECK(kind IN ('hen_kham','tai_kham')),
    appt_date TEXT NOT NULL,
    appt_time TEXT NOT NULL DEFAULT '',
    branch TEXT NOT NULL,
    reason TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'Chờ đến',
    created_at TEXT NOT NULL DEFAULT (datetime('now','localtime'))
);
CREATE INDEX IF NOT EXISTS ix_appt_date ON appointments(appt_date);
CREATE INDEX IF NOT EXISTS ix_appt_patient ON appointments(patient_id);
CREATE INDEX IF NOT EXISTS ix_appt_date_status ON appointments(appt_date, status);

CREATE TABLE IF NOT EXISTS audit_logs(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    at TEXT NOT NULL DEFAULT (datetime('now','localtime')),
    username TEXT NOT NULL DEFAULT '',
    full_name TEXT NOT NULL DEFAULT '',
    action TEXT NOT NULL,
    entity TEXT NOT NULL DEFAULT '',
    entity_id INTEGER,
    patient_id INTEGER,
    patient_name TEXT NOT NULL DEFAULT '',
    summary TEXT NOT NULL DEFAULT '',
    changes TEXT NOT NULL DEFAULT '[]',
    is_read INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS ix_audit_at ON audit_logs(at);
CREATE INDEX IF NOT EXISTS ix_audit_unread ON audit_logs(is_read, action);

CREATE TABLE IF NOT EXISTS supplies(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code TEXT UNIQUE,
    name TEXT NOT NULL,
    category TEXT NOT NULL DEFAULT 'Vật liệu tiêu hao',
    unit TEXT NOT NULL DEFAULT 'Chiếc',
    quantity INTEGER NOT NULL DEFAULT 0,
    min_threshold INTEGER NOT NULL DEFAULT 5,
    expiry_date TEXT,
    unit_price INTEGER NOT NULL DEFAULT 0,
    supplier TEXT NOT NULL DEFAULT '',
    branch TEXT NOT NULL DEFAULT 'Ninh Vân',
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT (datetime('now','localtime')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now','localtime'))
);
CREATE INDEX IF NOT EXISTS ix_supplies_exp ON supplies(expiry_date);
CREATE INDEX IF NOT EXISTS ix_supplies_branch ON supplies(branch);

CREATE TABLE IF NOT EXISTS supply_transactions(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    supply_id INTEGER NOT NULL REFERENCES supplies(id) ON DELETE CASCADE,
    supply_name TEXT NOT NULL DEFAULT '',
    action TEXT NOT NULL,
    delta INTEGER NOT NULL,
    quantity_before INTEGER NOT NULL DEFAULT 0,
    quantity_after INTEGER NOT NULL DEFAULT 0,
    reason TEXT NOT NULL DEFAULT '',
    created_by TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT (datetime('now','localtime'))
);
CREATE INDEX IF NOT EXISTS ix_sup_trans_sup ON supply_transactions(supply_id);
CREATE INDEX IF NOT EXISTS ix_sup_trans_date ON supply_transactions(created_at);

CREATE TABLE IF NOT EXISTS ai_voice_corrections(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    field TEXT NOT NULL,
    wrong_text TEXT NOT NULL,
    correct_text TEXT NOT NULL,
    hit_count INTEGER NOT NULL DEFAULT 1,
    updated_at TEXT NOT NULL DEFAULT (datetime('now','localtime')),
    UNIQUE(field, wrong_text)
);
CREATE INDEX IF NOT EXISTS ix_ai_vc_hits ON ai_voice_corrections(hit_count DESC, updated_at DESC);

CREATE TABLE IF NOT EXISTS ai_voice_examples(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    spoken_text TEXT NOT NULL,
    ai_json TEXT NOT NULL DEFAULT '{}',
    final_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL DEFAULT (datetime('now','localtime'))
);
"""


class TursoRow(dict):
    def __init__(self, cols, vals):
        super().__init__(zip(cols, vals))
        self._vals = tuple(vals)
        self._cols = tuple(cols)

    def __getitem__(self, k):
        if isinstance(k, int):
            return self._vals[k]
        return super().__getitem__(k)

    def keys(self):
        return self._cols


class TursoCursor:
    def __init__(self, result_set):
        self._res = result_set
        self._rows = [TursoRow(result_set.columns, row) for row in result_set.rows] if result_set else []
        self._idx = 0
        self.lastrowid = getattr(result_set, "last_insert_rowid", None)
        self.rowcount = getattr(result_set, "rows_affected", 0)

    def fetchone(self):
        if self._idx < len(self._rows):
            r = self._rows[self._idx]
            self._idx += 1
            return r
        return None

    def fetchall(self):
        r = self._rows[self._idx :]
        self._idx = len(self._rows)
        return r

    def __iter__(self):
        return iter(self._rows)


def _reset_turso_client():
    global _turso_client
    old = _turso_client
    _turso_client = None
    if old is not None:
        try:
            old.close()
        except Exception:
            pass
    return get_turso_client()


def _is_transient_turso_error(exc: Exception) -> bool:
    name = type(exc).__name__.lower()
    msg = str(exc).lower()
    if any(k in name for k in ("clientoserror", "serverdisconnected", "connection", "timeout", "oserror")):
        return True
    return any(k in msg for k in ("1236", "connection", "closed", "aborted", "reset by peer", "timed out", "eof"))


class TursoConnection:
    def __init__(self, client):
        self._client = client

    def _call(self, fn):
        try:
            return fn(self._client)
        except Exception as exc:
            if not _is_transient_turso_error(exc):
                raise
            self._client = _reset_turso_client()
            return fn(self._client)

    def execute(self, sql, params=None):
        if params is None:
            res = self._call(lambda c: c.execute(sql))
        else:
            p_list = list(params)
            res = self._call(lambda c: c.execute(sql, p_list))
        return TursoCursor(res)

    def executemany(self, sql, seq_of_params):
        stmts = [libsql_client.Statement(sql, list(p)) for p in seq_of_params]
        res_list = self._call(lambda c: c.batch(stmts))
        return TursoCursor(res_list[-1] if res_list else None)

    def executescript(self, script):
        stmts = [s.strip() for s in script.split(";") if s.strip()]
        if stmts:
            self._call(lambda c: c.batch(stmts))

    def execute_batch(self, statements):
        """Execute a list of (sql, params) atomically in one Turso batch transaction."""
        if not statements:
            return []
        stmts = [
            libsql_client.Statement(sql, list(params) if params is not None else [])
            for sql, params in statements
        ]
        res_list = self._call(lambda c: c.batch(stmts))
        return [TursoCursor(r) for r in res_list]

    def commit(self):
        pass

    def rollback(self):
        pass

    def close(self):
        pass


def run_atomic_batch(conn, statements):
    """Run (sql, params) statements atomically on both Turso (HTTP batch) and SQLite (transaction)."""
    if not statements:
        return []
    if hasattr(conn, "execute_batch"):
        return conn.execute_batch(statements)
    cursors = []
    for sql, params in statements:
        cursors.append(conn.execute(sql, params or ()))
    return cursors


_turso_client = None


def get_turso_client():
    global _turso_client
    if _turso_client is None:
        url, token = _get_turso_config()
        _turso_client = libsql_client.create_client_sync(url, auth_token=token)
    return _turso_client


def is_turso():
    # Never use Turso during test suite runs (where NIBI_DB is set to a temporary test file)
    if os.environ.get("NIBI_DB"):
        return False
    url, token = _get_turso_config()
    return bool(url and token and libsql_client)


def connect():
    if is_turso():
        return TursoConnection(get_turso_client())
    conn = sqlite3.connect(DB_PATH, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


@contextlib.contextmanager
def db():
    """One connection per request; commit on success, rollback on error."""
    conn = connect()
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def patient_search_text(name, phone, phone_note, address, code) -> str:
    return strip_accents(" ".join(x or "" for x in (name, phone, phone_note, address, code)))


def init_db() -> None:
    if is_turso():
        conn = connect()
        try:
            conn.executescript(SCHEMA)
            if not conn.execute("SELECT 1 FROM users LIMIT 1").fetchone():
                conn.execute(
                    "INSERT INTO users(username,password_hash,full_name,role) VALUES(?,?,?,'admin')",
                    ("admin", hash_secret(DEFAULT_ADMIN_PASSWORD), "BS. Thắng (Quản trị)"),
                )
            if not conn.execute("SELECT 1 FROM settings WHERE key='edit_pin_hash'").fetchone():
                conn.execute(
                    "INSERT INTO settings(key,value) VALUES('edit_pin_hash',?)",
                    (hash_secret(DEFAULT_EDIT_PIN),),
                )
        finally:
            conn.close()
        return

    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
    conn = connect()
    try:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.executescript(SCHEMA)
        if not conn.execute("SELECT 1 FROM users LIMIT 1").fetchone():
            conn.execute(
                "INSERT INTO users(username,password_hash,full_name,role) VALUES(?,?,?,'admin')",
                ("admin", hash_secret(DEFAULT_ADMIN_PASSWORD), "BS. Thắng (Quản trị)"),
            )
        if not conn.execute("SELECT 1 FROM settings WHERE key='edit_pin_hash'").fetchone():
            conn.execute(
                "INSERT INTO settings(key,value) VALUES('edit_pin_hash',?)",
                (hash_secret(DEFAULT_EDIT_PIN),),
            )
        conn.commit()
    finally:
        conn.close()
