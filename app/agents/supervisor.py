from datetime import datetime
import json
import re
import sqlite3
from app.agents.base_agent import IsolatedAgent
from app.config import MEMORIES_DIR, RULES_DIR, TRASH_DIR
from app.core.backup_manager import BackupManager
from app.core.database import init_database
from app.core.llm_client import LocalLLMClient
from app.core.memory_manager import PersistentMemoryManager
from app.core.rules_manager import RulesManager
from app.core.safety import PendingAction, SafetyGate
from app.integrations.zalo_automator import ZaloTemplateManager
from app.rag.indexer import IsolatedRAGIndexer

AGENT_DESCRIPTIONS = {
    "documentation": "Đọc và tìm kiếm tài liệu nội bộ (PDF, Word, Excel, quy trình, văn bản đã tải lên).",
    "textile": "Mọi câu hỏi về vải, sợi, cotton, poly, dệt kim, nhuộm, pH, nhiệt độ, lệch màu, co rút, KCS, lỗi vải.",
    "sales": "Khách hàng, sản phẩm, bảng giá, báo giá (devis), đơn hàng thương mại.",
    "production": "Lô sản xuất, tiến độ dệt/nhuộm/hoàn tất, kiểm tra KCS xưởng, giao hàng, chậm trễ.",
    "management": "Quy trình SOP nội bộ công ty và báo cáo điều hành.",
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

ZALO_TRIGGERS = ("zalo", "gửi tin nhắn", "gui tin nhan", "nhắn nhóm", "nhan nhom")

DOMAIN_KEYWORDS = {
    "textile": ("vải", "vai ", "sợi", "soi ", "cotton", "dệt", "det ", "nhuộm", "nhuom", "hoàn tất", "kcs", "lệch màu", "co rút", "định lượng", "gsm", "ph "),
    "sales": ("khách hàng", "khach hang", "báo giá", "bao gia", "bảng giá", "bang gia", "sản phẩm", "san pham", "devis"),
    "production": ("lô sản xuất", "lo san xuat", "tiến độ", "tien do", "xưởng", "xuong", "trễ hạn", "tre han", "xuất hàng", "xuat hang"),
    "documentation": ("tài liệu", "tai lieu", "file", "tệp", "pdf", "word", "excel", "quy trình nội bộ", "hợp đồng", "facture", "hóa đơn", "hoa don", "documentation"),
}


def _safe_json_parse(raw_text: str, default: dict | None = None) -> dict:
    try:
        return json.loads(raw_text)
    except json.JSONDecodeError:
        match = re.search(r"\{.*\}", raw_text, flags=re.DOTALL)
        if match:
            try:
                return json.loads(match.group(0))
            except json.JSONDecodeError:
                pass
    return default or {"route": "DIRECT_ANSWER", "agent": None}


class Supervisor:
    """
    Superviseur unique (END) :
    - Rôles figés : Utilisateur = Giám đốc, IA = Trợ lý (xưng Tôi/Em, jamais Giám đốc, jamais bạn).
    - Répond directement (DIRECT_ANSWER) aux salutations, capacités et culture générale.
    - Délègue en interne aux sous-agents pour le textile/documents/ventes/production.
    - Extracteur dédié séparé pour Zalo et Clients (fiabilité maximale sur modèle 4B).
    """

    def __init__(self, db_conn: sqlite3.Connection):
        self.db = db_conn
        self.llm = LocalLLMClient()
        self.rules_mgr = RulesManager(db_conn, RULES_DIR)
        self.safety = SafetyGate(db_conn, TRASH_DIR)
        self.rag = IsolatedRAGIndexer(db_conn)
        self.zalo_mgr = ZaloTemplateManager(db_conn, RULES_DIR)
        self.backup_mgr = BackupManager(db_conn)
        self.memory = PersistentMemoryManager(db_conn)
        self.last_learned_note: dict | None = None
        self.agents = {
            name: IsolatedAgent(name, db_conn, self.rules_mgr, self.llm, self.rag, MEMORIES_DIR)
            for name in AGENT_DESCRIPTIONS
        }

    def _force_domain_agent_if_needed(self, user_message: str, result: dict) -> dict:
        padded = f" {user_message.lower()} "
        if result.get("route") == "DIRECT_ANSWER":
            for agent_name, keywords in DOMAIN_KEYWORDS.items():
                if any(kw in padded for kw in keywords):
                    result["route"] = "CALL_AGENT"
                    result["agent"] = agent_name
                    return result

            follow_up_hints = ("còn ", "con ", "thế còn", "the con", "vậy còn", "chi tiết hơn")
            if len(user_message) < 60 and any(h in padded for h in follow_up_hints):
                last_agent = self.memory.get_last_agent_used()
                if last_agent in self.agents:
                    result["route"] = "CALL_AGENT"
                    result["agent"] = last_agent
        return result

    def analyze_request(self, user_message: str) -> dict:
        last_agent = self.memory.get_last_agent_used() or "Không có"
        prompt = (
            "Bạn là bộ định tuyến (Router). Chỉ chọn đúng 1 'route' và 'agent':\n"
            "1) ZALO_REQUEST : Khi người dùng muốn gửi tin nhắn / nhắn tin / báo Zalo cho một nhóm.\n"
            "2) ADD_RULE : Đặt quy tắc kinh doanh lâu dài (ví dụ: 'Từ giờ luôn hiển thị báo giá VND và USD').\n"
            "3) ADD_CLIENT : Thêm khách hàng mới vào hệ thống.\n"
            "4) CALL_AGENT : Mọi câu hỏi về dệt may (vải, sợi, nhuộm, pH, lỗi vải, KCS), tài liệu nội bộ, khách hàng, sản xuất, SOP.\n"
            f"   (Nếu là câu hỏi tiếp nối ngắn cho chủ đề của '{last_agent}', chọn CALL_AGENT với '{last_agent}').\n"
            "5) DIRECT_ANSWER : Chào hỏi, hỏi bạn làm được gì, hỏi kiến thức tổng quát (lịch sử, toán, khoa học, trái đất...), chỉnh cách xưng hô.\n\n"
            "Trường 'learned_fact': CHỈ điền nếu Giám đốc nói tên/danh xưng của Giám đốc hoặc sở thích độ dài câu trả lời.\n"
            '  Ví dụ: "tu bay gio goi toi la XIBO" -> {"route":"DIRECT_ANSWER","agent":null,"learned_fact":"Tên/danh xưng của Giám đốc là XIBO"}\n'
            '  Ví dụ: "Trả lời ngắn gọn thôi" -> {"route":"DIRECT_ANSWER","agent":null,"learned_fact":"Giám đốc thích câu trả lời ngắn gọn"}\n'
            "Mọi câu hỏi thông thường ĐỂ RỖNG \"\".\n\n"            
            f"Bộ phận: {json.dumps(AGENT_DESCRIPTIONS, ensure_ascii=False)}"
        )

        raw = self.llm.chat(
            [{"role": "system", "content": prompt}, {"role": "user", "content": user_message}],
            temperature=0.0,
            json_mode=True,
        )
        result = _safe_json_parse(raw)

        lowered = user_message.lower()
        if any(t in lowered for t in RULE_TRIGGERS):
            result["route"] = "ADD_RULE"
        elif any(t in lowered for t in ZALO_TRIGGERS):
            result["route"] = "ZALO_REQUEST"

        return self._force_domain_agent_if_needed(user_message, result)

    def _extract_zalo_payload(self, user_message: str) -> dict:
        """Extracteur dédié uniquement aux templates Zalo (beaucoup plus fiable sur 4B)."""
        allowed_groups = self.zalo_mgr.load_allowed_groups()
        prompt = (
            "Hãy trích xuất thông tin gửi Zalo theo ĐÚNG 1 trong 3 mẫu sau (người dùng có thể gõ không dấu):\n"
            "1) BAO_TRE_HAN -> biến: ma_don, so_ngay, ly_do\n"
            "2) CANH_BAO_KCS -> biến: ma_lo, loi_phat_hien, hanh_dong\n"
            "3) NHAC_GIAO_HANG -> biến: ma_don, khach_hang, ngay_giao\n"
            f"Danh sách nhóm hợp lệ (chọn tên chính xác gần nhất, hoặc giữ tên nhóm người dùng ghi): {json.dumps(allowed_groups, ensure_ascii=False)}\n\n"
            'Ví dụ 1: "gui tin nhan tre don hang cho nhom test ia ma hang XIBO1 tre 4 ngay ly do mat dien" -> '
            '{"template_code":"BAO_TRE_HAN","target_group":"Nhóm Test IA","variables":{"ma_don":"XIBO1","so_ngay":"4","ly_do":"mất điện"}}\n'
            'Ví dụ 2: "nhac xuat hang don 1122HN khach XIBO ngay giao 20/12 vao cloud cua toi" -> '
            '{"template_code":"NHAC_GIAO_HANG","target_group":"Cloud của tôi","variables":{"ma_don":"1122HN","khach_hang":"XIBO","ngay_giao":"20/12"}}\n'
            'Ví dụ 3 (tin nhắn tự do không khớp 3 mẫu): "noi la hello may ban" -> {"template_code":"","target_group":"","variables":{}}\n\n'
            "Trả về DUY NHẤT 1 JSON hợp lệ."
        )
        raw = self.llm.chat(
            [{"role": "system", "content": prompt}, {"role": "user", "content": user_message}],
            temperature=0.0,
            json_mode=True,
        )
        return _safe_json_parse(raw, default={"template_code": "", "target_group": "", "variables": {}})

    def _extract_client_payload(self, user_message: str) -> dict:
        prompt = (
            "Trích xuất thông tin khách hàng mới từ câu sau.\n"
            'Trả về DUY NHẤT JSON: {"code": "mã KH nếu có hoặc rỗng", "company_name": "tên công ty", "phone": "SĐT hoặc rỗng"}'
        )
        raw = self.llm.chat(
            [{"role": "system", "content": prompt}, {"role": "user", "content": user_message}],
            temperature=0.0,
            json_mode=True,
        )
        return _safe_json_parse(raw, default={})

    def _build_supervisor_system_prompt(self, extra_internal_report: str = "") -> str:
        global_rules = self.rules_mgr.load_rules_for_agent("global")
        rules_text = "\n".join(f"- {r['summary_vi']}" for r in global_rules) or "Không có."
        memories = "\n".join(self.memory.get_active_memories(limit=10)) or "Chưa có."
        now_str = datetime.now().strftime("%d/%m/%Y %H:%M")

        prompt = (
            "VAI TRÒ CỐ ĐỊNH (TUYỆT ĐỐI KHÔNG BAO GIỜ THAY ĐỔI):\n"
            "- Bạn là TRỢ LÝ AI (luôn xưng là 'Tôi' hoặc 'Em').\n"
            "- Người dùng là GIÁM ĐỐC (gọi là 'Giám đốc', hoặc kèm tên riêng nếu Giám đốc yêu cầu như 'Giám đốc XIBO'; KHÔNG BAO GIỜ gọi là 'bạn' hay 'anh/chị').\n"
            "- Bạn KHÔNG BAO GIỜ được tự nhận mình là 'Giám đốc'.\n\n"
            "QUY TẮC CHỐNG BỊA ĐẶT (TUYỆT ĐỐI):\n"
            "- KHÔNG BAO GIỜ tự bịa ra đơn hàng mẫu, khách hàng giả ('Công ty A', 'Shop C'), giá tiền hay số liệu sản xuất giả.\n"
            "- Nếu hệ thống chưa có dữ liệu thực tế, phải báo thẳng với Giám đốc là hiện chưa có dữ liệu.\n\n"
            "KHẢ NĂNG CỦA BẠN:\n"
            "Bạn là trợ lý đa năng: vừa trả lời tốt MỌI câu hỏi kiến thức phổ thông (lịch sử, toán học, khoa học, viết lách...), "
            "vừa hỗ trợ chuyên sâu ngành dệt may, đọc tài liệu nội bộ, quản lý bán hàng/sản xuất và gửi tin nhắn Zalo theo mẫu.\n"
            "Không dùng thẻ như '[TEXTILE]' hay '[DOCUMENTATION]'.\n\n"
            f"QUY TẮC CHUNG:\n{rules_text}\n\n"
            f"SỞ THÍCH ĐÃ GHI NHỚ CỦA GIÁM ĐỐC:\n{memories}\n"
            f"THỜI GIAN THỰC TẾ HIỆN TẠI: Hôm nay là ngày {now_str}.\n"
        )
        if extra_internal_report:
            prompt += (
                "\nBÁO CÁO TỪ BỘ PHẬN NỘI BỘ:\n"
                "- Nếu báo cáo bắt đầu bằng 'NO_INTERNAL_DATA', hãy báo thẳng cho Giám đốc biết hiện hệ thống chưa có dữ liệu/tài liệu đó "
                "và hướng dẫn Giám đốc thêm dữ liệu hoặc tải tệp lên (tuyệt đối không bịa bảng mẫu).\n"
                "- Nếu có số liệu/tài liệu thực tế, hãy trình bày chính xác và giữ nguyên tên tệp nguồn:\n"
                f"{extra_internal_report}\n"
            )
        return prompt

    def _answer_directly(self, user_message: str, internal_report: str = "") -> str:
        messages = [{"role": "system", "content": self._build_supervisor_system_prompt(internal_report)}]
        messages.extend(self.memory.get_recent_history(limit_messages=6))
        messages.append({"role": "user", "content": user_message})
        return self.llm.chat(messages, temperature=0.25, max_tokens=1024)

    def handle_message(self, user_message: str) -> tuple[str, PendingAction | None]:
        self.last_learned_note = None
        analysis = self.analyze_request(user_message)
        route = analysis.get("route", "DIRECT_ANSWER")
        agent_name = analysis.get("agent")
        if route == "DIRECT_ANSWER":
            agent_name = "supervisor"
        print(f"   [Supervisor -> Route: {route} | Agent: {agent_name}]")

        # Normalisation : si le LLM met le nom de l'agent dans "route" (ex: route="textile"), on appelle bien cet agent !
        if route in self.agents:
            agent_name = route
            route = "CALL_AGENT"
        elif route == "CALL_AGENT" and agent_name not in self.agents:
            route = "DIRECT_ANSWER"

        # Filtre strict sur learned_fact : rejette toute confusion de rôle ("tôi là giám đốc")
        learned_fact = (analysis.get("learned_fact") or "").strip()
        if (
            learned_fact
            and route in {"DIRECT_ANSWER", "CALL_AGENT"}
            and "tôi là giám đốc" not in learned_fact.lower()
            and "ai là giám đốc" not in learned_fact.lower()
        ):
            fact_id = self.memory.save_learned_fact(
                learned_fact, category="PREFERENCE", source_message=user_message
            )
            if fact_id:
                self.last_learned_note = {"id": fact_id, "summary": learned_fact}

        if route == "ADD_RULE":
            target_agent = agent_name if agent_name in self.agents else "global"
            summary_vi = user_message.strip()
            action = self.safety.propose_action(
                agent_name=target_agent,
                action_type="ADD_RULE",
                target=f"rules/{target_agent}.yaml",
                summary_vi=f"Lưu quy tắc mới ({target_agent}): {summary_vi}",
                payload={
                    "agent_scope": target_agent,
                    "rule_key": f"rule_{abs(hash(summary_vi)) % 100000}",
                    "summary_vi": summary_vi,
                    "rule_value": summary_vi,
                },
            )
            reply = f"Thưa Giám đốc, tôi đã nhận diện quy tắc mới:\n👉 {action.summary_vi}\nVui lòng xác nhận để áp dụng."
            self.memory.save_turn(user_message, reply, agent_used="supervisor")
            return reply, action

        if route == "ADD_CLIENT":
            cdata = self._extract_client_payload(user_message)
            company = (cdata.get("company_name") or "").strip()
            code = (cdata.get("code") or f"KH_{abs(hash(company or user_message)) % 10000}").strip()
            if not company:
                reply = "Thưa Giám đốc, vui lòng cho biết rõ tên công ty khách hàng để tôi tạo bản nháp xác nhận."
                self.memory.save_turn(user_message, reply, agent_used="supervisor")
                return reply, None
            payload = {"code": code, "company_name": company, "phone": cdata.get("phone") or ""}
            action = self.safety.propose_action(
                agent_name="sales",
                action_type="WRITE_DB",
                target="clients",
                summary_vi=f"Thêm khách hàng mới: {company} (Mã: {code})",
                payload=payload,
            )
            reply = f"Thưa Giám đốc, tôi đã chuẩn bị hồ sơ khách hàng mới: {company} (Mã: {code}). Vui lòng xác nhận trước khi lưu."
            self.memory.save_turn(user_message, reply, agent_used="supervisor")
            return reply, action

        if route == "ZALO_REQUEST":
            zdata = self._extract_zalo_payload(user_message)
            tpl_code = zdata.get("template_code", "")
            chosen_group = zdata.get("target_group") or None
            variables = zdata.get("variables") or {}
            try:
                target_group, rendered_msg = self.zalo_mgr.render_template(
                    tpl_code, variables, chosen_group=chosen_group
                )
            except ValueError as err:
                reply = (
                    f"Thưa Giám đốc, chưa thể tạo tin nhắn Zalo: {err}\n"
                    "Lưu ý: Nhóm nhận phải có trong danh sách của zalo_templates.yaml và dùng đúng biến của mẫu."
                )
                self.memory.save_turn(user_message, reply, agent_used="supervisor")
                return reply, None

            action = self.safety.propose_action(
                agent_name="management",
                action_type="ZALO_SEND",
                target=target_group,
                summary_vi=f"Gửi Zalo ({tpl_code}) tới nhóm [{target_group}]:\n{rendered_msg}",
                payload={
                    "template_code": tpl_code,
                    "target_group": target_group,
                    "rendered_message": rendered_msg,
                },
            )
            reply = f"Thưa Giám đốc, tôi đã chuẩn bị sẵn tin nhắn theo mẫu {tpl_code} để gửi tới '{target_group}'. Vui lòng kiểm tra và xác nhận bên dưới."
            self.memory.save_turn(user_message, reply, agent_used="supervisor")
            return reply, action

        if route == "CALL_AGENT" and agent_name in self.agents:
            recent = self.memory.get_agent_history(agent_name, limit_messages=4)
            internal_report = self.agents[agent_name].run_internal_report(user_message, recent_history=recent)
            final_reply = self._answer_directly(user_message, internal_report=internal_report)
            self.memory.save_turn(user_message, final_reply, agent_used=agent_name)
            return final_reply, None

        final_reply = self._answer_directly(user_message)
        self.memory.save_turn(user_message, final_reply, agent_used="supervisor")
        return final_reply, None


if __name__ == "__main__":
    conn = init_database()
    sup = Supervisor(conn)
    print("=== Test Supervisor V1.2 (exit để thoát) ===")
    while True:
        txt = input("\nGiám đốc > ").strip()
        if txt.lower() in {"exit", "quit"}:
            break
        ans, pend = sup.handle_message(txt)
        print(f"\n{ans}\n")
        if pend:
            if input("Xác nhận? (y/n) > ").strip().lower() == "y":
                print(sup.safety.confirm_and_execute(pend.action_id, sup.rules_mgr, sup.zalo_mgr))
    conn.close()