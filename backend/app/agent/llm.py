"""Thin factory for the Groq client, so the agent code never reads secrets itself."""

from groq import Groq

from app.config import get_settings


def make_client() -> Groq:
    """Groq client from settings (GROQ_API_KEY). Never log or print the key."""
    settings = get_settings()
    api_key = settings.groq_api_key.get_secret_value()
    if not api_key:
        raise RuntimeError("GROQ_API_KEY is not set (see backend/.env.example).")
    return Groq(api_key=api_key)
