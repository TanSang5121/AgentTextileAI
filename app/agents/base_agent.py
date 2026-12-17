from pathlib import Path
import re
import sqlite3
import unicodedata
from app.config import AGENT_DOC_FOLDERS, MEMORIES_DIR
from app.core.llm_client import LocalLLMClient
from app.core.permissions import assert_path_allowed, assert_table_allowed
from app.core.rules_manager import RulesManager
from app.rag.extractors import SUPPORTED_EXTENSIONS, extract_text_from_file
from app.rag.indexer import IsolatedRAGIndexer

AGENT_INTERNAL_MISSIONS = {
    "documentation": "Trích xuất thông tin chính xác từ các tài liệu nội bộ (PDF, Word, Excel).",
    "textile": "Phân tích kỹ thuật dệt may (sợi, dệt kim, nhuộm, hoàn tất, KCS, lỗi vải) dựa trên tài liệu và nghiệp vụ.",
    "sales": "Cung cấp thông tin khách hàng, sản phẩm, giá bán, báo giá và đơn hàng từ dữ liệu Sales.",
    "production": "Cung cấp trạng thái đơn hàng, lô sản xuất, tiến độ dệt/nhuộm/hoàn tất, KCS và chậm trễ.",
    "management": "Cung cấp quy trình SOP, báo cáo tổng hợp và cảnh báo quản trị từ dữ liệu nội bộ.",
}


def _norm_ascii(text: str) -> str:
    text = text.replace("đ", "d").replace("Đ", "D")
    nfd = unicodedata.normalize("NFD", text)
    return "".join(ch for ch in nfd if unicodedata.category(ch) != "Mn").lower()


def _match_mentioned_file(query: str, folder: Path) -> Path | None:
    """Retrouve un fichier exact dans le dossier de l'agent même si l'utilisateur écrit 'facture 2' pour 'facture_02.pdf'."""
    if not folder.exists():
        return None
    q_norm = _norm_ascii(query)
    q_tokens = {t.lstrip("0") or t for t in re.findall(r"[a-z0-9]+", q_norm)}

    best_path, best_score = None, 0
    for p in folder.rglob("*"):
        if not p.is_file() or p.suffix.lower() not in SUPPORTED_EXTENSIONS:
            continue
        stem_norm = _norm_ascii(p.stem)
        if stem_norm in q_norm or _norm_ascii(p.name) in q_norm:
            return p
        name_tokens = {t.lstrip("0") or t for t in re.findall(r"[a-z0-9]+", stem_norm)}
        overlap = len(name_tokens & q_tokens)
        if overlap >= 2 or (len(name_tokens) == 1 and overlap == 1):
            if overlap > best_score:
                best_score = overlap
                best_path = p
    return best_path


