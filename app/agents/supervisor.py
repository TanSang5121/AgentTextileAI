import json
import re
import sqlite3
from app.agents.base_agent import IsolatedAgent
from app.config import MEMORIES_DIR, RULES_DIR, TRASH_DIR
from app.core.backup_manager import BackupManager
from app.core.database import init_database
from app.core.llm_client import LocalLLMClient
from app.core.rules_manager import RulesManager
from app.core.safety import PendingAction, SafetyGate
from app.integrations.zalo_automator import ZaloTemplateManager
from app.rag.indexer import IsolatedRAGIndexer

AGENT_DESCRIPTIONS = {
    "documentation": "Đọc và tìm kiếm tài liệu nội bộ (PDF, Word, Excel), tóm tắt văn bản.",
    "textile": "Kỹ thuật dệt may: sợi, dệt kim, nhuộm, hoàn tất, KCS, lỗi vải, tiêu chuẩn chất lượng.",
    "sales": "Khách hàng, sản phẩm, giá bán, báo giá (devis), đơn hàng thương mại.",
    "production": "Lô sản xuất, tiến độ dệt/nhuộm/hoàn tất, kiểm tra KCS, giao hàng, chậm trễ.",
    "management": "Quy trình SOP, nhiệm vụ, báo cáo tổng hợp, cảnh báo, soạn tin nhắn Zalo theo mẫu.",
}

RULE_TRIGGERS = (
    "từ giờ luôn",
    "từ nay luôn",
    "luôn hiển thị",
    "chỉ báo các",
    "chỉ cảnh báo",
    "quy tắc mới",
    "quy định mới",
    "désormais",
    "à partir de maintenant",
)


def _safe_json_parse(raw_text: str) -> dict:
    try:
        return json.loads(raw_text)
    except json.JSONDecodeError:
        match = re.search(r"\{.*\}", raw_text, flags=re.DOTALL)
        if match:
            try:
                return json.loads(match.group(0))
            except json.JSONDecodeError:
                pass
    return {"agent": "management", "intent": "CHAT"}


