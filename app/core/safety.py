from datetime import datetime
import json
from pathlib import Path
import re
import shutil
import sqlite3
import tempfile
import uuid
from pydantic import BaseModel
from app.config import TRASH_DIR
from app.core.database import SCHEMA_SQL, init_database
from app.core.permissions import assert_table_allowed
from app.core.rules_manager import RulesManager

VALID_IDENTIFIER = re.compile(r"^[a-zA-Z_][a-zA-Z0-9_]*$")


class PendingAction(BaseModel):
    action_id: str
    agent_name: str
    action_type: str  # WRITE_DB | ADD_RULE | SOFT_DELETE_FILE | SOFT_DELETE_DB | ZALO_SEND
    target: str
    summary_vi: str
    payload: dict


class SafetyGate:
    """Bloque toute écriture/suppression tant que le dirigeant n'a pas explicitement validé."""

    def __init__(self, db_conn: sqlite3.Connection, trash_dir: Path = TRASH_DIR):
        self.db = db_conn
        self.trash_dir = trash_dir
        self.trash_dir.mkdir(parents=True, exist_ok=True)
        self.pending: dict[str, PendingAction] = {}

    def propose_action(
        self, agent_name: str, action_type: str, target: str, summary_vi: str, payload: dict
    ) -> PendingAction:
        """Met une action en attente de confirmation (n'écrit RIEN sur le disque ou SQLite)."""
        if action_type in {"WRITE_DB", "SOFT_DELETE_DB"}:
            assert_table_allowed(agent_name, target, mode="write")

        action = PendingAction(
            action_id=str(uuid.uuid4())[:8],
            agent_name=agent_name,
            action_type=action_type,
            target=target,
            summary_vi=summary_vi,
            payload=payload,
        )
        self.pending[action.action_id] = action
        return action

    def cancel_action(self, action_id: str) -> str:
        removed = self.pending.pop(action_id, None)
        if not removed:
            return "Không tìm thấy thao tác để hủy."
        return f"Đã hủy thao tác [{action_id}]."

    def confirm_and_execute(
            self, action_id: str, rules_manager: RulesManager | None = None, zalo_mgr=None
        ) -> str:
        """Exécute l'action uniquement après accord explicite de l'utilisateur."""
        action = self.pending.pop(action_id, None)
        if not action:
            return "Không tìm thấy yêu cầu chờ xác nhận (hoặc đã hết hạn)."

        if action.action_type == "WRITE_DB":
            table = action.target
            assert_table_allowed(action.agent_name, table, mode="write")
            for col in action.payload.keys():
                if not VALID_IDENTIFIER.match(col):
                    raise ValueError(f"Nom de colonne invalide : {col}")

            cols = ", ".join(action.payload.keys())
            placeholders = ", ".join(["?"] * len(action.payload))
            sql = f"INSERT INTO {table} ({cols}) VALUES ({placeholders})"
            self.db.execute(sql, list(action.payload.values()))
            self._audit(action, before=None, after=action.payload)
            self.db.commit()
            return f"Đã lưu dữ liệu vào bảng '{table}'."

        if action.action_type == "ADD_RULE":
            if rules_manager is None:
                raise ValueError("RulesManager requis pour enregistrer une règle.")
            rule_id = rules_manager.commit_new_rule(
                agent_scope=action.payload["agent_scope"],
                rule_key=action.payload["rule_key"],
                summary_vi=action.payload["summary_vi"],
                rule_value=action.payload["rule_value"],
            )
            self._audit(action, before=None, after=action.payload)
            self.db.commit()
            return f"Đã lưu quy tắc mới (ID: {rule_id})."

        if action.action_type == "SOFT_DELETE_FILE":
            src = Path(action.target)
            if not src.exists():
                return "Tệp không còn tồn tại."
            stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            dst = self.trash_dir / f"{stamp}_{src.name}"
            shutil.move(str(src), str(dst))
            cur = self.db.execute(
                """INSERT INTO trash_manifest (original_type, original_location, trash_path, deleted_by_agent)
                   VALUES ('FILE', ?, ?, ?)""",
                (str(src), str(dst), action.agent_name),
            )
            self._audit(action, before={"path": str(src)}, after={"trash_path": str(dst)})
            self.db.commit()
            return f"Đã chuyển tệp '{src.name}' vào thùng rác (Mã khôi phục: {cur.lastrowid})."

        if action.action_type == "SOFT_DELETE_DB":
            table = action.target
            assert_table_allowed(action.agent_name, table, mode="write")
            row_id = int(action.payload["id"])
            self.db.execute(
                f"UPDATE {table} SET deleted_at = datetime('now', 'localtime') WHERE id = ?",
                (row_id,),
            )
            self.db.execute(
                """INSERT INTO trash_manifest (original_type, original_location, restore_payload_json, deleted_by_agent)
                   VALUES ('SQLITE_ROW', ?, ?, ?)""",
                (f"{table}:{row_id}", json.dumps({"table": table, "id": row_id}), action.agent_name),
            )
            self._audit(action, before={"id": row_id, "deleted_at": None}, after={"deleted_at": "NOW"})
            self.db.commit()
            return f"Đã ẩn bản ghi #{row_id} trong '{table}' (có thể khôi phục)."
        if action.action_type == "ZALO_SEND":
                if zalo_mgr is None:
                    raise ValueError("ZaloTemplateManager requis pour ZALO_SEND.")
                status = zalo_mgr.execute_confirmed_send(
                    template_code=action.payload["template_code"],
                    target_group=action.payload["target_group"],
                    rendered_message=action.payload["rendered_message"],
                )
                self._audit(action, before=None, after=action.payload)
                self.db.commit()
                return status
        return "Loại thao tác chưa được hỗ trợ."

    def restore_file(self, trash_id: int) -> str:
        """Restaure un fichier depuis la corbeille interne."""
        row = self.db.execute(
            "SELECT original_location, trash_path FROM trash_manifest WHERE id = ? AND restored_at IS NULL",
            (trash_id,),
        ).fetchone()
        if not row:
            return "Không tìm thấy mục cần khôi phục."

        orig, trash_p = Path(row[0]), Path(row[1])
        orig.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(trash_p), str(orig))
        self.db.execute(
            "UPDATE trash_manifest SET restored_at = datetime('now', 'localtime') WHERE id = ?",
            (trash_id,),
        )
        self.db.commit()
        return f"Đã khôi phục tệp về: {orig}"

    def _audit(self, action: PendingAction, before: dict | None, after: dict | None) -> None:
        self.db.execute(
            """INSERT INTO audit_log
               (agent_name, action_type, target_resource, summary_vi, payload_before_json, payload_after_json, confirmed_by_user)
               VALUES (?, ?, ?, ?, ?, ?, 1)""",
            (
                action.agent_name,
                action.action_type,
                action.target,
                action.summary_vi,
                json.dumps(before, ensure_ascii=False) if before else None,
                json.dumps(after, ensure_ascii=False) if after else None,
            ),
        )