class IsolatedAgent:
    """Sous-agent back-office isolé : renvoie uniquement des faits vérifiés au Superviseur."""

    def __init__(
        self,
        name: str,
        db_conn: sqlite3.Connection,
        rules_mgr: RulesManager,
        llm: LocalLLMClient,
        rag: IsolatedRAGIndexer | None = None,
        memories_dir: Path = MEMORIES_DIR,
    ):
        if name not in AGENT_INTERNAL_MISSIONS:
            raise ValueError(f"Agent inconnu : {name}")
        self.name = name
        self.db = db_conn
        self.rules_mgr = rules_mgr
        self.llm = llm
        self.rag = rag

    def _list_folder_files(self) -> list[str]:
        folder = AGENT_DOC_FOLDERS.get(self.name)
        if not folder or not folder.exists():
            return []
        return [
            p.name
            for p in sorted(folder.rglob("*"))
            if p.is_file() and p.suffix.lower() in SUPPORTED_EXTENSIONS and not p.name.startswith("~$")
        ]

    def _get_allowed_db_snapshot(self) -> tuple[str, bool]:
        lines = []
        has_data = False

        files = self._list_folder_files()
        if files:
            has_data = True
        lines.append("Tệp hiện có trong thư mục bộ phận: " + (", ".join(files) or "Chưa có tệp nào"))

        if self.name == "sales":
            assert_table_allowed(self.name, "clients", "read")
            c_rows = self.db.execute(
                "SELECT code, company_name FROM clients WHERE deleted_at IS NULL LIMIT 10"
            ).fetchall()
            if c_rows:
                has_data = True
            lines.append("Khách hàng: " + (", ".join(f"{r['code']}:{r['company_name']}" for r in c_rows) or "Chưa có (0)"))

            assert_table_allowed(self.name, "products", "read")
            p_rows = self.db.execute(
                "SELECT sku, name_vi, unit_price_vnd FROM products WHERE deleted_at IS NULL LIMIT 10"
            ).fetchall()
            if p_rows:
                has_data = True
            lines.append("Sản phẩm: " + (", ".join(f"{r['sku']}:{r['name_vi']}({r['unit_price_vnd']} VND)" for r in p_rows) or "Chưa có (0)"))

            assert_table_allowed(self.name, "orders", "read")
            o_rows = self.db.execute(
                "SELECT order_number, due_date, status, total_vnd FROM orders WHERE deleted_at IS NULL LIMIT 10"
            ).fetchall()
            if o_rows:
                has_data = True
            lines.append("Đơn hàng: " + (", ".join(f"{r['order_number']}({r['status']}, hạn {r['due_date']}, {r['total_vnd']} VND)" for r in o_rows) or "Chưa có (0)"))

        elif self.name == "production":
            assert_table_allowed(self.name, "orders", "read")
            o_rows = self.db.execute(
                "SELECT order_number, due_date, status FROM orders WHERE deleted_at IS NULL LIMIT 10"
            ).fetchall()
            if o_rows:
                has_data = True
            lines.append("Đơn hàng: " + (", ".join(f"{r['order_number']}({r['status']}, hạn {r['due_date']})" for r in o_rows) or "Chưa có (0)"))

            assert_table_allowed(self.name, "production_batches", "read")
            b_rows = self.db.execute(
                "SELECT batch_code, stage, status, delay_days FROM production_batches WHERE deleted_at IS NULL LIMIT 10"
            ).fetchall()
            if b_rows:
                has_data = True
            lines.append("Lô sản xuất: " + (", ".join(f"{r['batch_code']}({r['stage']}-{r['status']}, trễ {r['delay_days']} ngày)" for r in b_rows) or "Chưa có (0)"))

        elif self.name == "management":
            assert_table_allowed(self.name, "orders", "read")
            count = self.db.execute("SELECT COUNT(*) FROM orders WHERE deleted_at IS NULL").fetchone()[0]
            if count > 0:
                has_data = True
            lines.append(f"Tổng số đơn hàng đang theo dõi: {count}")

        return "\n".join(lines), has_data

    def _get_rag_context(self, query: str) -> str:
        # 1. Si l'utilisateur cite un nom de fichier précis (ex: 'facture 2' ou 'facture_02.pdf'), le lire directement !
        folder = AGENT_DOC_FOLDERS.get(self.name)
        if folder:
            matched_file = _match_mentioned_file(query, folder)
            if matched_file:
                resolved = assert_path_allowed(self.name, matched_file)
                text, warn = extract_text_from_file(resolved)
                if text:
                    return f"NỘI DUNG TRỰC TIẾP TỪ TỆP [{resolved.name}]:\n{text[:2500]}"
                if warn:
                    return f"CẢNH BÁO ĐỌC TỆP [{resolved.name}]: {warn}"

        # 2. Sinon recherche sémantique vectorielle dans l'espace isolé de cet agent
        if self.rag is None:
            return ""
        hits = self.rag.search(self.name, query, top_k=3)
        if not hits:
            return ""
        snippets = [f"- [Nguồn: {h['file_name']}] {h['text']}" for h in hits]
        return "TRÍCH ĐOẠN TÀI LIỆU:\n" + "\n".join(snippets)

    def run_internal_report(self, user_message: str, recent_history: list[dict] | None = None) -> str:
        active_rules = self.rules_mgr.load_rules_for_agent(self.name)
        rules_text = "\n".join(f"- {r['summary_vi']}" for r in active_rules) or "Không có."
        db_snapshot, has_data = self._get_allowed_db_snapshot()

        search_query = user_message
        if recent_history:
            last_users = [m["content"] for m in recent_history if m["role"] == "user"][-1:]
            if last_users:
                search_query = f"{last_users[0]} {user_message}"

        rag_context = self._get_rag_context(search_query)

        if not has_data and not rag_context and self.name in {"sales", "production", "documentation"}:
            return (
                f"NO_INTERNAL_DATA: Bộ phận '{self.name}' hiện có 0 bản ghi trong cơ sở dữ liệu "
                "và 0 tệp tài liệu trong thư mục nội bộ."
            )

        system_prompt = (
            f"Bạn là bộ phận nội bộ '{self.name}'. Nhiệm vụ: {AGENT_INTERNAL_MISSIONS[self.name]}\n"
            "Hãy trả về BÁO CÁO CHÍNH XÁC CHO GIÁM SÁT VIÊN.\n"
            "TUYỆT ĐỐI KHÔNG tự bịa tên khách hàng, số tiền, ngày tháng hay nội dung tệp không có trong dữ liệu dưới đây.\n"
            "Nêu rõ tên tệp nguồn.\n\n"
            f"Quy tắc bộ phận:\n{rules_text}\n\n"
            f"Dữ liệu thực tế của bộ phận:\n{db_snapshot}\n\n"
            f"{rag_context}"
        )

        messages = [{"role": "system", "content": system_prompt}]
        if recent_history:
            messages.extend(recent_history[-4:])
        messages.append({"role": "user", "content": user_message})

        return self.llm.chat(messages, temperature=0.05, max_tokens=700)