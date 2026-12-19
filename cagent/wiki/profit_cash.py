"""定位各年报中的财务报表章节，供调试验证。"""

import argparse
from dataclasses import dataclass
from pathlib import Path

from cagent.core.llm import Agent
from cagent.core.pdf_document import PdfDocumentReader


@dataclass(frozen=True)
class StatementPages:
    income_statement: list[int]
    cash_flow_statement: list[int]


def main() -> None:
    parser = argparse.ArgumentParser(description="定位一家公司各年报的财务报表章节")
    parser.add_argument("--stock", required=True)
    parser.add_argument("--market", choices=["cn", "hk"], default="cn")
    parser.add_argument("--root", type=Path, default=Path(".data"))
    args = parser.parse_args()

    stock_dir = args.root / args.market / args.stock
    reports = sorted(path for path in stock_dir.iterdir() if path.is_file() and path.suffix.lower() == ".pdf")
    if not reports:
        raise FileNotFoundError(f"{stock_dir} 没有年报文件")

    with Agent() as agent:
        for report in reports:
            reader = PdfDocumentReader(report, agent)
            sections = reader.select_sections("选择包含合并财务报表的财务报告章节；目录单独列出合并财务报表时，选择对应章节。")
            print(report.name)
            for section in sections:
                chapter = reader.toc[section.index]
                print(f"  index={section.index} | {section.title} | pages={chapter.start}-{chapter.end}")

                # candidates = chapter.pages[:24]
                # prompt = textwrap.dedent(f"""
                #     <annual-report-pages>
                #     {reader.read_physical_pages_with_markers(candidates)}
                #     </annual-report-pages>

                #     找出合并利润表和合并现金流量表正文所在的物理页码，包含表格续页。
                #     只从输入页面中选择，不选择母公司报表、财务摘要、目录或附注。
                # """).strip()
                # located = agent.chat_parsed(prompt, StatementPages, max_tokens=256)
                # income_pages = [page for page in located.income_statement if page in candidates]
                # cash_pages = [page for page in located.cash_flow_statement if page in candidates]
                # print(f"    income_statement={income_pages} | cash_flow_statement={cash_pages}")


if __name__ == "__main__":
    main()
