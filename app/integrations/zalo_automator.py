import ctypes
from ctypes import wintypes
import os
from pathlib import Path
import sqlite3
import subprocess
import time
import unicodedata
import pyperclip
import yaml
from app.config import RULES_DIR

DEFAULT_ALLOWED_GROUPS = [
    "Cloud của tôi",
    "Nhóm Điều Hành Sản Xuất",
    "Nhóm KCS & Kỹ Thuật",
    "Nhóm Kho & Giao Nhận",
    "Nhóm Nhuộm & Hoàn Tất",
    "Nhóm Dệt Kim",
]

DEFAULT_ZALO_TEMPLATES = {
    "allowed_groups": DEFAULT_ALLOWED_GROUPS,
    "auto_press_enter": True,
    "templates": {
        "BAO_TRE_HAN": {
            "title_vi": "Thông báo chậm tiến độ đơn hàng",
            "target_group": "Nhóm Điều Hành Sản Xuất",
            "variables": ["ma_don", "so_ngay", "ly_do"],
            "body": (
                "[THÔNG BÁO SẢN XUẤT]\n"
                "Đơn hàng {ma_don} đang chậm {so_ngay} ngày.\n"
                "Nguyên nhân: {ly_do}.\n"
                "Đề nghị các bộ phận liên quan kiểm tra và báo cáo lại tiến độ khắc phục trong ngày."
            ),
        },
        "CANH_BAO_KCS": {
            "title_vi": "Cảnh báo lỗi chất lượng KCS",
            "target_group": "Nhóm KCS & Kỹ Thuật",
            "variables": ["ma_lo", "loi_phat_hien", "hanh_dong"],
            "body": (
                "[CẢNH BÁO KCS]\n"
                "Lô sản xuất {ma_lo} phát hiện lỗi: {loi_phat_hien}.\n"
                "Yêu cầu xử lý: {hanh_dong}."
            ),
        },
        "NHAC_GIAO_HANG": {
            "title_vi": "Nhắc lịch xuất hàng",
            "target_group": "Nhóm Kho & Giao Nhận",
            "variables": ["ma_don", "khach_hang", "ngay_giao"],
            "body": (
                "[LỊCH GIAO HÀNG]\n"
                "Đơn hàng {ma_don} (Khách hàng: {khach_hang}) dự kiến xuất vào ngày {ngay_giao}.\n"
                "Kho vui lòng chuẩn bị đủ chứng từ và kiểm tra đóng gói."
            ),
        },
    },
}

user32 = ctypes.windll.user32
kernel32 = ctypes.windll.kernel32
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
KEYEVENTF_KEYUP = 0x0002
VK_CONTROL = 0x11
VK_RETURN = 0x0D
VK_F = 0x46
VK_V = 0x56
SW_RESTORE = 9


def _strip_accents(text: str) -> str:
    """Supprime les accents vietnamiens (y compris đ/Đ) pour comparer proprement."""
    text = text.replace("đ", "d").replace("Đ", "D")
    nfd = unicodedata.normalize("NFD", text)
    return "".join(ch for ch in nfd if unicodedata.category(ch) != "Mn").lower().strip()


def _press_key(vk_code: int) -> None:
    user32.keybd_event(vk_code, 0, 0, 0)
    time.sleep(0.05)
    user32.keybd_event(vk_code, 0, KEYEVENTF_KEYUP, 0)


def _press_combo(vk_mod: int, vk_key: int) -> None:
    user32.keybd_event(vk_mod, 0, 0, 0)
    user32.keybd_event(vk_key, 0, 0, 0)
    time.sleep(0.05)
    user32.keybd_event(vk_key, 0, KEYEVENTF_KEYUP, 0)
    user32.keybd_event(vk_mod, 0, KEYEVENTF_KEYUP, 0)


def _get_exe_name(hwnd: int) -> str:
    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    h_proc = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid.value)
    if not h_proc:
        return ""
    try:
        size = wintypes.DWORD(512)
        buf = ctypes.create_unicode_buffer(512)
        if kernel32.QueryFullProcessImageNameW(h_proc, 0, buf, ctypes.byref(size)):
            return Path(buf.value).name.lower()
        return ""
    finally:
        kernel32.CloseHandle(h_proc)


def _find_zalo_hwnd() -> int | None:
    found = []
    WNDENUMPROC = ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)

    def callback(hwnd, _lparam):
        if not user32.IsWindowVisible(hwnd):
            return True
        if _get_exe_name(hwnd) != "zalo.exe":
            return True
        rect = wintypes.RECT()
        user32.GetWindowRect(hwnd, ctypes.byref(rect))
        if (rect.right - rect.left) > 300 and (rect.bottom - rect.top) > 300:
            found.append(hwnd)
        return True

    user32.EnumWindows(WNDENUMPROC(callback), 0)
    return found[0] if found else None


