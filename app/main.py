import flet as ft
from app.agents.supervisor import Supervisor
from app.config import ensure_client_directories
from app.core.database import init_database
from app.rag.watcher import start_document_watcher
from app.ui.chat_view import build_chat_app


def run_app() -> None:
    ensure_client_directories()
    db_conn = init_database()
    supervisor = Supervisor(db_conn)

    # 1. Sauvegarde automatique et synchronisation documentaire au démarrage
    supervisor.backup_mgr.create_backup()
    supervisor.rag.sync_all_folders()

    # 2. Surveillance en temps réel du dossier Documents/
    observer = start_document_watcher(supervisor.rag)

    def main(page: ft.Page) -> None:
        def on_window_event(e):
            if e.data == "close":
                observer.stop()
                observer.join(timeout=2)
                db_conn.close()
                page.window.destroy()

        page.window.prevent_close = True
        page.window.on_event = on_window_event
        build_chat_app(page, supervisor, supervisor.backup_mgr.create_backup)

    try:
        ft.app(target=main)
    finally:
        if observer.is_alive():
            observer.stop()
            observer.join(timeout=2)
        db_conn.close()


if __name__ == "__main__":
    run_app()