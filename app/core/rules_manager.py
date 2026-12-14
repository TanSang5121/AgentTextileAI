from datetime import datetime
from pathlib import Path
import sqlite3
import yaml
from app.config import RULES_DIR

RULE_SCOPES = ["global", "documentation", "textile", "sales", "production", "management"]


class RulesManager:
    """Gère les habitudes et règles métier dans client_data/rules/*.yaml et SQLite."""

    def __init__(self, db_conn: sqlite3.Connection, rules_dir: Path = RULES_DIR):
        self.db = db_conn
        self.rules_dir = rules_dir
        self.rules_dir.mkdir(parents=True, exist_ok=True)
        self._ensure_default_files()

    def _ensure_default_files(self) -> None:
        for scope in RULE_SCOPES:
            path = self.rules_dir / f"{scope}.yaml"
            if not path.exists():
                with open(path, "w", encoding="utf-8") as f:
                    yaml.safe_dump({"scope": scope, "rules": []}, f, allow_unicode=True)

    def load_rules_for_agent(self, agent_name: str) -> list[dict]:
        """Charge uniquement global.yaml + <agent_name>.yaml (règles actives seulement)."""
        active_rules = []
        for scope in ["global", agent_name]:
            path = self.rules_dir / f"{scope}.yaml"
            if path.exists():
                with open(path, "r", encoding="utf-8") as f:
                    data = yaml.safe_load(f) or {}
                    for rule in data.get("rules", []):
                        if rule.get("status", "ACTIVE") == "ACTIVE":
                            active_rules.append(rule)
        return active_rules

    def commit_new_rule(self, agent_scope: str, rule_key: str, summary_vi: str, rule_value: str) -> int:
        """Enregistre une nouvelle règle (appelé uniquement après confirmation utilisateur)."""
        if agent_scope not in RULE_SCOPES:
            agent_scope = "global"

        now = datetime.now().isoformat(timespec="seconds")
        cur = self.db.execute(
            """INSERT INTO habits_rules (agent_scope, rule_key, rule_summary_vi, rule_value, status, created_at)
               VALUES (?, ?, ?, ?, 'ACTIVE', ?)""",
            (agent_scope, rule_key, summary_vi, rule_value, now),
        )
        rule_id = cur.lastrowid

        yaml_path = self.rules_dir / f"{agent_scope}.yaml"
        with open(yaml_path, "r", encoding="utf-8") as f:
            data = yaml.safe_load(f) or {"scope": agent_scope, "rules": []}

        data.setdefault("rules", []).append({
            "id": rule_id,
            "key": rule_key,
            "summary_vi": summary_vi,
            "value": rule_value,
            "status": "ACTIVE",
            "created_at": now,
        })
        with open(yaml_path, "w", encoding="utf-8") as f:
            yaml.safe_dump(data, f, allow_unicode=True, sort_keys=False)

        self.db.commit()
        return rule_id

    def revert_rule(self, rule_id: int) -> bool:
        """Annule une règle existante tout en gardant sa trace dans l'historique."""
        now = datetime.now().isoformat(timespec="seconds")
        row = self.db.execute(
            "SELECT agent_scope FROM habits_rules WHERE id = ? AND status = 'ACTIVE'",
            (rule_id,),
        ).fetchone()
        if not row:
            return False

        agent_scope = row[0]
        self.db.execute(
            "UPDATE habits_rules SET status = 'REVERTED', reverted_at = ? WHERE id = ?",
            (now, rule_id),
        )

        yaml_path = self.rules_dir / f"{agent_scope}.yaml"
        if yaml_path.exists():
            with open(yaml_path, "r", encoding="utf-8") as f:
                data = yaml.safe_load(f) or {}
            for rule in data.get("rules", []):
                if rule.get("id") == rule_id:
                    rule["status"] = "REVERTED"
                    rule["reverted_at"] = now
            with open(yaml_path, "w", encoding="utf-8") as f:
                yaml.safe_dump(data, f, allow_unicode=True, sort_keys=False)

        self.db.commit()
        return True