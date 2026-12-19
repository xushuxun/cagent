"""定位各年报中的财务报表章节，供调试验证。"""

import argparse
from pathlib import Path

from cagent.core.llm import Agent
from cagent.core.pdf_document import PdfDocumentReader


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


if __name__ == "__main__":
    main()
