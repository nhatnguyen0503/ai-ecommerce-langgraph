"""LangSmith tracing. The SDK reads os.environ, not our Settings, so we copy the values over."""

import logging
import os

from app.config import Settings

logger = logging.getLogger(__name__)


def configure_tracing(settings: Settings) -> bool:
    """Turn LangSmith tracing on or off for this process. Returns True if it is on."""
    key = settings.langsmith_api_key.get_secret_value()
    if not settings.langsmith_tracing or not key:
        os.environ["LANGSMITH_TRACING"] = "false"
        return False

    os.environ["LANGSMITH_TRACING"] = "true"
    os.environ["LANGSMITH_ENDPOINT"] = settings.langsmith_endpoint
    os.environ["LANGSMITH_API_KEY"] = key
    os.environ["LANGSMITH_PROJECT"] = settings.langsmith_project
    logger.info("LangSmith tracing on: project=%s", settings.langsmith_project)  # never the key
    return True
