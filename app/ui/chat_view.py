import json
from pathlib import Path
import shutil
import threading
import flet as ft
from app.agents.supervisor import Supervisor
from app.config import AGENT_DOC_FOLDERS
from app.core.safety import PendingAction
from app.rag.extractors import SUPPORTED_EXTENSIONS, extract_text_from_file

FOLDER_LABELS_VI = {
    "documentation": "Tài liệu chung (Documentation)",
    "textile": "Kỹ thuật Dệt May (Textile)",
    "sales": "Kinh doanh & Báo giá (Sales)",
    "production": "Sản xuất & KCS (Production)",
    "management": "Quản lý & SOP (Management)",
}


def build_chat_app(page: ft.Page, supervisor: Supervisor, on_backup_click) -> None:
    page.title = "Trợ Lý AI Dệt May (100% Nội Bộ)"
    page.window.width = 980
    page.window.height = 720
    page.theme_mode = ft.ThemeMode.LIGHT
    page.bgcolor = ft.Colors.GREY_100
    page.padding = 16

    ui_lock = threading.Lock()
    chat_list = ft.ListView(expand=True, spacing=12, auto_scroll=True)
    status_text = ft.Text("● Sẵn sàng (100% Local - Không kết nối Internet)", size=12, color=ft.Colors.GREEN_700)
    loading_ring = ft.ProgressRing(width=18, height=18, stroke_width=2, visible=False)

    def add_message_bubble(text: str, is_user: bool) -> None:
        content_widget = (
            ft.Text(text, selectable=True, size=14, color=ft.Colors.BLACK87)
            if is_user
            else ft.Markdown(text, selectable=True, extension_set=ft.MarkdownExtensionSet.GITHUB_WEB)
        )
        bubble = ft.Container(
            content=content_widget,
            bgcolor=ft.Colors.BLUE_100 if is_user else ft.Colors.WHITE,
            border_radius=12,
            padding=12,
            border=ft.border.all(1, ft.Colors.BLUE_200 if is_user else ft.Colors.GREY_300),
            width=660,
        )
        row = ft.Row(
            [bubble],
            alignment=ft.MainAxisAlignment.END if is_user else ft.MainAxisAlignment.START,
        )
        chat_list.controls.append(row)
        page.update()

    def add_confirmation_card(action: PendingAction) -> None:
        btn_confirm = ft.ElevatedButton(
            "Xác nhận", icon=ft.Icons.CHECK, bgcolor=ft.Colors.GREEN_600, color=ft.Colors.WHITE
        )
        btn_cancel = ft.OutlinedButton("Hủy bỏ", icon=ft.Icons.CLOSE)
        card_status = ft.Text("", size=12, italic=True)

        def on_confirm(_):
            btn_confirm.disabled = True
            btn_cancel.disabled = True
            with ui_lock:
                res = supervisor.safety.confirm_and_execute(
                    action.action_id,
                    rules_manager=supervisor.rules_mgr,
                    zalo_mgr=supervisor.zalo_mgr,
                )
            card_status.value = f"✅ {res}"
            card_status.color = ft.Colors.GREEN_800
            page.update()

        def on_cancel(_):
            btn_confirm.disabled = True
            btn_cancel.disabled = True
            res = supervisor.safety.cancel_action(action.action_id)
            card_status.value = f"❌ {res}"
            card_status.color = ft.Colors.RED_700
            page.update()

        btn_confirm.on_click = on_confirm
        btn_cancel.on_click = on_cancel

        card = ft.Container(
            content=ft.Column(
                [
                    ft.Text("YÊU CẦU XÁC NHẬN TỪ GIÁM ĐỐC", weight=ft.FontWeight.BOLD, color=ft.Colors.AMBER_900),
                    ft.Text(action.summary_vi, size=13),
                    ft.Row([btn_confirm, btn_cancel], spacing=10),
                    card_status,
                ],
                spacing=8,
            ),
            bgcolor=ft.Colors.AMBER_50,
            border=ft.border.all(1.5, ft.Colors.AMBER_400),
            border_radius=12,
            padding=14,
            width=660,
        )
        chat_list.controls.append(ft.Row([card], alignment=ft.MainAxisAlignment.START))
        page.update()

    def suggest_folder_for_file(file_path: Path) -> str:
        snippet, _ = extract_text_from_file(file_path)
        preview = (snippet[:400] if snippet else file_path.name).replace("\n", " ")
        prompt = (
            "Phân loại tài liệu sau vào ĐÚNG 1 trong 5 thư mục: "
            "documentation, textile, sales, production, management.\n"
            'Trả về JSON: {"folder": "..."}\n'
            f"Tên tệp: {file_path.name}\nNội dung trích đoạn: {preview}"
        )
        try:
            raw = supervisor.llm.chat([{"role": "user", "content": prompt}], json_mode=True, think=False)
            folder = json.loads(raw).get("folder", "documentation")
            if folder in AGENT_DOC_FOLDERS:
                return folder
        except Exception:
            pass
        return "documentation"

    def on_file_picked(e: ft.FilePickerResultEvent) -> None:
        if not e.files:
            return
        src = Path(e.files[0].path)
        if src.suffix.lower() not in SUPPORTED_EXTENSIONS:
            add_message_bubble(f"⚠️ Định dạng tệp '{src.suffix}' chưa hỗ trợ (chỉ nhận PDF, DOCX, XLSX, TXT).", False)
            return

        loading_ring.visible = True
        status_text.value = f"⏳ Đang phân tích tài liệu '{src.name}'..."
        page.update()

        suggested = suggest_folder_for_file(src)

        loading_ring.visible = False
        status_text.value = "● Sẵn sàng (100% Local - Không kết nối Internet)"

        dropdown = ft.Dropdown(
            label="Chọn thư mục lưu trữ",
            value=suggested,
            width=360,
            options=[ft.dropdown.Option(k, v) for k, v in FOLDER_LABELS_VI.items()],
        )
        btn_import = ft.ElevatedButton(
            "Xác nhận lưu & Đọc tài liệu", icon=ft.Icons.UPLOAD_FILE, bgcolor=ft.Colors.BLUE_700, color=ft.Colors.WHITE
        )
        btn_skip = ft.OutlinedButton("Bỏ qua")
        import_status = ft.Text("", size=12)

        def confirm_import(_):
            btn_import.disabled = True
            btn_skip.disabled = True
            target_agent = dropdown.value or "documentation"
            dest_dir = AGENT_DOC_FOLDERS[target_agent]
            dest_path = dest_dir / src.name
            if dest_path.exists():
                dest_path = dest_dir / f"{src.stem}_copy{src.suffix}"
            shutil.copy2(src, dest_path)
            with ui_lock:
                idx_status = supervisor.rag.index_file(target_agent, dest_path)
            import_status.value = f"✅ Đã lưu vào [{target_agent}] và lập chỉ mục: {idx_status}"
            import_status.color = ft.Colors.GREEN_800
            page.update()

        def cancel_import(_):
            btn_import.disabled = True
            btn_skip.disabled = True
            import_status.value = "❌ Đã hủy nhập tài liệu."
            page.update()

        btn_import.on_click = confirm_import
        btn_skip.on_click = cancel_import

        card = ft.Container(
            content=ft.Column(
                [
                    ft.Text(f"📄 Tệp đính kèm: {src.name}", weight=ft.FontWeight.BOLD),
                    ft.Text(f"Gợi ý phân loại của AI: {FOLDER_LABELS_VI[suggested]}", size=13),
                    dropdown,
                    ft.Row([btn_import, btn_skip], spacing=10),
                    import_status,
                ],
                spacing=8,
            ),
            bgcolor=ft.Colors.BLUE_50,
            border=ft.border.all(1.5, ft.Colors.BLUE_300),
            border_radius=12,
            padding=14,
            width=660,
        )
        chat_list.controls.append(ft.Row([card], alignment=ft.MainAxisAlignment.START))
        page.update()

    file_picker = ft.FilePicker(on_result=on_file_picked)
    page.overlay.append(file_picker)

    input_field = ft.TextField(
        hint_text="Nhập câu hỏi hoặc yêu cầu cho trợ lý (tiếng Việt)...",
        expand=True,
        multiline=False,
        border_radius=10,
        bgcolor=ft.Colors.WHITE,
    )
    btn_send = ft.IconButton(icon=ft.Icons.SEND, icon_color=ft.Colors.BLUE_700, tooltip="Gửi")
    btn_attach = ft.IconButton(
        icon=ft.Icons.ATTACH_FILE,
        tooltip="Đính kèm PDF / Word / Excel",
        on_click=lambda _: file_picker.pick_files(allow_multiple=False, allowed_extensions=["pdf", "docx", "xlsx", "txt"]),
    )

    def send_message(_):
        msg = (input_field.value or "").strip()
        if not msg:
            return
        input_field.value = ""
        input_field.disabled = True
        btn_send.disabled = True
        loading_ring.visible = True
        status_text.value = "⏳ Trợ lý đang xử lý..."
        add_message_bubble(msg, is_user=True)

        try:
            with ui_lock:
                answer, pending = supervisor.handle_message(msg)
            add_message_bubble(answer, is_user=False)
            if supervisor.last_learned_note:
                note = supervisor.last_learned_note
                btn_undo = ft.TextButton("Hoàn tác (Xóa ghi nhớ)")
                note_lbl = ft.Text(f"🧠 Đã ghi nhớ sở thích: {note['summary']}", size=12, color=ft.Colors.GREY_700)

                def undo_memory(_):
                    supervisor.memory.forget_fact(note["id"])
                    btn_undo.disabled = True
                    note_lbl.value = f"🗑️ Đã xóa ghi nhớ: {note['summary']}"
                    page.update()

                btn_undo.on_click = undo_memory
                chat_list.controls.append(ft.Row([note_lbl, btn_undo], spacing=8))
                page.update()
            if pending:
                add_confirmation_card(pending)
        except Exception as err:
            add_message_bubble(f"⚠️ Lỗi xử lý: {err}", is_user=False)
        finally:
            input_field.disabled = False
            btn_send.disabled = False
            loading_ring.visible = False
            status_text.value = "● Sẵn sàng (100% Local - Không kết nối Internet)"
            input_field.focus()
            page.update()

    input_field.on_submit = send_message
    btn_send.on_click = send_message

    def trigger_backup(_):
        with ui_lock:
            bfile = on_backup_click()
        add_message_bubble(f"💾 Đã sao lưu an toàn dữ liệu hệ thống: {bfile.name}", is_user=False)

    def trigger_reset_chat(_):
        with ui_lock:
            supervisor.memory.clear_conversation(clear_learned=False)
        chat_list.controls.clear()
        add_message_bubble("🧹 Đã làm mới cuộc trò chuyện. Mời Giám đốc đặt câu hỏi mới!", is_user=False)

    header = ft.Container(
        content=ft.Row(
            [
                ft.Column(
                    [
                        ft.Text("TRỢ LÝ AI QUẢN TRỊ DỆT MAY", size=18, weight=ft.FontWeight.BOLD),
                        ft.Row([status_text, loading_ring], spacing=8),
                    ],
                    spacing=2,
                ),
                ft.Row(
                    [
                        ft.OutlinedButton("Làm mới chat", icon=ft.Icons.REFRESH, on_click=trigger_reset_chat),
                        ft.OutlinedButton("Sao lưu ngay", icon=ft.Icons.BACKUP, on_click=trigger_backup),
                    ],
                    spacing=8,
                ),
            ],
            alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
        ),
        bgcolor=ft.Colors.WHITE,
        padding=12,
        border_radius=12,
        border=ft.border.all(1, ft.Colors.GREY_300),
    )

    page.add(
        header,
        ft.Container(content=chat_list, expand=True, padding=ft.padding.symmetric(vertical=8)),
        ft.Row([btn_attach, input_field, btn_send], spacing=8),
    )

    add_message_bubble(
        "Xin chào Giám đốc! Tôi là trợ lý AI nội bộ (Documentation, Textile, Sales, Production, Management).\n"
        "Giám đốc có thể đặt câu hỏi, đính kèm tài liệu (📎), thiết lập quy tắc mới hoặc chuẩn bị tin nhắn Zalo.",
        is_user=False,
    )