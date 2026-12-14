from pathlib import Path
from app.config import DOCS_DIR

# Matrice stricte d'isolation des 5 agents spécialisés
AGENT_PERMISSIONS = {
    "documentation": {
        "doc_dirs": ["Documentation"],
        "sqlite_read": ["indexed_files"],
        "sqlite_write": [],
        "can_send_zalo": False,
    },
    "textile": {
        "doc_dirs": ["Textile", "Documentation"],
        "sqlite_read": ["products", "quality_checks", "indexed_files"],
        "sqlite_write": [],
        "can_send_zalo": False,
    },
    "sales": {
        "doc_dirs": ["Sales"],
        "sqlite_read": ["clients", "products", "quotes", "quote_items", "orders", "indexed_files"],
        "sqlite_write": ["clients", "products", "quotes", "quote_items", "orders"],
        "can_send_zalo": False,
    },
    "production": {
        "doc_dirs": ["Production"],
        "sqlite_read": ["orders", "products", "production_batches", "quality_checks", "indexed_files"],
        "sqlite_write": ["production_batches", "quality_checks", "orders"],
        "can_send_zalo": False,
    },
    "management": {
        "doc_dirs": ["Management"],
        "sqlite_read": [
            "orders",
            "production_batches",
            "zalo_templates",
            "zalo_send_history",
            "habits_rules",
            "indexed_files",
        ],
        "sqlite_write": ["zalo_send_history", "habits_rules"],
        "can_send_zalo": True,
    },
}


def assert_path_allowed(agent_name: str, target_path: Path, docs_root: Path = DOCS_DIR) -> Path:
    """Vérifie qu'un agent ne lit pas un dossier qui ne lui appartient pas."""
    perms = AGENT_PERMISSIONS.get(agent_name)
    if not perms:
        raise PermissionError(f"Agent inconnu : {agent_name}")

    resolved_target = target_path.resolve()
    for allowed_dir in perms["doc_dirs"]:
        allowed_root = (docs_root / allowed_dir).resolve()
        if resolved_target.is_relative_to(allowed_root):
            return resolved_target

    raise PermissionError(
        f"[SÉCURITÉ] L'agent '{agent_name}' n'a pas le droit d'accéder à : {target_path}"
    )


def assert_table_allowed(agent_name: str, table_name: str, mode: str = "read") -> None:
    """Vérifie qu'un agent a le droit de lire ou d'écrire dans cette table SQLite."""
    perms = AGENT_PERMISSIONS.get(agent_name)
    if not perms:
        raise PermissionError(f"Agent inconnu : {agent_name}")

    key = "sqlite_write" if mode == "write" else "sqlite_read"
    if table_name not in perms[key]:
        raise PermissionError(
            f"[SÉCURITÉ] L'agent '{agent_name}' n'est pas autorisé ({mode}) sur la table '{table_name}'."
        )