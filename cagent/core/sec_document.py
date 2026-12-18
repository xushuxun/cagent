from pathlib import Path

import sec2md
from sec2md.models import Section
from sec2md.sections import FilingType

from cagent.core.document import DocumentChunk, DocumentSection, select_sections
from cagent.core.llm import Agent
from cagent.filings.storage import read_index


def _filing_type(path: Path) -> FilingType:
    for filing in read_index(path.parent / "index.jsonl"):
        if filing.get("localFile") == path.name:
            form = filing.get("raw", {}).get("form", "")
            if form in {"10-K", "20-F"}:
                return form
    raise ValueError(f"无法从 {path.parent / 'index.jsonl'} 确定 {path.name} 的年报类型")


class SecDocumentReader:
    def __init__(self, path: str | Path, agent: Agent, filing_type: FilingType | None = None):
        self.path = Path(path)
        self.agent = agent
        self.pages = sec2md.Parser(self.path.read_text(encoding="utf-8")).get_pages(include_elements=True)
        self._sections = sec2md.extract_sections(self.pages, filing_type=filing_type or _filing_type(self.path))

    @property
    def sections(self) -> list[DocumentSection]:
        return [DocumentSection(str(index), f"{section.item} {section.item_title}") for index, section in enumerate(self._sections)]

    def read_opening(self) -> str:
        return self.pages[0].content

    def select_relevant_sections(self, prompt: str) -> list[DocumentSection]:
        return select_sections(self.agent, self.sections, prompt)

    def read_sections(self, sections: list[DocumentSection], token_budget: int | None = None) -> list[DocumentChunk]:
        if token_budget is None:
            token_budget = self.agent.n_ctx() - 4096
        if token_budget <= 0:
            raise ValueError("原文 token 预算必须大于 0")
        result = []
        for section in sections:
            native: Section = self._sections[int(section.key)]
            for chunk in sec2md.chunk_pages(native.pages, chunk_size=token_budget):
                first_page, last_page = chunk.page_range
                header = f"Section: {section.title}\nPages: {first_page}-{last_page}"
                result.append(DocumentChunk(f"{header}\n{chunk.content}", (section,), first_page, last_page, tuple(chunk.element_ids or [])))
        return result
