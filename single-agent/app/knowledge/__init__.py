"""Knowledge base adapters (default: llm-wiki, optional: openviking)."""

from .base import KnowledgeAdapter
from .llm_wiki import LlmWikiAdapter
from .openviking import OpenVikingAdapter

__all__ = ["KnowledgeAdapter", "LlmWikiAdapter", "OpenVikingAdapter"]
