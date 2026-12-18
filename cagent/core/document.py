from dataclasses import dataclass
from pathlib import Path
from typing import Protocol, runtime_checkable

from sec2md.sections import FilingType

from cagent.core.llm import Agent


@dataclass(frozen=True)
class DocumentSection:
    key: str
    title: str


@dataclass(frozen=True)
class DocumentChunk:
    content: str
    sections: tuple[DocumentSection, ...]
    page_start: int | None = None
    page_end: int | None = None
    element_ids: tuple[str, ...] = ()


@runtime_checkable
class DocumentReader(Protocol):
    @property
    def sections(self) -> list[DocumentSection]: ...

    def read_opening(self) -> str: ...

    def select_relevant_sections(self, prompt: str) -> list[DocumentSection]: ...

    def read_sections(self, sections: list[DocumentSection], token_budget: int | None = None) -> list[DocumentChunk]: ...


def select_sections(agent: Agent, sections: list[DocumentSection], prompt: str) -> list[DocumentSection]:
    chapters = "\n".join(f"index={index} title={section.title}" for index, section in enumerate(sections))
    selection_prompt = prompt.strip() + f"\n\n只返回需要阅读的章节序号。\n\n年报目录：\n{chapters}"
    for _ in range(2):
        selected = agent.chat_parsed(selection_prompt, list[int], max_tokens=512)
        indexes = sorted({index for index in selected if 0 <= index < len(sections)})
        if indexes:
            return [sections[index] for index in indexes]
        selection_prompt += "\n上一次没有返回有效章节序号，请从目录中重新选择。"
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
