"""PDF / OCR Markdown（.md）解析为带页码的页列表与章节目录。

目录优先读 PDF 内嵌书签（直达物理页码，无需 LLM）；PDF 无书签时再用 LLM 提取目录页并对齐到物理页。
"""

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated

import pypdfium2 as pdfium

from cagent.core.llm import Agent
from cagent.core.prompt import build_prompt

__all__ = ["Page", "Parser", "Section", "extract_sections"]

PAGE_MARKER = re.compile(r"<!-- page (\d+) -->")
TOC_CANDIDATE_PAGES = 12


@dataclass(frozen=True)
class Page:
    number: int
    content: str


@dataclass(frozen=True)
class Section:
    title: str
    pages: list[Page]


@dataclass(frozen=True)
class _TocEntry:
    title: Annotated[str, "目录条目原文标题"]
    printed_page: Annotated[int, "目录标注的页码（印刷页码，不是物理页码）"]


class Parser:
    def __init__(self, content: str):
        self._content = content

    def get_pages(self) -> list[Page]:
        """按 <!-- page N --> 切分为 Page 列表（number 取物理页码 N，校验从 1 连续递增）。"""
        chunks = PAGE_MARKER.split(self._content)
        if chunks[0].strip():
            raise ValueError("年报 Markdown 在第一页标签前包含其他内容")
        pairs = list(zip(chunks[1::2], chunks[2::2]))
        if [int(n) for n, _ in pairs] != list(range(1, len(pairs) + 1)):
            raise ValueError("年报 Markdown 页码标记不连续")
        return [Page(number=int(n), content=body.strip()) for n, body in pairs]


def _bookmark_page_number(bm) -> int | None:
    """取书签指向的 1 基物理页码；目标为空或页索引无效时返回 None。"""
    dest = bm.get_dest()
    if dest is None:
        return None
    index = dest.get_index()
    if index is None:
        return None
    return index + 1


def _read_pdf_bookmarks(pdf_path: str | Path) -> list[tuple[str, int]]:
    """读取 PDF 顶层内嵌书签，返回 [(标题, 物理页码)]（物理页码已按 1 基换算）。"""
    path = Path(pdf_path)
    if not path.exists():
        return []
    with pdfium.PdfDocument(str(path)) as doc:
        last_num = len(doc)
        raw = [
            (b.get_title().strip(), num)
            for b in doc.get_toc()
            if b.level == 0 and (num := _bookmark_page_number(b)) is not None
        ]
    # 同页多条书签合并标题保留全部关键词，区间仍严格递增非空
    by_page: dict[int, list[str]] = {}
    for title, page_num in raw:
        if title and 1 <= page_num <= last_num:
            by_page.setdefault(page_num, []).append(title)
    return [(" / ".join(titles), num) for num, titles in sorted(by_page.items())]


def _sections_from_aligned(pages: list[Page], aligned: list[tuple[str, int]]) -> list[Section]:
    """由 (标题, 物理起始页) 构造 Section：下一章起始页为本章结束页（共享边界页），末章到最后一页。"""
    if not aligned or not pages:
        return []
    last_num = max(p.number for p in pages)
    ends = [s for _, s in aligned[1:]] + [last_num]
    return [
        Section(title=title, pages=[p for p in pages if start <= p.number <= end])
        for (title, start), end in zip(aligned, ends)
    ]


def _extract_toc_entries(pages: list[Page], agent: Agent) -> list[_TocEntry]:
    candidates = [p for p in pages if p.number <= TOC_CANDIDATE_PAGES]
    prompt = build_prompt(
        task="""从 <input> 年报前部页面里找到“目录”页，提取目录中的章节条目。
        title 用目录里的章节标题原文（如“第一节 重要提示、目录和释义”或“Financial Highlights”），不要小节标题；
        printed_page 填目录上标注的页码。按目录顺序返回；找不到目录时返回空列表。""",
        content="\n\n".join(f"<!-- page {p.number} -->\n{p.content}" for p in candidates),
        response_format=list[_TocEntry],
        examples=[
            (
                "<!-- page 3 -->\n目录\n第一节 重要提示、目录和释义......2\n第二节 公司简介和主要财务指标......6",
                [
                    {"title": "第一节 重要提示、目录和释义", "printed_page": 2},
                    {"title": "第二节 公司简介和主要财务指标", "printed_page": 6},
                ],
            ),
        ],
    )
    entries = agent.chat_parsed(prompt, list[_TocEntry], max_tokens=1024)
    valid = {(e.title.strip(), e.printed_page) for e in entries if e.title.strip() and e.printed_page > 0}
    return [_TocEntry(t, n) for t, n in sorted(valid, key=lambda item: item[1])]


