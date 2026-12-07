"""Abstract KnowledgeAdapter contract for single-agent."""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any, Dict, List, Optional


class KnowledgeAdapter(ABC):
    backend_name: str = "llm-wiki"

    @abstractmethod
    async def list_index(self, *, category: Optional[str] = None) -> Dict[str, Any]:
        raise NotImplementedError

    @abstractmethod
    async def search(self, query: str, *, top_k: int = 8) -> Dict[str, Any]:
        raise NotImplementedError

    @abstractmethod
    async def read_doc(self, ref: str) -> Dict[str, Any]:
        raise NotImplementedError

    async def build_prompt_context(self, prompt: str, *, top_k: int = 4) -> str:
        """Read-only knowledge prefetch injected into single-shot run prompts."""
        res = await self.search(prompt[:240], top_k=top_k)
        hits: List[Dict[str, Any]] = res.get("hits") or []
        if not hits:
            return ""
        lines = [f"<knowledge_context backend=\"{self.backend_name}\">"]
        for item in hits[:top_k]:
            lines.append(
                f"- [{item.get('ref', '')}] {item.get('title', '')}: {str(item.get('snippet') or '')[:260]}"
            )
        lines.append("</knowledge_context>")
        return "\n".join(lines)

    async def enqueue_ingest(self, run_record: Dict[str, Any]) -> None:
        """Optional async write-back hook after successful run when memory_mode=read_write."""
        return None

    async def close(self) -> None:
        return None