if __name__ == "__main__":
    # 1) Initialiser les vrais fichiers rules/*.yaml s'ils n'existent pas encore
    real_conn = init_database()
    RulesManager(real_conn)
    real_conn.close()

    # 2) Auto-test en mémoire (sans salir la vraie base)
    from app.core.permissions import assert_path_allowed
    from app.config import DOCS_DIR

    mem_conn = sqlite3.connect(":memory:")
    mem_conn.executescript(SCHEMA_SQL)

    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        gate = SafetyGate(mem_conn, trash_dir=tmp_path / "trash")

        # Test A : l'agent Documentation doit être BLOQUÉ s'il tente de lire Sales
        try:
            assert_path_allowed("documentation", DOCS_DIR / "Sales" / "prix.xlsx")
            raise AssertionError("Échec : accès non bloqué !")
        except PermissionError as err:
            print("Test 1 (Isolation) OK ->", err)

        # Test B : proposition d'écriture bloquée tant que non confirmée
        pending = gate.propose_action(
            agent_name="sales",
            action_type="WRITE_DB",
            target="clients",
            summary_vi="Thêm khách hàng mới: Công ty May Việt Tiến",
            payload={"code": "KH001", "company_name": "Công ty May Việt Tiến"},
        )
        count_before = mem_conn.execute("SELECT COUNT(*) FROM clients").fetchone()[0]
        assert count_before == 0
        res = gate.confirm_and_execute(pending.action_id)
        count_after = mem_conn.execute("SELECT COUNT(*) FROM clients").fetchone()[0]
        assert count_after == 1
        print("Test 2 (Validation avant écriture) OK ->", res)

        # Test C : corbeille et restauration
        dummy = tmp_path / "test_contrat.txt"
        dummy.write_text("Hop dong det may", encoding="utf-8")
        del_action = gate.propose_action(
            agent_name="sales",
            action_type="SOFT_DELETE_FILE",
            target=str(dummy),
            summary_vi="Chuyển tệp vào thùng rác",
            payload={},
        )
        print("Test 3a (Corbeille) OK ->", gate.confirm_and_execute(del_action.action_id))
        assert not dummy.exists()
        print("Test 3b (Restauration) OK ->", gate.restore_file(1))
        assert dummy.exists()