def _pick_chapter_start(title: str, candidates: list[int], page_map: dict[int, Page], agent: Agent) -> int | None:
    """在候选物理页中挑章节正文开始页（只看每页开头文本，返回页码必须在候选内）。"""
    if not candidates:
        return None
    context = "\n\n".join(f"<!-- page {n} -->\n{page_map[n].content[:1200]}" for n in candidates if n in page_map)
    prompt = build_prompt(
        task=f"下面按物理页标记给出若干页的开头内容。选出章节“{title}”正文开始的那一页，返回其页码 N；都不像时返回 0。",
        content=context,
        response_format=int,
        examples=[("<!-- page 74 -->\n第三节 管理层讨论与分析\n一、主要业务", 74)],
    )
    selected = agent.chat_parsed(prompt, int, max_tokens=64)
    return selected if selected in candidates else None


def _is_chapter_start_page(title: str, page_num: int, page_map: dict[int, Page], agent: Agent) -> bool:
    page = page_map.get(page_num)
    if page is None:
        return False
    prompt = build_prompt(
        task=f"判断 <input> 这一页开头是否是章节“{title}”的正文开始（以本页出现该章正文标题为准）。",
        content=page.content[:400],
        response_format=bool,
        examples=[
            (f"# {title}\n正文第一段", True),
            ("上一章末尾文字\n非本章标题", False),
        ],
    )
    return agent.chat_parsed(prompt, bool, max_tokens=32)


def _align_toc_entries(entries: list[_TocEntry], page_count: int, page_map: dict[int, Page], agent: Agent) -> list[tuple[str, int]]:
    """将 (标题, 印刷页码) 对齐为 (标题, 物理起始页码)：先按偏移预测并核对，对不上在附近窗口找；单条对不上跳过。"""
    aligned: list[tuple[str, int]] = []
    prev_start = 0
    offset = 0
    for entry in entries:
        predicted = entry.printed_page + offset
        min_start = prev_start + 1
        lo = max(min_start, predicted - 10)
        hi = min(page_count, predicted + 10)
        start = None
        if prev_start < predicted <= page_count and _is_chapter_start_page(entry.title, predicted, page_map, agent):
            start = predicted
        elif hi >= lo:
            start = _pick_chapter_start(entry.title, list(range(lo, hi + 1)), page_map, agent)
        if start is None or start < min_start or start > page_count:
            continue
        aligned.append((entry.title, start))
        offset = start - entry.printed_page
        prev_start = start
    return aligned


def extract_sections(agent: Agent, pages: list[Page], pdf_path: str | Path | None = None) -> list[Section]:
    """先读 pdf_path 的内嵌书签（直达物理页）；无书签再走 LLM 目录提取与对齐。"""
    if not pages:
        return []
    if pdf_path is not None:
        bookmarks = _read_pdf_bookmarks(pdf_path)
        if bookmarks:
            numbers = {p.number for p in pages}
            aligned = [(t, n) for t, n in bookmarks if n in numbers]
            if aligned:
                return _sections_from_aligned(pages, aligned)
    page_map = {p.number: p for p in pages}
    aligned = _align_toc_entries(_extract_toc_entries(pages, agent), max(page_map), page_map, agent)
    return _sections_from_aligned(pages, aligned)


