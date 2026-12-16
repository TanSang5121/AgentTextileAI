import os
from pathlib import Path
import sys

if getattr(sys, "frozen", False):
    # Mode logiciel installé (.exe) : les données vont dans Documents\TextileAI_Data
    BASE_DIR = Path(sys.executable).resolve().parent
    DEFAULT_DATA_DIR = Path.home() / "Documents" / "TextileAI_Data"
else:
    # Mode développement (VS Code)
    BASE_DIR = Path(__file__).resolve().parent.parent
    DEFAULT_DATA_DIR = BASE_DIR / "client_data"

# Séparation stricte entre le code (app/) et les données du client (client_data/)
APP_DIR = BASE_DIR / "app"
CLIENT_DATA_DIR = Path(os.getenv("TEXTILE_AI_DATA_DIR", DEFAULT_DATA_DIR))

# Sous-dossiers de client_data/
DOCS_DIR = CLIENT_DATA_DIR / "Documents"
DB_PATH = CLIENT_DATA_DIR / "db" / "textile_erp.db"
VECTORS_DIR = CLIENT_DATA_DIR / "vectors"
MEMORIES_DIR = CLIENT_DATA_DIR / "memories"
RULES_DIR = CLIENT_DATA_DIR / "rules"
BACKUPS_DIR = CLIENT_DATA_DIR / "backups"
TRASH_DIR = CLIENT_DATA_DIR / "trash"
LOGS_DIR = CLIENT_DATA_DIR / "logs"

# Paramètres IA 100 % locaux (aucune donnée ne sort du PC)
OLLAMA_HOST = "http://127.0.0.1:11434"
LLM_MODEL = "qwen3:4b-instruct"                # Adapté à ton GPU 6 Go VRAM
EMBED_MODEL = "qwen3-embedding:0.6b"  # Utilisé plus tard pour le RAG

# Dossiers documentaires surveillés par agent
AGENT_DOC_FOLDERS = {
    "documentation": DOCS_DIR / "Documentation",
    "textile": DOCS_DIR / "Textile",
    "sales": DOCS_DIR / "Sales",
    "production": DOCS_DIR / "Production",
    "management": DOCS_DIR / "Management",
}


def ensure_client_directories() -> None:
    """Crée tous les dossiers client_data nécessaires s'ils n'existent pas encore."""
    for folder in [
        CLIENT_DATA_DIR,
        DOCS_DIR,
        DB_PATH.parent,
        VECTORS_DIR,
        MEMORIES_DIR,
        RULES_DIR,
        BACKUPS_DIR,
        TRASH_DIR,
        LOGS_DIR,
        *AGENT_DOC_FOLDERS.values(),
    ]:
        folder.mkdir(parents=True, exist_ok=True)