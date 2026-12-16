import sqlite3
import uuid


class PersistentMemoryManager:
    """
    Mémoire persistante SQLite pour le Superviseur :
    - Sauvegarde l'historique des échanges entre les sessions (même après fermeture du .exe).
    - Enregistre automatiquement les préférences, corrections et faits utiles (plafonné pour ne pas saturer le LLM 4B).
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

    def get_recent_history(self, limit_messages: int = 10) -> list[dict]:
        """Charge les derniers échanges toutes sessions confondues (continuité après redémarrage)."""
        rows = self.db.execute(
            """SELECT role, content FROM (
                   SELECT id, role, content FROM conversation_history
                   ORDER BY id DESC LIMIT ?
               ) ORDER BY id ASC""",
            (limit_messages,),
        ).fetchall()
        return [{"role": r["role"], "content": r["content"]} for r in rows]

    def save_learned_fact(self, summary: str, category: str = "PREFERENCE", source_message: str = "") -> bool:
        """Enregistre ou rafraîchit une préférence/correction apprise en continu (avec déduplication)."""
        clean = summary.strip()
        if not clean or len(clean) < 4:
            return False

        self.db.execute(
            """INSERT INTO learned_memories (category, summary, source_message)
               VALUES (?, ?, ?)
               ON CONFLICT(summary) DO UPDATE SET
                   hit_count = hit_count + 1,
                   is_active = 1,
                   updated_at = datetime('now', 'localtime')""",
            (category, clean, source_message),
        )
        self.db.commit()
        return True

    def get_active_memories(self, limit: int = 15) -> list[str]:
        """Récupère les 15 apprentissages les plus récents pour les réinjecter au Superviseur."""
        rows = self.db.execute(
            """SELECT category, summary FROM learned_memories
               WHERE is_active = 1
               ORDER BY updated_at DESC, id DESC
               LIMIT ?""",
            (limit,),
        ).fetchall()
        return [f"[{r['category']}] {r['summary']}" for r in rows]