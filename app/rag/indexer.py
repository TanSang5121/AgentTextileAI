import hashlib
from pathlib import Path
import sqlite3
import lancedb
import ollama
from app.config import AGENT_DOC_FOLDERS, EMBED_MODEL, OLLAMA_HOST, VECTORS_DIR
from app.core.database import init_database
from app.core.permissions import assert_path_allowed
from app.rag.extractors import SUPPORTED_EXTENSIONS, extract_text_from_file


def compute_sha256(file_path: Path) -> str:
    h = hashlib.sha256()
    with open(file_path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def make_doc_id(file_path: Path) -> str:
    """Identifiant stable sans caractères spéciaux pour filtrer proprement dans LanceDB."""
    norm = str(file_path.resolve()).replace("\\", "/")
    return hashlib.sha256(norm.encode("utf-8")).hexdigest()[:24]


def chunk_text(text: str, chunk_size: int = 600, overlap: int = 100) -> list[str]:
    text = text.strip()
    if not text:
        return []
    chunks = []
    start = 0
    while start < len(text):
        end = start + chunk_size
        chunks.append(text[start:end].strip())
        if end >= len(text):
            break
        start += chunk_size - overlap
    return [c for c in chunks if c]


class IsolatedRAGIndexer:
    """Indexe et recherche les documents dans un espace vectoriel strictement isolé par agent."""

    def __init__(self, db_conn: sqlite3.Connection, vectors_dir: Path = VECTORS_DIR):
        self.db = db_conn
        self.vectors_dir = vectors_dir
        self.vectors_dir.mkdir(parents=True, exist_ok=True)
        self.ollama_client = ollama.Client(host=OLLAMA_HOST)

    def _embed_batch(self, texts: list[str]) -> list[list[float]]:
        vectors = []
        for i in range(0, len(texts), 16):  # Paquets de 16 pour préserver la VRAM
            batch = texts[i : i + 16]
            res = self.ollama_client.embed(model=EMBED_MODEL, input=batch)
            vectors.extend(res["embeddings"])
        return vectors

    def _get_lance_db(self, agent_name: str):
        agent_vec_dir = self.vectors_dir / agent_name
        agent_vec_dir.mkdir(parents=True, exist_ok=True)
        return lancedb.connect(str(agent_vec_dir))

    @staticmethod
    def _table_exists(lance_db, table_name: str) -> bool:
        try:
            return table_name in lance_db.list_tables().tables
        except AttributeError:
            return table_name in lance_db.table_names()

    def index_file(self, agent_name: str, file_path: Path) -> str:
        """Indexe un fichier avec déduplication SHA-256 et isolation par dossier."""
        if file_path.suffix.lower() not in SUPPORTED_EXTENSIONS:
            return "UNSUPPORTED"
        if file_path.name.startswith("~$"):  # Ignorer les fichiers temporaires Word/Excel ouverts
            return "IGNORED_TEMP"

        resolved = assert_path_allowed(agent_name, file_path)
        if not resolved.exists() or not resolved.is_file():
            return "MISSING"

        norm_path = resolved.as_posix()
        file_hash = compute_sha256(resolved)
        stat = resolved.stat()

        # 1. Déduplication : même chemin et même contenu exact
        existing = self.db.execute(
            "SELECT file_hash_sha256 FROM indexed_files WHERE agent_scope = ? AND file_path = ? AND deleted_at IS NULL",
            (agent_name, norm_path),
        ).fetchone()
        if existing and existing["file_hash_sha256"] == file_hash:
            return "SKIPPED_UNCHANGED"

        # 2. Déduplication : copie identique déjà indexée sous un autre nom chez le même agent
        dup = self.db.execute(
            "SELECT file_path FROM indexed_files WHERE agent_scope = ? AND file_hash_sha256 = ? AND file_path != ? AND deleted_at IS NULL",
            (agent_name, file_hash, norm_path),
        ).fetchone()
        if dup:
            return f"SKIPPED_DUPLICATE_OF:{Path(dup['file_path']).name}"

        # 3. Extraction + découpage
        text, warning = extract_text_from_file(resolved)
        if not text:
            return warning or "EMPTY"

        chunks = chunk_text(text)
        vectors = self._embed_batch(chunks)
        doc_id = make_doc_id(resolved)

        records = [
            {
                "doc_id": doc_id,
                "file_name": resolved.name,
                "file_path": norm_path,
                "chunk_idx": idx,
                "text": chunk,
                "vector": vec,
            }
            for idx, (chunk, vec) in enumerate(zip(chunks, vectors))
        ]

        # 4. Mise à jour isolée dans LanceDB (suppression anciens morceaux si modifié)
        lance_db = self._get_lance_db(agent_name)
        if self._table_exists(lance_db, "chunks"):
            table = lance_db.open_table("chunks")
            table.delete(f"doc_id = '{doc_id}'")
            table.add(records)
        else:
            lance_db.create_table("chunks", data=records)

        # 5. Enregistrement SQLite
        self.db.execute(
            """INSERT INTO indexed_files (agent_scope, file_path, file_hash_sha256, file_size, mtime, chunk_count)
               VALUES (?, ?, ?, ?, ?, ?)
               ON CONFLICT(agent_scope, file_path) DO UPDATE SET
                   file_hash_sha256 = excluded.file_hash_sha256,
                   file_size = excluded.file_size,
                   mtime = excluded.mtime,
                   chunk_count = excluded.chunk_count,
                   indexed_at = datetime('now', 'localtime'),
                   deleted_at = NULL""",
            (agent_name, norm_path, file_hash, stat.st_size, stat.st_mtime, len(chunks)),
        )
        self.db.commit()
        return f"INDEXED ({len(chunks)} chunks)"

    def sync_all_folders(self) -> dict[str, int]:
        """Synchronise tous les dossiers client_data/Documents/<Agent>/."""
        stats = {"indexed": 0, "skipped": 0}
        for agent_name, folder in AGENT_DOC_FOLDERS.items():
            if not folder.exists():
                continue
            for file_path in folder.rglob("*"):
                if file_path.is_file() and file_path.suffix.lower() in SUPPORTED_EXTENSIONS:
                    status = self.index_file(agent_name, file_path)
                    if status.startswith("INDEXED"):
                        stats["indexed"] += 1
                    elif status.startswith("SKIPPED"):
                        stats["skipped"] += 1
        return stats

    def search(self, agent_name: str, query: str, top_k: int = 4) -> list[dict]:
        """Recherche sémantique STRICTEMENT limitée à l'index de cet agent."""
        lance_db = self._get_lance_db(agent_name)
        if not self._table_exists(lance_db, "chunks"):
            return []
        query_vec = self._embed_batch([query])[0]
        table = lance_db.open_table("chunks")
        return table.search(query_vec).limit(top_k).to_list()


if __name__ == "__main__":
    from docx import Document as DocxDoc

    conn = init_database()
    indexer = IsolatedRAGIndexer(conn)

    # Créer un petit fichier Word de démonstration dans Documents/Textile/
    sample_doc = AGENT_DOC_FOLDERS["textile"] / "demo_quy_trinh_nhuom.docx"
    if not sample_doc.exists():
        d = DocxDoc()
        d.add_heading("Quy trình xử lý lỗi lệch màu vải Cotton 100%", level=1)
        d.add_paragraph(
            "Khi vải cotton 100% bị lệch màu giữa các mẻ nhuộm, bộ phận Nhuộm và KCS cần kiểm tra: "
            "1) Độ pH bể nhuộm (chuẩn 10.5 - 11.0 cho thuốc nhuộm hoạt tính), "
            "2) Nhiệt độ nâng cấp và thời gian giữ nhiệt (60°C trong 45 phút), "
            "3) Độ cứng nguồn nước cấp (< 50 ppm)."
        )
        d.save(str(sample_doc))

    print("1) Premiere synchronisation :", indexer.sync_all_folders())
    print("2) Deuxieme sync (deduplication) :", indexer.sync_all_folders())

    hits = indexer.search("textile", "Vải cotton lệch màu kiểm tra độ pH và nhiệt độ thế nào?", top_k=2)
    print(f"\n3) Resultats trouves pour [textile] ({len(hits)}) :")
    for h in hits:
        print(f" - [{h['file_name']}] {h['text'][:180]}...")
    conn.close()