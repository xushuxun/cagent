"""PDF 年报的分页阅读与章节目录构建。

整体 workflow：PDF/OCR Markdown → 按页标记分页 → 提取目录 → 将印刷页码对齐到物理页码 → 按章节或 token 预算阅读。
"""

import json
import re
from collections.abc import Iterable
from dataclasses import asdict, dataclass
from pathlib import Path

from cagent.core.document import DocumentChunk, DocumentReader, DocumentSection
from cagent.core.llm import Agent

TOC_FILE = "toc.json"
PAGE_MARKER = re.compile(r"\n?<!-- page (\d+) -->\n")


@dataclass
class TocEntry:
    title: str
    printed_page: int  # 目录中印刷的页码，不一定等于 OCR 物理页码。


@dataclass
class TocEntries:
    entries: list[TocEntry]


@dataclass(frozen=True)
class AlignedEntry:
    title: str
    start: int


@dataclass
class Chapter:
    title: str
    start: int
    end: int

    @property
    def pages(self) -> list[int]:
        return list(range(self.start, self.end + 1))


class PdfDocumentReader(DocumentReader):
    def __init__(self, path: str | Path, agent: Agent):
        self.path = Path(path)
        self.directory = self.path.parent / "derived" / self.path.stem
        self.agent = agent
        # Workflow 1：加载已解析的 Markdown 并按物理页分页。
        self._pages: list[str] = self._load_parsed_markdown_pages()
        # Workflow 2：优先复用 TOC 缓存；没有缓存时才调用模型构建。
        self._toc: list[Chapter] = self._load_or_build_toc()

    @property
    def pages(self) -> list[str]:
        return self._pages

    @property
    def page_count(self) -> int:
        return len(self.pages)

    def read_physical_page(self, number: int) -> str:
        if not 1 <= number <= self.page_count:
            raise ValueError(f"页码 {number} 超出 1—{self.page_count}")
        return self.pages[number - 1]

    def read_physical_pages(self, numbers: Iterable[int]) -> str:
        return "\n\n".join(f"<!-- page {number} -->\n{self.read_physical_page(number)}" for number in numbers)

    def _chunk_physical_pages(self, numbers: Iterable[int], token_budget: int) -> list[tuple[tuple[int, ...], str]]:
        chunks = []
        current = ""
        current_numbers = []
        for number in numbers:
            page = self.read_physical_pages([number])
            if self.agent.count_tokens(page) > token_budget:
                raise ValueError(f"第 {number} 页自身超过 token 预算 {token_budget}")
            candidate = f"{current}\n\n{page}" if current else page
            if self.agent.count_tokens(candidate) > token_budget:
                chunks.append((tuple(current_numbers), current))
                current = page
                current_numbers = [number]
            else:
                current = candidate
                current_numbers.append(number)
        if current:
            chunks.append((tuple(current_numbers), current))
        return chunks

    def read_physical_pages_by_token_budget(self, numbers: Iterable[int], token_budget: int | None = None) -> list[str]:
        """按完整页装入 token 预算；默认使用服务实际上下文并预留 4096 tokens。"""
        if token_budget is None:
            token_budget = self.agent.n_ctx() - 4096
        if token_budget <= 0:
            raise ValueError("原文 token 预算必须大于 0")
        return [content for _, content in self._chunk_physical_pages(numbers, token_budget)]

    def read_sections(self, sections: list[DocumentSection], token_budget: int | None = None) -> list[DocumentChunk]:
        if token_budget is None:
            token_budget = self.agent.n_ctx() - 4096
        if token_budget <= 0:
            raise ValueError("原文 token 预算必须大于 0")
        chapters = [self.toc[section.index] for section in sections]
        numbers = sorted({page for chapter in chapters for page in chapter.pages})
        result = []
        for pages, content in self._chunk_physical_pages(numbers, token_budget):
            chunk_sections = tuple(section for section, chapter in zip(sections, chapters, strict=True) if any(page in pages for page in chapter.pages))
            result.append(DocumentChunk(content, chunk_sections, pages[0], pages[-1]))
        return result

    @property
    def toc(self) -> list[Chapter]:
        return self._toc

    @property
    def sections(self) -> list[DocumentSection]:
        return [DocumentSection(index, chapter.title) for index, chapter in enumerate(self.toc)]

    def read_opening(self) -> str:
        return self.read_physical_page(1)

    def _load_parsed_markdown_pages(self) -> list[str]:
        # PDF 与已解析 Markdown 同目录、同名；页标记拆分后，列表下标 + 1 就是物理页码。
        content_path = self.path.with_suffix(".md")
        if not content_path.exists():
            raise FileNotFoundError(f"缺少已解析的 {content_path}，请先运行 OCR")
        return self._split_markdown_into_physical_pages(content_path.read_text(encoding="utf-8"))

    def _load_or_build_toc(self) -> list[Chapter]:
        toc_path = self.directory / TOC_FILE
        # 缓存命中时直接恢复章节，不重复调用模型。
        if toc_path.exists():
            return [Chapter(**item) for item in json.loads(toc_path.read_text(encoding="utf-8"))]
        # 缓存未命中时才执行完整 TOC workflow，并持久化结果供后续阅读复用。
        chapters = self._build_toc()
        self.directory.mkdir(parents=True, exist_ok=True)
        toc_path.write_text(json.dumps([asdict(chapter) for chapter in chapters], ensure_ascii=False, indent=2), encoding="utf-8")
        return chapters

    def _build_toc(self) -> list[Chapter]:
        entries = self._extract_toc_entries()
        aligned = self._align_toc_entries(entries)
        return self._build_chapters(aligned)

    def _extract_toc_entries(self) -> list[TocEntry]:
        prompt = "从下面的年报页面中提取目录。每页开头有 <!-- page N -->。\n只收录目录实际列出的章节，不补全，不输出正文标题。\n\n" + self.read_physical_pages(
            range(1, min(12, self.page_count) + 1)
        )
        return self.agent.chat_parsed(prompt, TocEntries, max_tokens=1024).entries

    def _align_toc_entries(self, entries: list[TocEntry]) -> list[AlignedEntry]:
        aligned = []
        for entry in entries:
            title = entry.title.strip()
            printed_page = entry.printed_page
            if not title or printed_page <= 0:
                continue

            start = self._locate_chapter_start(title, printed_page)
            if start is None:
                raise ValueError(f"无法对齐目录章节: {title}，印刷页: {printed_page}")
            while start > 1 and self._is_same_chapter_page(title, start - 1):
                start -= 1
            if aligned and start <= aligned[-1].start:
                raise ValueError(f"目录章节物理页顺序异常: {title}，起始页: {start}")
            aligned.append(AlignedEntry(title, start))
        return aligned

    def _locate_chapter_start(self, title: str, printed_page: int) -> int | None:
        for radius in (2, 4):
            candidates = list(range(max(1, printed_page - radius), min(self.page_count, printed_page + radius) + 1))
            prompt = (
                f"目标章节：{title}\n目录印刷起始页：{printed_page}\n\n"
                + self.read_physical_pages(candidates)
                + "\n\n哪一页是该章节正文的第一页？相同标题的续页不算。输出物理页码，找不到时输出 0。"
            )
            page = self.agent.chat_parsed(prompt, int, max_tokens=64)
            if page in candidates:
                return page
        return None

    def _is_same_chapter_page(self, title: str, page: int) -> bool:
        prompt = (
            f"判断页面是否属于章节“{title}”的正文。目录引用、页眉页脚或其他章节中的提及不算。\n\n"
            + self.read_physical_page(page)
        )
        return self.agent.chat_parsed(prompt, bool, max_tokens=64)

    def _build_chapters(self, aligned: list[AlignedEntry]) -> list[Chapter]:
        chapters = []
        for index, entry in enumerate(aligned):
            # 相邻章节共享边界页，覆盖章节标题位于页面中部的交接情况。
            end = aligned[index + 1].start if index + 1 < len(aligned) else self.page_count
            chapters.append(Chapter(entry.title, entry.start, end))
        return chapters

    @staticmethod
    def _split_markdown_into_physical_pages(content: str) -> list[str]:
        chunks = PAGE_MARKER.split(content)
        if chunks[0].strip():
            raise ValueError("年报 Markdown 在第一页标签前包含其他内容")
        pages = []
        for expected, (marker, page) in enumerate(zip(chunks[1::2], chunks[2::2], strict=True), start=1):
            if int(marker) != expected:
                raise ValueError("年报 Markdown 页码标记不连续")
            pages.append(page.strip())
        return pages


if __name__ == "__main__":
    pdf_path = Path(".data/cn/002594/2026-03-28_1225045351.PDF")
    with Agent() as agent:
        reader = PdfDocumentReader(pdf_path, agent)
        print(f"{reader.page_count} 页，{len(reader.toc)} 个章节")
        for chapter in reader.toc:
            print(f"{chapter.start:>3}-{chapter.end:<3} {chapter.title}")
