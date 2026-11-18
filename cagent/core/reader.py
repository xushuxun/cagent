import json
import re
from collections.abc import Iterable
from dataclasses import asdict, dataclass
from pathlib import Path

from cagent.core.llm import Agent
from cagent.ocr.cli import pdf_to_md

CONTENT_FILE = "content.md"
TOC_FILE = "toc.json"
PAGE_MARKER = re.compile(r"\n?<!-- page (\d+) -->\n")



@dataclass
class Chapter:
    title: str
    start: int
    end: int

    @property
    def pages(self) -> list[int]:
        return list(range(self.start, self.end + 1))


class AnnualReportReader:
    def __init__(self, path: str | Path, agent: Agent):
        self.path = Path(path)
        self.directory = self.path.parent
        self.agent = agent
        self._pages: list[str] = self._load_pages()
        self._toc: list[Chapter] = self._load_toc()

    @property
    def pages(self) -> list[str]:
        return self._pages

    @property
    def page_count(self) -> int:
        return len(self.pages)

    def page(self, number: int) -> str:
        if not 1 <= number <= self.page_count:
            raise ValueError(f"页码 {number} 超出 1—{self.page_count}")
        return self.pages[number - 1]

    def read(self, numbers: Iterable[int]) -> str:
        return "\n\n".join(f"<!-- page {number} -->\n{self.page(number)}" for number in numbers)

    @property
    def toc(self) -> list[Chapter]:
        return self._toc

    def _convert(self) -> None:
        self.directory.mkdir(parents=True, exist_ok=True)
        self.path.with_suffix(".md").write_text(pdf_to_md(self.path), encoding="utf-8")

    def _load_pages(self) -> list[str]:
        content_path = self.path.with_suffix(".md")
        if not content_path.exists():
            self._convert()
        return self._split_pages(content_path.read_text(encoding="utf-8"))

    def _load_toc(self) -> list[Chapter]:
        toc_path = self.directory / TOC_FILE
        if toc_path.exists():
            return [Chapter(**item) for item in json.loads(toc_path.read_text(encoding="utf-8"))]
        chapters = self._extract_toc()
        self.directory.mkdir(parents=True, exist_ok=True)
        toc_path.write_text(json.dumps([asdict(chapter) for chapter in chapters], ensure_ascii=False, indent=2), encoding="utf-8")
        return chapters
        
    def _extract_toc(self) -> list[Chapter]:
        prompt = (
            "从下面的年报页面中提取目录。每页开头有 <!-- page N -->。\n"
            '只输出 JSON：{"entries":[{"title":"章节标题","printed_page":印刷页码}]}。\n'
            "只收录目录实际列出的章节，不补全，不输出正文标题。\n\n" + self.read(range(1, min(12, self.page_count) + 1))
        )
        entries = self.agent.chat_json(prompt, 1024).get("entries", [])
        found = []
        previous = 0
        for entry in entries:
            title = str(entry.get("title", "")).strip()
            printed_page = int(entry.get("printed_page", 0))
            if not title or printed_page <= 0:
                continue
            candidates = list(range(max(1, printed_page - 4), min(self.page_count, printed_page + 4) + 1))
            prompt = (
                f"章节标题：{title}\n\n"
                + self.read(candidates)
                + '\n\n哪一页是正文中该章节标题所在的页？只输出 JSON：{"physical_page": 页码}；找不到时输出 0。'
            )
            page = int(self.agent.chat_json(prompt, 64).get("physical_page", 0))
            if page in candidates and page > previous:
                found.append((title, page))
                previous = page
        chapters = []
        for index, (title, start) in enumerate(found):
            end = found[index + 1][1] - 1 if index + 1 < len(found) else self.page_count
            chapters.append(Chapter(title, start, end))
        return chapters


    @staticmethod
    def _split_pages(content: str) -> list[str]:
        chunks = PAGE_MARKER.split(content)
        if chunks[0].strip():
            raise ValueError(f"{CONTENT_FILE} 在第一页标签前包含其他内容")
        pages = []
        for expected, (marker, page) in enumerate(zip(chunks[1::2], chunks[2::2], strict=True), start=1):
            if int(marker) != expected:
                raise ValueError(f"{CONTENT_FILE} 页码标记不连续")
            pages.append(page.strip())
        return pages


if __name__ == "__main__":
    pdf_path = Path(".data/cn/002594/2026-03-28_1225045351.PDF")
    with Agent() as agent:
        reader = AnnualReportReader(pdf_path, agent)
        print(f"{reader.page_count} 页，{len(reader.toc)} 个章节")
        for chapter in reader.toc:
            print(f"{chapter.start:>3}-{chapter.end:<3} {chapter.title}")
