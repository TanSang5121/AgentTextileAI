from pathlib import Path
from docx import Document
import openpyxl
from pypdf import PdfReader

SUPPORTED_EXTENSIONS = {".pdf", ".docx", ".xlsx", ".txt"}


def extract_text_from_file(file_path: Path) -> tuple[str, str | None]:
    """
    Extrait le texte d'un PDF, Word ou Excel.
    Retourne (texte_extrait, message_avertissement_ou_None).
    """
    ext = file_path.suffix.lower()

    if ext == ".txt":
        return file_path.read_text(encoding="utf-8", errors="ignore"), None

    if ext == ".pdf":
        reader = PdfReader(str(file_path))
        pages = []
        for idx, page in enumerate(reader.pages, start=1):
            txt = (page.extract_text() or "").strip()
            if txt:
                pages.append(f"[Trang {idx}]\n{txt}")
        full_text = "\n\n".join(pages).strip()
        if len(full_text) < 30:
            return "", "Cảnh báo: Tệp PDF có thể là bản scan hình ảnh (không có lớp chữ để đọc)."
        return full_text, None

    if ext == ".docx":
        doc = Document(str(file_path))
        parts = [p.text.strip() for p in doc.paragraphs if p.text.strip()]
        # Extraire aussi les tableaux Word (fréquents dans les SOP et fiches textiles)
        for table in doc.tables:
            for row in table.rows:
                cells = [c.text.strip().replace("\n", " ") for c in row.cells if c.text.strip()]
                if cells:
                    parts.append(" | ".join(cells))
        return "\n".join(parts), None

    if ext == ".xlsx":
        wb = openpyxl.load_workbook(str(file_path), read_only=True, data_only=True)
        parts = []
        for sheet_name in wb.sheetnames:
            ws = wb[sheet_name]
            rows = list(ws.iter_rows(values_only=True))
            if not rows:
                continue
            headers = [str(h).strip() if h is not None else f"Col{i+1}" for i, h in enumerate(rows[0])]
            parts.append(f"[Sheet: {sheet_name}]")
            for row in rows[1:]:
                pairs = []
                for h, val in zip(headers, row):
                    if val is not None and str(val).strip() != "":
                        pairs.append(f"{h}: {str(val).strip()}")
                if pairs:
                    parts.append(" | ".join(pairs))
        wb.close()
        return "\n".join(parts), None

    return "", f"Định dạng chưa hỗ trợ: {ext}"