if __name__ == "__main__":
    from cagent.pipeline.services import ServiceKind, model_services

    # 1. A 股有内嵌书签：期望精确标题与起止页（书签读取是确定性的）
    pdf_bm = Path(".data/cn/002584/2025-04-26_1223321095.PDF")
    expected_bm = [
        ("第一节 重要提示、目录和释义", 2, 6),
        ("第二节 公司简介和主要财务指标", 6, 10),
        ("第三节 管理层讨论与分析", 10, 38),
        ("第四节 公司治理", 38, 59),
        ("第五节 环境和社会责任", 59, 67),
        ("第六节 重要事项", 67, 84),
        ("第七节 股份变动及股东情况", 84, 90),
        ("第八节 优先股相关情况 / 第九节 债券相关情况", 90, 91),
        ("第十节 财务报告", 91, 231),
    ]

    # 2. A 股无内嵌书签：走 LLM 提取目录+对齐，期望章节标题原文与起止页
    pdf_llm = Path(".data/cn/002594/2026-03-28_1225045351.PDF")
    expected_llm = [
        ("第一节 重要提示、目录和释义", 5, 9),
        ("第二节 公司简介和主要财务指标", 9, 13),
        ("第三节 管理层讨论与分析", 13, 56),
        ("第四节 公司治理、环境和社会", 56, 81),
        ("第五节 重要事项", 81, 104),
        ("第六节 股份变动及股东情况", 104, 113),
        ("第七节 债券相关情况", 113, 117),
        ("第八节 财务报告", 117, 268),
    ]

    # 3. 港股 PDF（书签路径）：书签标题与页区间同样是确定性的
    pdf_hk = Path(".data/hk/01211/2026-03-27_2026032703009_c.pdf")
    expected_hk = [
        ("封面", 1, 2),
        ("公司簡介", 2, 3),
        ("目錄", 3, 4),
        ("財務摘要", 4, 7),
        ("公司資料", 7, 9),
        ("主席報告書", 9, 20),
        ("管理層討論與分析", 20, 77),
        ("董事、監事及高級管理層", 77, 87),
        ("企業管治報告", 87, 112),
        ("董事會報告", 112, 129),
        ("監事會", 129, 131),
        ("審計報告", 131, 141),
        ("合併資產負債表", 141, 144),
        ("合併利潤表", 144, 146),
        ("合併股東權益變動表", 146, 148),
        ("合併現金流量表", 148, 151),
        ("資產負債表", 151, 153),
        ("利潤表", 153, 155),
        ("股東權益變動表", 155, 157),
        ("現金流量表", 157, 160),
        ("財務報表附註", 160, 368),
        ("五年財務摘要", 368, 369),
        ("封底", 369, 369),
    ]

    with model_services(ServiceKind.TEXT), Agent() as agent:
        pages_bm = Parser(pdf_bm.with_suffix(".md").read_text(encoding="utf-8")).get_pages()
        sections_bm = extract_sections(agent, pages_bm, pdf_path=pdf_bm)

        pages_llm = Parser(pdf_llm.with_suffix(".md").read_text(encoding="utf-8")).get_pages()
        sections_llm = extract_sections(agent, pages_llm, pdf_path=pdf_llm)

        pages_hk = Parser(pdf_hk.with_suffix(".md").read_text(encoding="utf-8")).get_pages()
        sections_hk = extract_sections(agent, pages_hk, pdf_path=pdf_hk)

    # SDK 公开接口与返回类型检查
    for pages, sections in ((pages_bm, sections_bm), (pages_llm, sections_llm), (pages_hk, sections_hk)):
        assert all(type(p) is Page for p in pages) and all(type(s) is Section for s in sections)
        assert all(type(p) is Page for s in sections for p in s.pages)
        assert all(isinstance(s.title, str) and s.title for s in sections)

    for pages, total in ((pages_bm, 231), (pages_llm, 268), (pages_hk, 369)):
        assert len(pages) == total and [p.number for p in pages] == list(range(1, total + 1))
    actual_bm = [(s.title, min(p.number for p in s.pages), max(p.number for p in s.pages)) for s in sections_bm]
    assert actual_bm == expected_bm, f"书签目录不符: {actual_bm}"

    actual_llm = [(s.title, min(p.number for p in s.pages), max(p.number for p in s.pages)) for s in sections_llm]
    assert actual_llm == expected_llm, f"LLM 对齐目录不符: {actual_llm}"

    actual_hk = [(s.title, min(p.number for p in s.pages), max(p.number for p in s.pages)) for s in sections_hk]
    assert actual_hk == expected_hk, f"港股书签目录不符: {actual_hk}"

    print("PASS: 书签分支、LLM 目录对齐分支、港股书签分支断言全部通过")
