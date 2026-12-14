from typing import Any
from pathlib import Path
import time
from watchdog.events import FileSystemEventHandler
from watchdog.observers import Observer
from app.config import AGENT_DOC_FOLDERS, DOCS_DIR
from app.core.database import init_database
from app.rag.extractors import SUPPORTED_EXTENSIONS
from app.rag.indexer import IsolatedRAGIndexer


def _detect_agent_from_path(file_path: Path) -> str | None:
    resolved = file_path.resolve()
    for agent_name, folder in AGENT_DOC_FOLDERS.items():
        if resolved.is_relative_to(folder.resolve()):
            return agent_name
    return None


class DocumentSyncHandler(FileSystemEventHandler):
    """Détecte en temps réel tout nouveau fichier ou modification dans Documents/."""

    def __init__(self, indexer: IsolatedRAGIndexer):
        self.indexer = indexer

    def _process(self, src_path: str) -> None:
        path = Path(src_path)
        if not path.is_file() or path.suffix.lower() not in SUPPORTED_EXTENSIONS:
            return
        agent_name = _detect_agent_from_path(path)
        if not agent_name:
            return
        # Petite pause pour laisser Windows finir de copier le fichier
        time.sleep(0.5)
        status = self.indexer.index_file(agent_name, path)
        print(f"[Watcher -> {agent_name}] {path.name} : {status}")

    def on_created(self, event):
        if not event.is_directory:
            self._process(event.src_path)

    def on_modified(self, event):
        if not event.is_directory:
            self._process(event.src_path)


def start_document_watcher(indexer: IsolatedRAGIndexer) -> Any:
    observer = Observer()
    handler = DocumentSyncHandler(indexer)
    observer.schedule(handler, str(DOCS_DIR), recursive=True)
    observer.start()
    return observer


if __name__ == "__main__":
    conn = init_database()
    idx = IsolatedRAGIndexer(conn)
    print("Sync initiale :", idx.sync_all_folders())
    obs = start_document_watcher(idx)
    print(f"Surveillance active sur : {DOCS_DIR} (Ctrl+C pour arrêter)")
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        obs.stop()
    obs.join()
    conn.close()