"""PDF 年报的分页阅读与章节目录构建。

整体 workflow：PDF/OCR Markdown → 按页标记分页 → 提取目录 → 将印刷页码对齐到物理页码 → 按章节或 token 预算阅读。
"""

import json
import re
from collections.abc import Iterable
from dataclasses import asdict, dataclass
from pathlib import Path

from cagent.core.document import DocumentChunk, DocumentSection, select_sections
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


@dataclass
class Chapter:
    title: str
    start: int
    end: int

    @property
    def pages(self) -> list[int]:
        return list(range(self.start, self.end + 1))


class PdfDocumentReader:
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
        chapters = [self.toc[int(section.key)] for section in sections]
        numbers = [page for chapter in chapters for page in chapter.pages]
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
        return [DocumentSection(str(index), chapter.title) for index, chapter in enumerate(self.toc)]

    def read_opening(self) -> str:
        return self.read_physical_page(1)

    def select_relevant_sections(self, prompt: str) -> list[DocumentSection]:
        return select_sections(self.agent, self.sections, prompt)

    def select_relevant_physical_pages(self, prompt: str) -> list[int]:
        sections = self.select_relevant_sections(prompt)
        return [page for section in sections for page in self.toc[int(section.key)].pages]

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
        chapters = self._extract_and_align_toc()
        self.directory.mkdir(parents=True, exist_ok=True)
        toc_path.write_text(json.dumps([asdict(chapter) for chapter in chapters], ensure_ascii=False, indent=2), encoding="utf-8")
        return chapters

    def _extract_and_align_toc(self) -> list[Chapter]:
        # TOC workflow 1：读取年报开头，提取目录中的章节标题和印刷页码。
        prompt = "从下面的年报页面中提取目录。每页开头有 <!-- page N -->。\n只收录目录实际列出的章节，不补全，不输出正文标题。\n\n" + self.read_physical_pages(
            range(1, min(12, self.page_count) + 1)
        )
        entries = self.agent.chat_parsed(prompt, TocEntries, max_tokens=1024).entries

        # TOC workflow 2：先计算印刷页码到物理页码的 offset，再预测并逐章校验。
        found = self._align_toc_to_physical_pages(entries)

        # TOC workflow 3：下一章起始页的前一页就是本章结束页；最后一章延伸到文档末尾。
        chapters = []
        for index, (title, start) in enumerate(found):
            end = found[index + 1][1] - 1 if index + 1 < len(found) else self.page_count
            chapters.append(Chapter(title, start, end))
        return chapters

    def _align_toc_to_physical_pages(self, entries: list[TocEntry]) -> list[tuple[str, int]]:
        aligned = []
        offset = None
        for entry in entries:
            title = entry.title.strip()
            printed_page = entry.printed_page
            if not title or printed_page <= 0:
                continue

            # 已知 offset 时先预测起始页；单页校验通过就不再读取候选窗口。
            if offset is not None:
                start = printed_page + offset
                in_order = not aligned or start > aligned[-1][1]
                if 0 < start <= self.page_count and in_order and self._is_physical_page_chapter_start(title, start):
                    aligned.append((title, start))
                    continue

            # 没有 offset 或预测失败时，重新定位一章并更新 offset。
            try:
                offset = self._compute_printed_to_physical_page_offset(title, printed_page)
            except ValueError:
                continue
            start = printed_page + offset
            if not aligned or start > aligned[-1][1]:
                aligned.append((title, start))
        return aligned

    def _compute_printed_to_physical_page_offset(self, title: str, printed_page: int) -> int:
        # 先在印刷页码前后 2 页定位，找不到再扩大到前后 4 页。
        for radius in (2, 4):
            candidates = list(range(max(1, printed_page - radius), min(self.page_count, printed_page + radius) + 1))
            prompt = (
                f"章节标题：{title}\n\n"
                + self.read_physical_pages(candidates)
                + "\n\n哪一页是正文中该章节标题所在的页？只有正式章节标题或章节扉页才算；目录、页眉页脚和其他章节中的引用不算。"
                + "输出物理页码，找不到时输出 0。例如页面只有“详见第三节”，应输出 0。"
            )
            page = self.agent.chat_parsed(prompt, int, max_tokens=64)
            if page in candidates:
                return page - printed_page
        raise ValueError(f"无法定位章节起始页：{title}")

    def _is_physical_page_chapter_start(self, title: str, page: int) -> bool:
        prompt = f"判断页面是否是章节“{title}”的正文起始页。章节标题或章节扉页算起始页；目录、页眉页脚和其他章节中的引用不算。\n\n" + self.read_physical_page(
            page
        )
        return self.agent.chat_parsed(prompt, bool, max_tokens=64)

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
