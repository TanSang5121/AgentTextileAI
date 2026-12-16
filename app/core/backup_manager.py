from datetime import datetime
from pathlib import Path
import sqlite3
import tempfile
import zipfile
from app.config import BACKUPS_DIR, MEMORIES_DIR, RULES_DIR


class BackupManager:
    """Sauvegarde à chaud de SQLite + règles YAML + mémoires isolées."""

    def __init__(
        self,
        db_conn: sqlite3.Connection,
        backups_dir: Path = BACKUPS_DIR,
        rules_dir: Path = RULES_DIR,
        memories_dir: Path = MEMORIES_DIR,
        keep_last: int = 14,
    ):
        self.db = db_conn
        self.backups_dir = backups_dir
        self.rules_dir = rules_dir
        self.memories_dir = memories_dir
        self.keep_last = keep_last
        self.backups_dir.mkdir(parents=True, exist_ok=True)

    def create_backup(self) -> Path:
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        zip_path = self.backups_dir / f"backup_{stamp}.zip"

        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp_db = Path(tmp_dir) / "textile_erp.db"
            # Sauvegarde SQLite à chaud (zéro corruption même pendant l'utilisation)
            dst_conn = sqlite3.connect(tmp_db)
            self.db.backup(dst_conn)
            dst_conn.close()

            with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
                zf.write(tmp_db, arcname="db/textile_erp.db")
                for folder, prefix in [(self.rules_dir, "rules"), (self.memories_dir, "memories")]:
                    if folder.exists():
                        for f in folder.glob("*"):
                            if f.is_file():
                                zf.write(f, arcname=f"{prefix}/{f.name}")

        self._rotate_old_backups()
        return zip_path

    def _rotate_old_backups(self) -> None:
        archives = sorted(self.backups_dir.glob("backup_*.zip"), key=lambda p: p.stat().st_mtime, reverse=True)
        for old in archives[self.keep_last :]:
            old.unlink(missing_ok=True)