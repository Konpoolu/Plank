"""Local language models for the server. They run on other computers, which fetch their work here."""

from plank.server.llm.desk import ModelAway, ModelDesk

__all__ = ["ModelAway", "ModelDesk"]
