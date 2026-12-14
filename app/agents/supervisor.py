import json
import re
import sqlite3
from app.agents.base_agent import IsolatedAgent
from app.config import MEMORIES_DIR, RULES_DIR, TRASH_DIR
from app.core.database import init_database
from app.core.llm_client import LocalLLMClient
from app.core.rules_manager import RulesManager
from app.core.safety import PendingAction, SafetyGate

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
    """Superviseur central : route l'intention, isole les agents et impose la validation HITL."""

    def __init__(self, db_conn: sqlite3.Connection):
        self.db = db_conn
        self.llm = LocalLLMClient()
        self.rules_mgr = RulesManager(db_conn, RULES_DIR)
        self.safety = SafetyGate(db_conn, TRASH_DIR)
        self.agents = {
            name: IsolatedAgent(name, db_conn, self.rules_mgr, self.llm, MEMORIES_DIR)
            for name in AGENT_DESCRIPTIONS
        }

    def analyze_request(self, user_message: str) -> dict:
        prompt = (
            "Bạn là Giám sát viên (Supervisor) điều phối trợ lý AI cho Giám đốc công ty dệt may.\n"
            "Phân loại đúng 'intent' dựa theo định nghĩa và ví dụ sau:\n"
            "- ADD_RULE : Giám đốc đặt một quy tắc, thói quen, sở thích lâu dài cho các lần sau.\n"
            '  Ví dụ 1: "Từ giờ luôn hiển thị báo giá bằng cả VND và USD" -> {"agent":"sales","intent":"ADD_RULE","rule_summary_vi":"Luôn hiển thị báo giá bằng cả VND và USD"}\n'
            '  Ví dụ 2: "Chỉ cảnh báo những đơn hàng trễ trên 2 ngày" -> {"agent":"production","intent":"ADD_RULE","rule_summary_vi":"Chỉ cảnh báo đơn hàng trễ trên 2 ngày"}\n'
            '  Ví dụ 3: "Désormais affiche toujours les prix en VND et USD" -> {"agent":"sales","intent":"ADD_RULE","rule_summary_vi":"Luôn hiển thị giá bằng cả VND và USD"}\n'
            "- ADD_CLIENT : Yêu cầu thêm khách hàng mới vào hệ thống.\n"
            '  Ví dụ: "Thêm khách hàng mới: Công ty May Hòa Bình, mã KH001, SĐT 0901234567" -> {"agent":"sales","intent":"ADD_CLIENT","client_data":{"code":"KH001","company_name":"Công ty May Hòa Bình","phone":"0901234567"}}\n'
            "- ZALO_REQUEST : Yêu cầu soạn hoặc gửi tin nhắn Zalo cho nhóm/xưởng.\n"
            "- CHAT : Tất cả các câu hỏi tư vấn, hỏi thông tin hoặc yêu cầu thông thường khác.\n\n"
            "Trả về DUY NHẤT 1 JSON hợp lệ gồm: agent, intent, rule_summary_vi, client_data.\n"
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

        # Filet de sécurité Python si le 4B hésite sur une formule évidente de règle
        lowered = user_message.lower()
        if any(t in lowered for t in RULE_TRIGGERS):
            result["intent"] = "ADD_RULE"
            if not result.get("rule_summary_vi"):
                result["rule_summary_vi"] = user_message.strip()

        return result

    def handle_message(self, user_message: str) -> tuple[str, PendingAction | None]:
        analysis = self.analyze_request(user_message)
        agent_name = analysis.get("agent", "management")
        if agent_name not in self.agents:
            agent_name = "management"
        intent = analysis.get("intent", "CHAT")

        print(f"   [Superviseur -> Agent: {agent_name} | Intent: {intent}]")

        # 1. Détection d'une nouvelle règle / habitude -> Confirmation obligatoire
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
                f"Tôi đã nhận diện một thói quen/quy tắc mới:\n"
                f"👉 {action.summary_vi}\n"
                f"Bạn có muốn xác nhận lưu quy tắc này không? (Mã: {action.action_id})",
                action,
            )

        # 2. Détection d'une écriture client -> Jamais en base sans confirmation explicite
        if intent == "ADD_CLIENT":
            cdata = analysis.get("client_data") or {}
            company = (cdata.get("company_name") or "").strip()
            code = (cdata.get("code") or f"KH_{abs(hash(company or user_message)) % 10000}").strip()
            if not company:
                return (
                    "[SALES] Vui lòng cung cấp rõ tên công ty khách hàng để tôi tạo bản nháp xác nhận.",
                    None,
                )
            payload = {
                "code": code,
                "company_name": company,
                "phone": cdata.get("phone") or "",
            }
            action = self.safety.propose_action(
                agent_name="sales",
                action_type="WRITE_DB",
                target="clients",
                summary_vi=f"Thêm khách hàng mới: {company} (Mã: {code})",
                payload=payload,
            )
            return (
                f"[SALES] Đề xuất ghi dữ liệu mới vào hệ thống:\n"
                f"👉 {action.summary_vi}\n"
                f"Dữ liệu chi tiết: {json.dumps(payload, ensure_ascii=False)}\n"
                f"Vui lòng xác nhận trước khi lưu (Mã: {action.action_id}).",
                action,
            )

        # 3. Sécurité absolue sur Zalo : génération libre interdite
        if intent == "ZALO_REQUEST":
            return (
                "[MANAGEMENT] Quy tắc bảo mật: AI không được phép tự viết tin nhắn Zalo tự do.\n"
                "Hệ thống sẽ sử dụng mẫu cố định trong 'zalo_templates.yaml' (sẽ kích hoạt ở bước tích hợp Zalo).",
                None,
            )

        # 4. Exécution isolée par l'agent compétent
        reply = self.agents[agent_name].respond(user_message)
        return f"[{agent_name.upper()}]\n{reply}", None


if __name__ == "__main__":
    conn = init_database()
    sup = Supervisor(conn)
    print("=== Trợ lý Đa Tác Tử Dệt May (100% Local) ===")
    print("Gõ câu hỏi bằng tiếng Việt hoặc tiếng Pháp. Gõ 'exit' để thoát.\n")

    while True:
        user_input = input("Giám đốc > ").strip()
        if not user_input:
            continue
        if user_input.lower() in {"exit", "quit"}:
            break

        answer, pending = sup.handle_message(user_input)
        print(f"\n{answer}\n")

        if pending:
            confirm = input("Xác nhận thực hiện? (y/n) > ").strip().lower()
            if confirm == "y":
                result = sup.safety.confirm_and_execute(pending.action_id, rules_manager=sup.rules_mgr)
                print(f"✅ {result}\n")
            else:
                print(f"❌ {sup.safety.cancel_action(pending.action_id)}\n")

    conn.close()