class Supervisor:
    """Superviseur central : RAG isolé, règles YAML, validation HITL, templates Zalo et backup."""

    def __init__(self, db_conn: sqlite3.Connection):
        self.db = db_conn
        self.llm = LocalLLMClient()
        self.rules_mgr = RulesManager(db_conn, RULES_DIR)
        self.safety = SafetyGate(db_conn, TRASH_DIR)
        self.rag = IsolatedRAGIndexer(db_conn)
        self.zalo_mgr = ZaloTemplateManager(db_conn, RULES_DIR)
        self.backup_mgr = BackupManager(db_conn)
        self.agents = {
            name: IsolatedAgent(name, db_conn, self.rules_mgr, self.llm, self.rag, MEMORIES_DIR)
            for name in AGENT_DESCRIPTIONS
        }

    def analyze_request(self, user_message: str) -> dict:
        allowed_groups = self.zalo_mgr.load_allowed_groups()
        prompt = (
            "Bạn là Giám sát viên (Supervisor) điều phối trợ lý AI cho Giám đốc công ty dệt may.\n"
            "Phân loại đúng 'intent' dựa theo định nghĩa và ví dụ sau:\n"
            "- ADD_RULE : Đặt quy tắc/thói quen lâu dài.\n"
            '  Ví dụ: "Từ giờ luôn hiển thị báo giá bằng cả VND và USD" -> {"agent":"sales","intent":"ADD_RULE","rule_summary_vi":"Luôn hiển thị báo giá bằng cả VND và USD"}\n'
            "- ADD_CLIENT : Thêm khách hàng mới vào cơ sở dữ liệu.\n"
            '  Ví dụ: "Thêm khách hàng mới: Công ty May Hòa Bình, mã KH001" -> {"agent":"sales","intent":"ADD_CLIENT","client_data":{"code":"KH001","company_name":"Công ty May Hòa Bình","phone":""}}\n'
            "- ZALO_REQUEST : Yêu cầu chuẩn bị hoặc gửi tin nhắn Zalo dựa trên 3 mẫu cố định:\n"
            '  * BAO_TRE_HAN (biến: ma_don, so_ngay, ly_do)\n'
            '  * CANH_BAO_KCS (biến: ma_lo, loi_phat_hien, hanh_dong)\n'
            '  * NHAC_GIAO_HANG (biến: ma_don, khach_hang, ngay_giao)\n'
            f"  Danh sách nhóm Zalo ĐƯỢC PHÉP chọn (chỉ chọn đúng 1 tên trong danh sách này): {json.dumps(allowed_groups, ensure_ascii=False)}\n"
            '  Ví dụ: "Gửi Zalo cho nhóm Nhuộm báo trễ đơn DH01 trễ 3 ngày do chờ sợi" -> {"agent":"management","intent":"ZALO_REQUEST","zalo_data":{"template_code":"BAO_TRE_HAN","target_group":"Nhóm Nhuộm & Hoàn Tất","variables":{"ma_don":"DH01","so_ngay":"3","ly_do":"chờ sợi"}}}\n'
            "- CHAT : Tất cả các câu hỏi tư vấn, tra cứu tài liệu, sản xuất, kỹ thuật.\n\n"
            "Lưu ý: Người dùng có thể gõ tiếng Việt không dấu (ví dụ 'gui zalo bao tre...').\n"
            "Nếu ZALO_REQUEST là tin nhắn tự do không khớp 3 mẫu trên, hãy để template_code là chuỗi rỗng \"\".\n\n"
            "Trả về DUY NHẤT 1 JSON hợp lệ gồm: agent, intent, rule_summary_vi, client_data, zalo_data.\n"
            f"Danh sách bộ phận: {json.dumps(AGENT_DESCRIPTIONS, ensure_ascii=False)}"
        )
        raw = self.llm.chat(
            [
                {"role": "system", "content": prompt},
                {"role": "user", "content": user_message},
            ],
            temperature=0.0,
            json_mode=True,
            think=False,
        )
        result = _safe_json_parse(raw)

        lowered = user_message.lower()
        if any(t in lowered for t in RULE_TRIGGERS):
            result["intent"] = "ADD_RULE"
            if not result.get("rule_summary_vi"):
                result["rule_summary_vi"] = user_message.strip()
        elif "zalo" in lowered and result.get("intent") != "ZALO_REQUEST":
            result["intent"] = "ZALO_REQUEST"

        return result

    def handle_message(self, user_message: str) -> tuple[str, PendingAction | None]:
        analysis = self.analyze_request(user_message)
        agent_name = analysis.get("agent", "management")
        if agent_name not in self.agents:
            agent_name = "management"
        intent = analysis.get("intent", "CHAT")

        print(f"   [Superviseur -> Agent: {agent_name} | Intent: {intent}]")

        if intent == "ADD_RULE":
            summary_vi = (analysis.get("rule_summary_vi") or user_message).strip()
            action = self.safety.propose_action(
                agent_name=agent_name,
                action_type="ADD_RULE",
                target=f"rules/{agent_name}.yaml",
                summary_vi=f"Lưu quy tắc mới cho [{agent_name}]: {summary_vi}",
                payload={
                    "agent_scope": agent_name,
                    "rule_key": f"rule_{abs(hash(summary_vi)) % 100000}",
                    "summary_vi": summary_vi,
                    "rule_value": summary_vi,
                },
            )
            return (
                f"Tôi đã nhận diện một quy tắc mới:\n👉 {action.summary_vi}\n"
                f"Bạn có muốn xác nhận lưu không? (Mã: {action.action_id})",
                action,
            )

        if intent == "ADD_CLIENT":
            cdata = analysis.get("client_data") or {}
            company = (cdata.get("company_name") or "").strip()
            code = (cdata.get("code") or f"KH_{abs(hash(company or user_message)) % 10000}").strip()
            if not company:
                return "[SALES] Vui lòng ghi rõ tên công ty khách hàng để tôi tạo bản nháp.", None
            payload = {"code": code, "company_name": company, "phone": cdata.get("phone") or ""}
            action = self.safety.propose_action(
                agent_name="sales",
                action_type="WRITE_DB",
                target="clients",
                summary_vi=f"Thêm khách hàng mới: {company} (Mã: {code})",
                payload=payload,
            )
            return (
                f"[SALES] Đề xuất ghi khách hàng mới:\n👉 {action.summary_vi}\n"
                f"Vui lòng xác nhận trước khi lưu (Mã: {action.action_id}).",
                action,
            )

        if intent == "ZALO_REQUEST":
            zdata = analysis.get("zalo_data") or {}
            tpl_code = zdata.get("template_code", "")
            chosen_group = zdata.get("target_group")
            variables = zdata.get("variables") or {}
            try:
                target_group, rendered_msg = self.zalo_mgr.render_template(tpl_code, variables,  chosen_group=chosen_group)
            except ValueError as err:
                return (
                    f"[MANAGEMENT - ZALO]\n⚠️ Không thể tạo tin nhắn tự do. {err}\n"
                    "Vui lòng cung cấp đủ thông tin theo mẫu trong zalo_templates.yaml.",
                    None,
                )

            action = self.safety.propose_action(
                agent_name="management",
                action_type="ZALO_SEND",
                target=target_group,
                summary_vi=f"Chuẩn bị gửi Zalo ({tpl_code}) tới nhóm [{target_group}]",
                payload={
                    "template_code": tpl_code,
                    "target_group": target_group,
                    "rendered_message": rendered_msg,
                },
            )
            return (
                f"[MANAGEMENT - ZALO TEMPLATE: {tpl_code}]\n"
                f"📌 Nhóm nhận: {target_group}\n"
                f"📝 Nội dung chính xác:\n---\n{rendered_msg}\n---\n"
                f"Vui lòng xác nhận để sao chép/gửi (Mã: {action.action_id}).",
                action,
            )

        reply = self.agents[agent_name].respond(user_message)
        return f"[{agent_name.upper()}]\n{reply}", None


if __name__ == "__main__":
    conn = init_database()
    sup = Supervisor(conn)
    backup_file = sup.backup_mgr.create_backup()
    print(f"Sauvegarde automatique creee : {backup_file.name}")
    print("Sync documents :", sup.rag.sync_all_folders())
    print("\n=== Assistant Multi-Agents Pret (exit pour quitter) ===")

    while True:
        user_input = input("\nGiám đốc > ").strip()
        if not user_input:
            continue
        if user_input.lower() in {"exit", "quit"}:
            break

        answer, pending = sup.handle_message(user_input)
        print(f"\n{answer}\n")

        if pending:
            confirm = input("Xác nhận thực hiện? (y/n) > ").strip().lower()
            if confirm == "y":
                result = sup.safety.confirm_and_execute(
                    pending.action_id, rules_manager=sup.rules_mgr, zalo_mgr=sup.zalo_mgr
                )
                print(f"✅ {result}\n")
            else:
                print(f"❌ {sup.safety.cancel_action(pending.action_id)}\n")

    conn.close()