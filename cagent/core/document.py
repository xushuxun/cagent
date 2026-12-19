import json
from abc import ABC, abstractmethod
from dataclasses import dataclass
from pathlib import Path

from sec2md.sections import FilingType

from cagent.core.llm import Agent


@dataclass(frozen=True)
class DocumentSection:
    index: int
    title: str


@dataclass(frozen=True)
class DocumentChunk:
    content: str
    sections: tuple[DocumentSection, ...]
    page_start: int | None = None
    page_end: int | None = None
    element_ids: tuple[str, ...] = ()


class DocumentReader(ABC):
    agent: Agent

    @property
    @abstractmethod
    def sections(self) -> list[DocumentSection]: ...

    @abstractmethod
    def read_opening(self) -> str: ...

    @abstractmethod
    def read_sections(self, sections: list[DocumentSection], token_budget: int | None = None) -> list[DocumentChunk]: ...

    def select_sections(self, prompt: str) -> list[DocumentSection]:
        choices = {f"S{position}": section for position, section in enumerate(self.sections)}
        catalog = json.dumps([{"id": choice, "title": section.title} for choice, section in choices.items()], ensure_ascii=False)
        selection_prompt = prompt.strip() + f"\n\n返回需要阅读目录项的 id。\n\n目录：\n{catalog}"
        for _ in range(2):
            selected = self.agent.chat_parsed(selection_prompt, list[str], max_tokens=512)
            selected_ids = set(selected)
            if selected_ids and selected_ids <= choices.keys():
                return [section for choice, section in choices.items() if choice in selected_ids]
            selection_prompt += f"\n上一次返回 {selected}，其中包含空选择或无效 id。只返回目录中的 id。"
        raise ValueError("模型没有选择相关章节")


def open_document(path: str | Path, agent: Agent, filing_type: FilingType | None = None) -> DocumentReader:
    document_path = Path(path)
    suffix = document_path.suffix.lower()
    if suffix == ".pdf":
        from cagent.core.pdf_document import PdfDocumentReader

        return PdfDocumentReader(document_path, agent)
    if suffix in {".htm", ".html"}:
        from cagent.core.sec_document import SecDocumentReader

        return SecDocumentReader(document_path, agent, filing_type)
    raise ValueError(f"不支持的文档格式: {document_path}")
