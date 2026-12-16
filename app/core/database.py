import sqlite3
from app.config import DB_PATH, ensure_client_directories

SCHEMA_SQL = """
PRAGMA foreign_keys = ON;
PRAGMA journal_mode = WAL;

-- 1. CLIENTS (Agent Sales)
CREATE TABLE IF NOT EXISTS clients (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code TEXT UNIQUE NOT NULL,
    company_name TEXT NOT NULL,
    contact_name TEXT,
    phone TEXT,
    zalo_id TEXT,
    email TEXT,
    address TEXT,
    currency_pref TEXT DEFAULT 'VND',
    notes TEXT,
    created_at TEXT DEFAULT (datetime('now', 'localtime')),
    updated_at TEXT DEFAULT (datetime('now', 'localtime')),
    deleted_at TEXT DEFAULT NULL
);

-- 2. PRODUITS TEXTILES (Agent Sales & Textile)
CREATE TABLE IF NOT EXISTS products (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    sku TEXT UNIQUE NOT NULL,
    name_vi TEXT NOT NULL,
    fabric_type TEXT,
    yarn_count TEXT,
    gsm INTEGER,
    width_cm INTEGER,
    color_code TEXT,
    unit TEXT DEFAULT 'kg',
    unit_price_vnd REAL NOT NULL,
    unit_price_usd REAL,
    min_order_qty REAL DEFAULT 0,
    created_at TEXT DEFAULT (datetime('now', 'localtime')),
    updated_at TEXT DEFAULT (datetime('now', 'localtime')),
    deleted_at TEXT DEFAULT NULL
);

-- 3. DEVIS (Agent Sales)
CREATE TABLE IF NOT EXISTS quotes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    quote_number TEXT UNIQUE NOT NULL,
    client_id INTEGER NOT NULL REFERENCES clients(id),
    status TEXT DEFAULT 'DRAFT',
    total_vnd REAL DEFAULT 0,
    total_usd REAL DEFAULT 0,
    exchange_rate REAL DEFAULT 25000,
    valid_until TEXT,
    notes TEXT,
    created_at TEXT DEFAULT (datetime('now', 'localtime')),
    deleted_at TEXT DEFAULT NULL
);

-- 4. LIGNES DE DEVIS
CREATE TABLE IF NOT EXISTS quote_items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    quote_id INTEGER NOT NULL REFERENCES quotes(id),
    product_id INTEGER NOT NULL REFERENCES products(id),
    quantity REAL NOT NULL,
    unit_price_vnd REAL NOT NULL,
    subtotal_vnd REAL NOT NULL
);

-- 5. COMMANDES (Agent Sales & Production)
CREATE TABLE IF NOT EXISTS orders (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    order_number TEXT UNIQUE NOT NULL,
    client_id INTEGER NOT NULL REFERENCES clients(id),
    quote_id INTEGER REFERENCES quotes(id),
    order_date TEXT DEFAULT (date('now', 'localtime')),
    due_date TEXT NOT NULL,
    status TEXT DEFAULT 'PENDING',
    total_vnd REAL NOT NULL,
    notes TEXT,
    created_at TEXT DEFAULT (datetime('now', 'localtime')),
    deleted_at TEXT DEFAULT NULL
);

-- 6. PRODUCTION PAR ÉTAPE (Agent Production)
CREATE TABLE IF NOT EXISTS production_batches (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    batch_code TEXT UNIQUE NOT NULL,
    order_id INTEGER NOT NULL REFERENCES orders(id),
    product_id INTEGER NOT NULL REFERENCES products(id),
    stage TEXT NOT NULL CHECK(stage IN ('SOI', 'DET_KIM', 'NHUOM', 'HOAN_TAT', 'DONG_GOI')),
    workshop_name TEXT,
    machine_code TEXT,
    target_qty REAL NOT NULL,
    completed_qty REAL DEFAULT 0,
    planned_end_date TEXT NOT NULL,
    actual_end_date TEXT,
    delay_days INTEGER DEFAULT 0,
    status TEXT DEFAULT 'IN_PROGRESS',
    updated_at TEXT DEFAULT (datetime('now', 'localtime')),
    deleted_at TEXT DEFAULT NULL
);

-- 7. QUALITÉ / KCS (Agent Production & Textile)
CREATE TABLE IF NOT EXISTS quality_checks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    batch_id INTEGER NOT NULL REFERENCES production_batches(id),
    inspector_name TEXT,
    check_date TEXT DEFAULT (datetime('now', 'localtime')),
    standard_ref TEXT,
    defect_type TEXT,
    defect_rate_pct REAL DEFAULT 0,
    points_per_100_yd REAL,
    result TEXT NOT NULL CHECK(result IN ('PASS', 'REWORK', 'FAIL')),
    notes TEXT,
    deleted_at TEXT DEFAULT NULL
);

-- 8. HABITUDES & RÈGLES APPRISES
CREATE TABLE IF NOT EXISTS habits_rules (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    agent_scope TEXT NOT NULL,
    rule_key TEXT NOT NULL,
    rule_summary_vi TEXT NOT NULL,
    rule_value TEXT NOT NULL,
    status TEXT DEFAULT 'ACTIVE' CHECK(status IN ('ACTIVE', 'REVERTED')),
    created_at TEXT DEFAULT (datetime('now', 'localtime')),
    reverted_at TEXT DEFAULT NULL
);

-- 9. TEMPLATES ZALO
CREATE TABLE IF NOT EXISTS zalo_templates (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    template_code TEXT UNIQUE NOT NULL,
    title_vi TEXT NOT NULL,
    target_group TEXT NOT NULL,
    body_template TEXT NOT NULL,
    variables_json TEXT NOT NULL,
    is_active INTEGER DEFAULT 1
);

-- 10. HISTORIQUE ENVOIS ZALO
CREATE TABLE IF NOT EXISTS zalo_send_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    template_code TEXT NOT NULL,
    target_group TEXT NOT NULL,
    rendered_message TEXT NOT NULL,
    confirmed_by_user INTEGER NOT NULL DEFAULT 1,
    sent_at TEXT DEFAULT (datetime('now', 'localtime')),
    delivery_status TEXT NOT NULL
);

-- 11. DÉDUPLICATION DOCUMENTAIRE (RAG)
CREATE TABLE IF NOT EXISTS indexed_files (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    agent_scope TEXT NOT NULL,
    file_path TEXT NOT NULL,
    file_hash_sha256 TEXT NOT NULL,
    file_size INTEGER NOT NULL,
    mtime REAL NOT NULL,
    chunk_count INTEGER DEFAULT 0,
    indexed_at TEXT DEFAULT (datetime('now', 'localtime')),
    deleted_at TEXT DEFAULT NULL,
    UNIQUE(agent_scope, file_path)
);

-- 12. PISTE D'AUDIT (chaque action validée par le dirigeant)
CREATE TABLE IF NOT EXISTS audit_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    timestamp TEXT DEFAULT (datetime('now', 'localtime')),
    agent_name TEXT NOT NULL,
    action_type TEXT NOT NULL,
    target_resource TEXT NOT NULL,
    summary_vi TEXT NOT NULL,
    payload_before_json TEXT,
    payload_after_json TEXT,
    confirmed_by_user INTEGER NOT NULL CHECK(confirmed_by_user IN (0, 1))
);

-- 13. CORBEILLE INTERNE (aucune suppression définitive)
CREATE TABLE IF NOT EXISTS trash_manifest (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    original_type TEXT NOT NULL,
    original_location TEXT NOT NULL,
    trash_path TEXT,
    restore_payload_json TEXT,
    deleted_by_agent TEXT NOT NULL,
    deleted_at TEXT DEFAULT (datetime('now', 'localtime')),
    restored_at TEXT DEFAULT NULL
);

-- 14. LOGS TECHNIQUES ET SÉCURITÉ
CREATE TABLE IF NOT EXISTS system_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    timestamp TEXT DEFAULT (datetime('now', 'localtime')),
    level TEXT NOT NULL,
    module TEXT NOT NULL,
    message TEXT NOT NULL
);

-- 15. HISTORIQUE CONVERSATIONNEL PERSISTANT DU SUPERVISEUR
CREATE TABLE IF NOT EXISTS conversation_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT NOT NULL,
    role TEXT NOT NULL CHECK(role IN ('user', 'assistant')),
    agent_used TEXT,
    content TEXT NOT NULL,
    created_at TEXT DEFAULT (datetime('now', 'localtime'))
);

-- 16. APPRENTISSAGE CONTINU (Préférences, corrections et faits mémorisés)
CREATE TABLE IF NOT EXISTS learned_memories (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    category TEXT NOT NULL DEFAULT 'PREFERENCE', -- PREFERENCE | CORRECTION | FACT
    summary TEXT NOT NULL UNIQUE,
    source_message TEXT,
    hit_count INTEGER DEFAULT 1,
    is_active INTEGER DEFAULT 1,
    created_at TEXT DEFAULT (datetime('now', 'localtime')),
    updated_at TEXT DEFAULT (datetime('now', 'localtime'))
);
"""


def get_connection() -> sqlite3.Connection:
    """Ouvre une connexion SQLite configurée proprement (UTF-8 + WAL + accès par nom de colonne)."""
    ensure_client_directories()
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    conn.execute("PRAGMA journal_mode = WAL;")
    return conn


def init_database() -> sqlite3.Connection:
    """Initialise les 14 tables si elles n'existent pas encore."""
    conn = get_connection()
    conn.executescript(SCHEMA_SQL)
    conn.commit()
    return conn


if __name__ == "__main__":
    connection = init_database()
    tables = [
        row["name"]
        for row in connection.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name;"
        ).fetchall()
    ]
    print(f"Base SQLite creee avec succes : {DB_PATH}")
    print(f"Nombre de tables ({len(tables)}) : {', '.join(tables)}")
    connection.close()