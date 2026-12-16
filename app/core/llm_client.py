import re
import ollama
from app.config import LLM_MODEL, OLLAMA_HOST

THINK_BLOCK_RE = re.compile(r"<think>.*?</think>", flags=re.DOTALL)


class LocalLLMClient:
    """Client Ollama strictement local avec protection anti-boucle."""

    def __init__(self, host: str = OLLAMA_HOST, model: str = LLM_MODEL):
        self.client = ollama.Client(host=host)
        self.model = model

    def chat(
        self,
        messages: list[dict],
        temperature: float = 0.2,
        json_mode: bool = False,
        think: bool = False,
        max_tokens: int = 1024,
    ) -> str:
        kwargs = {
            "model": self.model,
            "messages": messages,
            "options": {
                "temperature": max(temperature, 0.1) if json_mode else temperature,
                "num_ctx": 4096,
                "num_predict": 350 if json_mode else max_tokens,
                "repeat_penalty": 1.15,
            },
        }
        if json_mode:
            kwargs["format"] = "json"

        try:
            response = self.client.chat(**kwargs)
        except Exception:
            kwargs.pop("format", None)
            kwargs["options"]["temperature"] = 0.2
            kwargs["options"]["repeat_penalty"] = 1.2
            response = self.client.chat(**kwargs)

        text = THINK_BLOCK_RE.sub("", response["message"]["content"])
        if "</think>" in text:
            text = text.split("</think>")[-1]
        return text.strip()