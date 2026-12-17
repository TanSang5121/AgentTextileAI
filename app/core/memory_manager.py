import sqlite3
import uuid


class PersistentMemoryManager:
    """
    Mémoire persistante SQLite avec isolation par agent et droit à l'oubli (Hoàn tác).
    """

    def __init__(self, db_conn: sqlite3.Connection):
        self.db = db_conn
        self.session_id = str(uuid.uuid4())[:8]

    def save_turn(self, user_msg: str, assistant_msg: str, agent_used: str = "supervisor") -> None:
        self.db.execute(
            "INSERT INTO conversation_history (session_id, role, agent_used, content) VALUES (?, 'user', ?, ?)",
            (self.session_id, agent_used, user_msg),
        )
        self.db.execute(
            "INSERT INTO conversation_history (session_id, role, agent_used, content) VALUES (?, 'assistant', ?, ?)",
            (self.session_id, agent_used, assistant_msg),
        )
        self.db.commit()

    def get_recent_history(self, limit_messages: int = 8) -> list[dict]:
        """Historique global récent pour le Superviseur."""
        rows = self.db.execute(
            """SELECT role, content FROM (
                   SELECT id, role, content FROM conversation_history
                   ORDER BY id DESC LIMIT ?
               ) ORDER BY id ASC""",
            (limit_messages,),
        ).fetchall()
        return [{"role": r["role"], "content": r["content"]} for r in rows]

    def get_agent_history(self, agent_name: str, limit_messages: int = 4) -> list[dict]:
        """Mémoire strictement isolée : un sous-agent ne lit QUE son propre historique de domaine."""
        rows = self.db.execute(
            """SELECT role, content FROM (
                   SELECT id, role, content FROM conversation_history
                   WHERE agent_used = ?
                   ORDER BY id DESC LIMIT ?
               ) ORDER BY id ASC""",
            (agent_name, limit_messages),
        ).fetchall()
        return [{"role": r["role"], "content": r["content"]} for r in rows]

    def get_last_agent_used(self) -> str | None:
        row = self.db.execute(
            "SELECT agent_used FROM conversation_history WHERE role = 'assistant' ORDER BY id DESC LIMIT 1"
        ).fetchone()
        if row and row["agent_used"] != "supervisor":
            return row["agent_used"]
        return None

    def save_learned_fact(self, summary: str, category: str = "PREFERENCE", source_message: str = "") -> int | None:
        """Enregistre uniquement des préférences courtes (max 140 car.) et retourne l'ID pour permettre Hoàn tác."""
        clean = summary.strip()
        if not clean or len(clean) < 5 or len(clean) > 140:
            return None

        self.db.execute(
            """INSERT INTO learned_memories (category, summary, source_message)
               VALUES (?, ?, ?)
               ON CONFLICT(summary) DO UPDATE SET
                   hit_count = hit_count + 1,
                   is_active = 1,
                   updated_at = datetime('now', 'localtime')""",
            (category, clean, source_message),
        )
        row = self.db.execute("SELECT id FROM learned_memories WHERE summary = ?", (clean,)).fetchone()
        self.db.commit()
        return int(row["id"]) if row else None

    def forget_fact(self, fact_id: int) -> bool:
        """Annule un souvenir appris automatiquement (bouton Hoàn tác)."""
        cur = self.db.execute(
            "UPDATE learned_memories SET is_active = 0, updated_at = datetime('now', 'localtime') WHERE id = ?",
            (fact_id,),
        )
        self.db.commit()
        return cur.rowcount > 0

    def get_active_memories(self, limit: int = 10) -> list[str]:
        rows = self.db.execute(
            """SELECT category, summary FROM learned_memories
               WHERE is_active = 1
               ORDER BY updated_at DESC, id DESC
               LIMIT ?""",
            (limit,),
        ).fetchall()
        return [f"[{r['category']}] {r['summary']}" for r in rows]

    def clear_conversation(self, clear_learned: bool = False) -> None:
        """Réinitialise uniquement la discussion affichée (sans toucher aux préférences ni au RAG)."""
        self.db.execute("DELETE FROM conversation_history")
        if clear_learned:
            self.db.execute("UPDATE learned_memories SET is_active = 0")
        self.db.commit()