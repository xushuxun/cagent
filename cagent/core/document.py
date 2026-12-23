"""年报分块读取：返回带起止页码和正文的文本块。

    reader = open_document(path, agent)
    reader.select_chunks()                # 全文所有分块
    reader.select_chunks("合并资产负债表")  # 相关分块

支持两类文件：PDF（读取同名 OCR .md 文本）和 SEC HTML（.htm）。
PDF 的分页与章节目录由 pdf2md 负责；HTML 的页与章节由 sec2md 负责。
切块以目录章节为语义边界：一个块只属于一个章节，绝不跨章拼块。
"""

import argparse
from dataclasses import dataclass
from pathlib import Path

import sec2md
from sec2md.sections import FilingType

from cagent.core import pdf2md
from cagent.core.llm import Agent
from cagent.core.prompt import build_prompt
from cagent.filings.storage import read_index

__all__ = ["Chunk", "DocumentReader", "open_document"]

CHUNK_MAX_TOKENS = 32768


@dataclass(frozen=True)
class Chunk:
    """文本块：起止页码与正文（一个块只属于一个目录章节）。"""

    start_page: int
    end_page: int
    content: str


class DocumentReader:
    """懒加载读取器。构造时不读文件，所有属性先在 __init__ 声明。"""

    def __init__(self, path: Path, agent: Agent):
        self.path: Path = path
        self.agent: Agent = agent
        self._pages: list | None = None
        # 下面两个列表按下标一一对应：第 i 个标题对应第 i 组文本块
        self._section_titles: list[str] | None = None
        self._section_chunks: list[list[Chunk]] | None = None

    def select_chunks(self, prompt: str = "") -> list[Chunk]:
        """返回文本块。prompt 为空返回全部，非空按任务在目录中挑选对应章节的块。

        Workflow（以目录章节为语义单位）：
          加载原文页 self._pages
            → 生成章节目录标题列表 _section_titles 与平行的文本块组 _section_chunks
            → 在每个目录章节内部独立切块（不跨章）
            → prompt 为空：拍平所有块组返回
            → prompt 非空：LLM 从目录标题清单挑 S 编号 → 取出对应下标的块组拼起来返回
        """
        if self._pages is None:
            self._pages = _load_pages(self.path)
        pages = self._pages

        if self._section_titles is None or self._section_chunks is None:
            self._section_titles, self._section_chunks = _build_section_groups(self.path, self.agent, pages)

        if not prompt.strip():
            return [c for group in self._section_chunks for c in group]

        catalog = "\n".join(f"S{i} | {t}" for i, t in enumerate(self._section_titles))
        prompt_text = build_prompt(
            task=prompt.strip() + "\n从 <input> 目录中选出需要阅读的条目 id（如 S0、S3），只返回目录中存在的 id；都不相关时返回空列表。",
            content=catalog,
            response_format=list[str],
        )
        by_id = {f"S{i}": i for i in range(len(self._section_chunks))}
        selected = list(dict.fromkeys(self.agent.chat_parsed(prompt_text, list[str], max_tokens=512)))
        invalid = [cid for cid in selected if cid not in by_id]
        if invalid:
            raise ValueError(f"选择了无效目录 id: {invalid}")
        groups = [self._section_chunks[by_id[cid]] for cid in selected]
        return [c for group in groups for c in group]


def _load_pages(path: Path) -> list:
    if _is_sec_html(path):
        return sec2md.Parser(path.read_text(encoding="utf-8")).get_pages(include_elements=True)
    md_path = path.with_suffix(".md") if path.suffix.lower() == ".pdf" else path
    if not md_path.exists():
        raise FileNotFoundError(f"缺少已解析的 {md_path}，请先运行 OCR")
    return pdf2md.Parser(md_path.read_text(encoding="utf-8")).get_pages()


def _is_sec_html(path: Path) -> bool:
    """是否美股 SEC 年报文件（.htm/.html）；A 股、港股年报走 PDF / OCR .md。"""
    return path.suffix.lower() in {".htm", ".html"}


def _build_section_groups(path: Path, agent: Agent, pages: list) -> tuple[list[str], list[list[Chunk]]]:
    """按各章自带的页列表分组切块：每章独立成组，章内超 token 预算才顺序细分；相邻组共享页只保留首次出现。"""
    titles, page_groups = _load_section_pages(path, agent, pages)
    if not page_groups and pages:
        titles, page_groups = ["全文"], [pages]

    groups: list[list[Chunk]] = []
    seen_pages: set[int] = set()
    for part_pages in page_groups:
        fresh_pages = [p for p in part_pages if p.number not in seen_pages]
        seen_pages.update(p.number for p in fresh_pages)
        tokens = [agent.count_tokens(p.content) for p in fresh_pages]
        sub_groups: list[list] = []
        cur_pages: list = []
        cur_tokens = 0
        for p, tok in zip(fresh_pages, tokens):
            if cur_pages and cur_tokens + tok > CHUNK_MAX_TOKENS:
                sub_groups.append(cur_pages)
                cur_pages, cur_tokens = [], 0
            cur_pages.append(p)
            cur_tokens += tok
        if cur_pages:
            sub_groups.append(cur_pages)
        groups.append([Chunk(pg[0].number, pg[-1].number, "\n\n".join(x.content for x in pg)) for pg in sub_groups])
    return titles, groups


def _sec_filing_type(path: Path) -> FilingType:
    """从 index.jsonl 查 SEC 表单类型；只接受 10-K / 20-F，字面量分支保证类型收窄到 FilingType。"""
    for filing in read_index(path.parent / "index.jsonl"):
        if filing.get("localFile") != path.name:
            continue
        form = filing.get("raw", {}).get("form", "")
        if form == "10-K":
            return "10-K"
        if form == "20-F":
            return "20-F"
    raise ValueError(f"无法从 {path.parent / 'index.jsonl'} 确定 {path.name} 的年报类型")


def _load_section_pages(path: Path, agent: Agent, pages: list) -> tuple[list[str], list[list]]:
    """分别取各来源目录的标题列表和该章包含的页对象列表，不转换页区间数字。"""
    if _is_sec_html(path):
        filing_type = _sec_filing_type(path)
        sections = sec2md.extract_sections(pages, filing_type=filing_type)
        titles = [f"{s.item or ''} {s.item_title or ''}".strip() for s in sections]
    else:
        pdf_path = path if path.suffix.lower() == ".pdf" else None
        sections = pdf2md.extract_sections(agent, pages, pdf_path=pdf_path)
        titles = [s.title for s in sections]
    return titles, [s.pages for s in sections]


def open_document(path: str | Path, agent: Agent) -> DocumentReader:
    return DocumentReader(Path(path), agent)


def main() -> None:
    parser = argparse.ArgumentParser(description="测试文档读取与统一 chunk 索引")
    parser.add_argument("path", nargs="?", type=Path, default=Path(".data/cn/002594/2026-03-28_1225045351.PDF"))
    args = parser.parse_args()

    with Agent() as agent:
        reader = open_document(args.path, agent)
        chunks = reader.select_chunks()
        first_range = (chunks[0].start_page, chunks[0].end_page) if chunks else None
        covered = sum(e - s + 1 for s, e in [(c.start_page, c.end_page) for c in chunks])
        print(f"chunks={len(chunks)} first_range={first_range} approx_covered_page_slots={covered}")


if __name__ == "__main__":
    main()
