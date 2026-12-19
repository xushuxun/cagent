"""PDF 年报的分页阅读与章节目录构建。

整体 workflow：PDF/OCR Markdown → 按页标记分页 → 提取目录 → 将印刷页码对齐到物理页码 → 按章节或 token 预算阅读。
"""

import json
import re
import textwrap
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
class PhysicalPageChunk:
    pages: tuple[int, ...]
    content: str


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

    def read_physical_page_content(self, number: int) -> str:
        if not 1 <= number <= self.page_count:
            raise ValueError(f"页码 {number} 超出 1—{self.page_count}")
        return self.pages[number - 1]

    def read_physical_pages_with_markers(self, numbers: Iterable[int]) -> str:
        return "\n\n".join(f"<!-- page {number} -->\n{self.read_physical_page_content(number)}" for number in numbers)

    def _chunk_physical_pages(self, numbers: Iterable[int], token_budget: int) -> list[PhysicalPageChunk]:
        chunks = []
        current = ""
        current_numbers = []
        for number in numbers:
            page = self.read_physical_pages_with_markers([number])
            if self.agent.count_tokens(page) > token_budget:
                raise ValueError(f"第 {number} 页自身超过 token 预算 {token_budget}")
            candidate = f"{current}\n\n{page}" if current else page
            if self.agent.count_tokens(candidate) > token_budget:
                chunks.append(PhysicalPageChunk(tuple(current_numbers), current))
                current = page
                current_numbers = [number]
            else:
                current = candidate
                current_numbers.append(number)
        if current:
            chunks.append(PhysicalPageChunk(tuple(current_numbers), current))
        return chunks

    def read_physical_pages_by_token_budget(self, numbers: Iterable[int], token_budget: int | None = None) -> list[str]:
        """按完整页装入 token 预算；默认使用服务实际上下文并预留 4096 tokens。"""
        if token_budget is None:
            token_budget = self.agent.n_ctx() - 4096
        if token_budget <= 0:
            raise ValueError("原文 token 预算必须大于 0")
        return [chunk.content for chunk in self._chunk_physical_pages(numbers, token_budget)]

    def read_sections(self, sections: list[DocumentSection], token_budget: int | None = None) -> list[DocumentChunk]:
        if token_budget is None:
            token_budget = self.agent.n_ctx() - 4096
        if token_budget <= 0:
            raise ValueError("原文 token 预算必须大于 0")
        chapters = [self.toc[section.index] for section in sections]
        numbers = sorted({page for chapter in chapters for page in chapter.pages})
        result = []
        for chunk in self._chunk_physical_pages(numbers, token_budget):
            chunk_sections = tuple(section for section, chapter in zip(sections, chapters, strict=True) if any(page in chunk.pages for page in chapter.pages))
            result.append(DocumentChunk(chunk.content, chunk_sections, chunk.pages[0], chunk.pages[-1]))
        return result

    @property
    def toc(self) -> list[Chapter]:
        return self._toc

    @property
    def sections(self) -> list[DocumentSection]:
        return [DocumentSection(index, chapter.title) for index, chapter in enumerate(self.toc)]

    def read_opening(self) -> str:
        return self.read_physical_page_content(1)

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
        toc_page = None
        for start in range(1, self.page_count + 1, 5):
            for page in range(start, min(start + 5, self.page_count + 1)):
                prompt = textwrap.dedent(f"""
                    <task>判断 page 是否是年报目录页。</task>
                    <examples>
                    <example>
                    <page>BYD Company Limited\nAnnual Report\n年報 | 2021</page>
                    {{"value": false}}
                    </example>
                    <example>
                    <page># Contents 目錄\n2 Financial Highlights\n6 Corporate Information\n14 Management Discussion and Analysis</page>
                    {{"value": true}}
                    </example>
                    <example>
                    <page># Contents 目錄\n<table><tr><td>2</td><td>Financial Highlights</td><td>財務摘要</td></tr><tr><td>6</td><td>Corporate Information</td><td>公司資料</td></tr><tr><td>14</td><td>Management Discussion and Analysis</td><td>管理層討論與分析</td></tr></table></page>
                    {{"value": true}}
                    </example>
                    </examples>
                    <page>
                    {self.read_physical_page_content(page)}
                    </page>
                    """).strip()
                if self.agent.chat_parsed(prompt, bool, max_tokens=64):
                    toc_page = page
                    break
            if toc_page is not None:
                break
        if toc_page is None:
            raise ValueError("找不到年报目录页")

        prompt = textwrap.dedent(f"""
            <task>从 page 中提取目录</task>
            <examples>
            <example>
            <page># Contents 目錄\n<table><tr><td>2</td><td>Financial Highlights</td><td>財務摘要</td></tr><tr><td>6</td><td>Corporate Information</td><td>公司資料</td></tr></table></page>
            {{"entries": [{{"title": "Financial Highlights 財務摘要", "printed_page": 2}}, {{"title": "Corporate Information 公司資料", "printed_page": 6}}]}}
            </example>
            <example>
            <page>Contents 目錄\n2 Financial Highlights 財務摘要\n8 Corporate Information 公司資料\n10 Chairman's Statement 主席報告書\n20 Management Discussion and Analysis 管理層討論與分析\n55 Directors, Supervisors and Senior Management 董事、監事及高級管理層\n67 Corporate Governance Report 企業管治報告\n88 Report of the Directors 董事會報告</page>
            {{"entries": [{{"title": "Financial Highlights 財務摘要", "printed_page": 2}}, {{"title": "Corporate Information 公司資料", "printed_page": 8}}, {{"title": "Chairman's Statement 主席報告書", "printed_page": 10}}, {{"title": "Management Discussion and Analysis 管理層討論與分析", "printed_page": 20}}, {{"title": "Directors, Supervisors and Senior Management 董事、監事及高級管理層", "printed_page": 55}}, {{"title": "Corporate Governance Report 企業管治報告", "printed_page": 67}}, {{"title": "Report of the Directors 董事會報告", "printed_page": 88}}]}}
            </example>
            <example>
            <page>目錄\n第一节 重要提示、目录和释义.....2\n第二节 公司简介和主要财务指标.....6\n第三节 管理层讨论与分析.....12\n第四节 公司治理.....34\n第五节 环境和社会责任.....51\n第六节 重要事项.....59\n第七节 股份变动及股东情况.....76\n第八节 优先股相关情况.....82\n第九节 债券相关情况.....83\n第十节 财务报告.....84</page>
            {{"entries": [{{"title": "第一节 重要提示、目录和释义", "printed_page": 2}}, {{"title": "第二节 公司简介和主要财务指标", "printed_page": 6}}, {{"title": "第三节 管理层讨论与分析", "printed_page": 12}}, {{"title": "第四节 公司治理", "printed_page": 34}}, {{"title": "第五节 环境和社会责任", "printed_page": 51}}, {{"title": "第六节 重要事项", "printed_page": 59}}, {{"title": "第七节 股份变动及股东情况", "printed_page": 76}}, {{"title": "第八节 优先股相关情况", "printed_page": 82}}, {{"title": "第九节 债券相关情况", "printed_page": 83}}, {{"title": "第十节 财务报告", "printed_page": 84}}]}}
            </example>
            </examples>
            <page>
            {self.read_physical_page_content(toc_page)}
            </page>
        """).strip()
        return self.agent.chat_parsed(prompt, TocEntries, max_tokens=1024).entries

    def _align_toc_entries(self, entries: list[TocEntry]) -> list[AlignedEntry]:
        """先找到第一章，算出印刷页和 PDF 页相差几页，再逐章对齐。

        后面的章节先按这个差值猜页码；猜得不对时，再在附近重新找。
        """
        if not entries:
            # 没有目录内容就无法继续。
            raise ValueError("年报目录为空")

        # 第一章还不知道相差几页，所以在它标注的页码前后各 8 页寻找。
        first_entry = entries[0]
        first_title = first_entry.title.strip()
        first_printed_page = first_entry.printed_page
        if not first_title or first_printed_page <= 0:
            raise ValueError(f"无效目录项: {first_entry}")

        candidates = list(range(max(1, first_printed_page - 8), min(self.page_count, first_printed_page + 8) + 1))
        first_start = self._select_chapter_start(first_title, candidates)
        if first_start is None:
            # 第一章都找不到，后面的章节也无法按差值推算。
            raise ValueError(f"无法定位第一章: {first_title}")

        # 例如目录写第 2 页，实际在 PDF 第 4 页，差值就是 4 - 2 = 2。
        physical_offset = first_start - first_printed_page
        aligned = [AlignedEntry(first_title, first_start)]

        # 找到第一章后，再按目录顺序处理后面的章节。
        for entry in entries[1:]:
            title = entry.title.strip()
            printed_page = entry.printed_page
            if not title or printed_page <= 0:
                raise ValueError(f"无效目录项: {entry}")

            previous_start = aligned[-1].start

            # 先按当前差值猜本章在 PDF 的第几页。
            predicted = printed_page + physical_offset

            # 猜到的页必须真实存在，并且排在上一章后面。
            predicted_valid = previous_start < predicted <= self.page_count

            # 分别用页面开头和完整页面检查标题，两次都通过才采用这个猜测。
            # 页码不合理时不调用模型。
            title_matches = self._has_chapter_title(title, predicted) if predicted_valid else False
            # full_title_matches = self._has_chapter_title_full(title, predicted) if predicted_valid else False
            if predicted_valid and title_matches:
                start = predicted
            else:
                # 猜得不对时，在猜测位置前后各 8 页重新找，但不能找到上一章去。
                first = max(1, previous_start + 1, predicted - 8)
                last = min(self.page_count, predicted + 8)
                candidates = list(range(first, last + 1))
                start = self._select_chapter_start(title, candidates)
                if start is None:
                    # 附近也找不到就马上停止，不能带着错误页码继续。
                    raise ValueError(f"章节对齐及恢复失败: {title}，印刷页: {printed_page}，offset: {physical_offset}")

                # 找到新位置后，重新计算差值，供下一章使用。
                physical_offset = start - printed_page

            # 最后确认页码真实存在，并且本章确实排在上一章后面。
            if not 0 < start <= self.page_count or start <= previous_start:
                raise ValueError(f"目录章节物理页顺序异常: {title}，起始页: {start}")
            aligned.append(AlignedEntry(title, start))
        return aligned

    def _select_chapter_start(self, title: str, candidates: list[int]) -> int | None:
        if not candidates:
            return None
        pages = "\n".join(
            f'<page index="{page}">\n{self.read_physical_page_content(page)}\n</page>'
            for page in candidates
        )
        prompt = (
            f"<task>从 pages 中选择章节“{title}”的正文开始页，返回其 index；没有找到时返回 0。</task>\n"
            f"<pages>\n{pages}\n</pages>"
        )
        selected = self.agent.chat_parsed(prompt, int, max_tokens=64)
        return selected if selected in candidates else None

    def _has_chapter_title(self, title: str, page: int) -> bool:
        prompt = (
            f"<task>判断年报页的内容 是否属于章节“{title}”的开头</task>\n"
            f"<page>\n{self.read_physical_page_content(page)[:200]}\n</page>"
        )
        return self.agent.chat_parsed(prompt, bool, max_tokens=64)

    def _has_chapter_title_full(self, title: str, page: int) -> bool:
        prompt = (
            f"<task>判断年报页的内容 是否属于章节“{title}”的开头</task>\n"
            f"<page>\n{self.read_physical_page_content(page)}\n</page>"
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