class ZaloTemplateManager:
    """
    Gestion stricte des messages Zalo :
    - Aucune génération libre autorisée par l'IA.
    - Le groupe choisi par l'IA doit obligatoirement figurer dans allowed_groups.
    - Cible exclusivement le processus Zalo.exe au premier plan.
    """

    def __init__(self, db_conn: sqlite3.Connection, rules_dir: Path = RULES_DIR):
        self.db = db_conn
        self.template_file = rules_dir / "zalo_templates.yaml"
        self.template_file.parent.mkdir(parents=True, exist_ok=True)
        self._ensure_default_templates()

    def _ensure_default_templates(self) -> None:
        if not self.template_file.exists():
            with open(self.template_file, "w", encoding="utf-8") as f:
                yaml.safe_dump(DEFAULT_ZALO_TEMPLATES, f, allow_unicode=True, sort_keys=False)
            return

        with open(self.template_file, "r", encoding="utf-8") as f:
            data = yaml.safe_load(f) or {}
        changed = False
        if "allowed_groups" not in data:
            data["allowed_groups"] = DEFAULT_ALLOWED_GROUPS
            changed = True
        if "auto_press_enter" not in data:
            data["auto_press_enter"] = True
            changed = True
        if changed:
            with open(self.template_file, "w", encoding="utf-8") as f:
                yaml.safe_dump(data, f, allow_unicode=True, sort_keys=False)

    def _load_yaml(self) -> dict:
        with open(self.template_file, "r", encoding="utf-8") as f:
            return yaml.safe_load(f) or {}

    def load_templates(self) -> dict:
        return self._load_yaml().get("templates", {})

    def load_allowed_groups(self) -> list[str]:
        return self._load_yaml().get("allowed_groups", DEFAULT_ALLOWED_GROUPS)

    def render_template(
        self, template_code: str, variables: dict, chosen_group: str | None = None
    ) -> tuple[str, str]:
        templates = self.load_templates()
        tpl = templates.get(template_code)
        if not tpl:
            available = ", ".join(templates.keys())
            raise ValueError(f"Không tìm thấy mẫu '{template_code}'. Các mẫu hiện có: {available}")

        allowed_groups = self.load_allowed_groups()
        requested_group = (chosen_group or tpl["target_group"]).strip()
        matched_group = next(
            (g for g in allowed_groups if _strip_accents(g) == _strip_accents(requested_group)),
            None,
        )
        if not matched_group:
            raise ValueError(
                f"Nhóm '{requested_group}' không nằm trong danh sách nhóm Zalo được phép: {', '.join(allowed_groups)}"
            )

        required = tpl.get("variables", [])
        missing = [v for v in required if not str(variables.get(v, "")).strip()]
        if missing:
            raise ValueError(f"Thiếu thông tin bắt buộc cho mẫu {template_code}: {', '.join(missing)}")

        rendered = tpl["body"].format(**{k: str(variables[k]).strip() for k in required})
        return matched_group, rendered

    def _focus_zalo_window(self) -> None:
        hwnd = _find_zalo_hwnd()
        if not hwnd:
            zalo_exe = Path(os.getenv("LOCALAPPDATA", "")) / "Programs" / "Zalo" / "Zalo.exe"
            if zalo_exe.exists():
                subprocess.Popen([str(zalo_exe)])
                time.sleep(3.0)
                hwnd = _find_zalo_hwnd()

        if not hwnd:
            raise RuntimeError("Không tìm thấy cửa sổ Zalo.exe đang mở.")

        fg_hwnd = user32.GetForegroundWindow()
        fg_tid = user32.GetWindowThreadProcessId(fg_hwnd, None)
        cur_tid = kernel32.GetCurrentThreadId()
        target_tid = user32.GetWindowThreadProcessId(hwnd, None)

        if fg_tid != cur_tid:
            user32.AttachThreadInput(fg_tid, cur_tid, True)
        if target_tid != cur_tid:
            user32.AttachThreadInput(target_tid, cur_tid, True)
        try:
            if user32.IsIconic(hwnd):
                user32.ShowWindow(hwnd, SW_RESTORE)
            else:
                user32.ShowWindow(hwnd, 5)
            user32.BringWindowToTop(hwnd)
            user32.SetForegroundWindow(hwnd)
        finally:
            if fg_tid != cur_tid:
                user32.AttachThreadInput(fg_tid, cur_tid, False)
            if target_tid != cur_tid:
                user32.AttachThreadInput(target_tid, cur_tid, False)

        time.sleep(0.6)
        if _get_exe_name(user32.GetForegroundWindow()) != "zalo.exe":
            raise RuntimeError("Windows đã chặn chuyển cửa sổ sang Zalo PC (hãy mở sẵn cửa sổ Zalo).")

    def execute_confirmed_send(self, template_code: str, target_group: str, rendered_message: str) -> str:
        auto_submit = bool(self._load_yaml().get("auto_press_enter", True))

        try:
            self._focus_zalo_window()

            # 1. Recherche du groupe dans Zalo PC (Ctrl+F -> coller nom -> Entrée)
            time.sleep(0.3)
            _press_combo(VK_CONTROL, VK_F)
            time.sleep(0.5)
            _press_combo(VK_CONTROL, 0x41)  # Ctrl+A pour effacer une ancienne recherche éventuelle
            time.sleep(0.1)
            pyperclip.copy(target_group)
            _press_combo(VK_CONTROL, VK_V)
            time.sleep(2.0)  # Laisse le temps à Zalo de charger les résultats au 1er lancement
            _press_key(VK_RETURN)
            time.sleep(1.2)  # Laisse le temps au curseur de descendre dans la zone de message

            # 2. Coller le message vietnamien exact
            pyperclip.copy(rendered_message)
            _press_combo(VK_CONTROL, VK_V)
            time.sleep(0.5)

            if auto_submit:
                _press_key(VK_RETURN)
                status = "SENT_AUTO"
                msg = f"Đã tự động gửi tin nhắn Zalo tới '{target_group}'!"
            else:
                status = "PASTED_WAIT_ENTER"
                msg = f"Đã điền sẵn tin nhắn vào '{target_group}'. Hãy nhấn Enter trên Zalo để gửi."

        except Exception as err:
            pyperclip.copy(rendered_message)
            status = "COPIED_FALLBACK"
            msg = f"Zalo PC chưa tự gửi được ({err}). Nội dung đã sao chép vào Clipboard."

        self.db.execute(
            """INSERT INTO zalo_send_history
               (template_code, target_group, rendered_message, confirmed_by_user, delivery_status)
               VALUES (?, ?, ?, 1, ?)""",
            (template_code, target_group, rendered_message, status),
        )
        self.db.commit()
        return msg