import json
from pathlib import Path
import sqlite3
from app.config import MEMORIES_DIR
from app.core.llm_client import LocalLLMClient
from app.core.permissions import assert_table_allowed
from app.core.rules_manager import RulesManager
from app.rag.indexer import IsolatedRAGIndexer

AGENT_ROLES_VI = {
    "documentation": (
        "Bạn là Trợ lý Tài liệu (Documentation). Nhiệm vụ: đọc, tìm kiếm và tóm tắt tài liệu nội bộ "
        "(PDF, Word, Excel). Bạn KHÔNG có quyền xem dữ liệu bán hàng, sản xuất hay quản lý."
    ),
    "textile": (
        "Bạn là Chuyên gia Kỹ thuật Dệt May (Sợi, Dệt kim, Nhuộm, Hoàn tất, KCS, tiêu chuẩn vải). "
        "Nhiệm vụ: tư vấn kỹ thuật, phân tích lỗi vải và hỗ trợ chất lượng sản xuất."
    ),
    "sales": (
        "Bạn là Trợ lý Kinh doanh (Sales & CRM). Nhiệm vụ: quản lý khách hàng, sản phẩm, báo giá, "
        "lịch sử bán hàng. Không tự ý lưu dữ liệu khi chưa được Giám đốc xác nhận."
    ),
    "production": (
        "Bạn là Trợ lý Điều hành Sản xuất (Production). Nhiệm vụ: theo dõi đơn hàng, các công đoạn "
        "sợi/dệt/nhuộm/hoàn tất, KCS, tiến độ giao hàng và cảnh báo chậm trễ."
    ),
    "management": (
        "Bạn là Trợ lý Quản lý & Điều phối (Management). Nhiệm vụ: quy trình SOP, báo cáo tổng hợp, "
        "cảnh báo nội bộ và chuẩn bị tin nhắn Zalo theo mẫu có sẵn (tuyệt đối không tự bịa nội dung Zalo)."
    ),
}


class IsolatedAgent:
    """Agent spécialisé isolé : mémoire propre, règles propres, SQLite filtré et RAG isolé."""

    def __init__(
        self,
        name: str,
        db_conn: sqlite3.Connection,
        rules_mgr: RulesManager,
        llm: LocalLLMClient,
        rag: IsolatedRAGIndexer | None = None,
        memories_dir: Path = MEMORIES_DIR,
    ):
        if name not in AGENT_ROLES_VI:
            raise ValueError(f"Agent inconnu : {name}")
        self.name = name
        self.db = db_conn
        self.rules_mgr = rules_mgr
        self.llm = llm
        self.rag = rag
        self.memory_file = memories_dir / f"{name}.json"
        self.memory_file.parent.mkdir(parents=True, exist_ok=True)

    def _load_memory(self, max_messages: int = 8) -> list[dict]:
        if not self.memory_file.exists():
            return []
        with open(self.memory_file, "r", encoding="utf-8") as f:
            history = json.load(f)
        return history[-max_messages:]

    def _save_turn(self, user_msg: str, assistant_msg: str) -> None:
        history = self._load_memory(max_messages=30)
        history.append({"role": "user", "content": user_msg})
        history.append({"role": "assistant", "content": assistant_msg})
        with open(self.memory_file, "w", encoding="utf-8") as f:
            json.dump(history[-30:], f, ensure_ascii=False, indent=2)

    def _get_allowed_db_snapshot(self) -> str:
        lines = []
        if self.name == "sales":
            assert_table_allowed(self.name, "clients", "read")
            rows = self.db.execute(
                "SELECT code, company_name, currency_pref FROM clients WHERE deleted_at IS NULL LIMIT 10"
            ).fetchall()
            lines.append("Khách hàng hiện có: " + (", ".join(f"{r['code']}:{r['company_name']}" for r in rows) or "Chưa có"))

            assert_table_allowed(self.name, "products", "read")
            prows = self.db.execute(
                "SELECT sku, name_vi, unit_price_vnd FROM products WHERE deleted_at IS NULL LIMIT 10"
            ).fetchall()
            lines.append("Sản phẩm hiện có: " + (", ".join(f"{r['sku']}:{r['name_vi']}({r['unit_price_vnd']} VND)" for r in prows) or "Chưa có"))

        elif self.name == "production":
            assert_table_allowed(self.name, "production_batches", "read")
            rows = self.db.execute(
                "SELECT batch_code, stage, status, delay_days FROM production_batches WHERE deleted_at IS NULL LIMIT 10"
            ).fetchall()
            lines.append("Lô sản xuất: " + (", ".join(f"{r['batch_code']}({r['stage']}-{r['status']}, trễ {r['delay_days']} ngày)" for r in rows) or "Chưa có"))

        elif self.name == "management":
            assert_table_allowed(self.name, "orders", "read")
            count = self.db.execute("SELECT COUNT(*) FROM orders WHERE deleted_at IS NULL").fetchone()[0]
            lines.append(f"Tổng số đơn hàng đang theo dõi: {count}")

        return "\n".join(lines) if lines else "Không có dữ liệu bảng liên quan."

    def _get_rag_context(self, query: str) -> str:
        if self.rag is None:
            return ""
        hits = self.rag.search(self.name, query, top_k=3)
        if not hits:
            return ""
        snippets = [f"- [Tài liệu: {h['file_name']}] {h['text']}" for h in hits]
        return "TRÍCH ĐOẠN TÀI LIỆU NỘI BỘ LIÊN QUAN:\n" + "\n".join(snippets)

    def respond(self, user_message: str) -> str:
        active_rules = self.rules_mgr.load_rules_for_agent(self.name)
        rules_text = "\n".join(f"- {r['summary_vi']}" for r in active_rules) or "Chưa có quy tắc riêng."
        db_snapshot = self._get_allowed_db_snapshot()
        rag_context = self._get_rag_context(user_message)

        system_prompt = (
            f"{AGENT_ROLES_VI[self.name]}\n\n"
            f"QUY TẮC BẮT BUỘC:\n{rules_text}\n\n"
            f"DỮ LIỆU NỘI BỘ ĐƯỢC PHÉP TRUY CẬP:\n{db_snapshot}\n\n"
            f"{rag_context}\n\n"
            "Luôn trả lời bằng tiếng Việt rõ ràng, đúng trọng tâm cho Giám đốc. "
            "Nếu thông tin lấy từ tài liệu nội bộ, hãy nêu rõ tên tệp nguồn. Không tự ý bịa số liệu."
        )

        messages = [{"role": "system", "content": system_prompt}]
        messages.extend(self._load_memory())
        messages.append({"role": "user", "content": user_message})

        reply = self.llm.chat(messages, temperature=0.2, think=False)
        self._save_turn(user_message, reply)
        return reply