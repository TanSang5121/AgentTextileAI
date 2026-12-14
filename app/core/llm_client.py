import re
import ollama
from app.config import LLM_MODEL, OLLAMA_HOST

THINK_BLOCK_RE = re.compile(r"<think>.*?</think>", flags=re.DOTALL)


class LocalLLMClient:
    """Client Ollama strictement local (aucune connexion externe)."""

    def __init__(self, host: str = OLLAMA_HOST, model: str = LLM_MODEL):
        self.client = ollama.Client(host=host)
        self.model = model

    def chat(
        self,
        messages: list[dict],
        temperature: float = 0.2,
        json_mode: bool = False,
        think: bool = False,
    ) -> str:
        kwargs = {
            "model": self.model,
            "messages": messages,
            "options": {
                "temperature": temperature,
                "num_ctx": 4096,  # Optimisé pour GPU 6 Go VRAM / 8 Go RAM
            },
        }
        if json_mode:
            kwargs["format"] = "json"

        try:
            response = self.client.chat(**kwargs, think=think)
        except TypeError:
            # Compatibilité si une version plus ancienne du paquet ollama est installée
            response = self.client.chat(**kwargs)

        content = response["message"]["content"]
        return THINK_BLOCK_RE.sub("", content).strip()