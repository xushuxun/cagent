"""生意模式：读最新年报，白描客户、产品、收入来源、成本去向和经营流程。

不写财务数字，不标页码。
"""

import argparse
import textwrap
from pathlib import Path

from cagent.core.chunk import PdfReader
from cagent.core.document_qa import generate_answer_from_long_document
from cagent.core.llm import Agent


def describe_business(agent: Agent, reader: PdfReader, pages: list[int]) -> str:
    """根据年报相关章节，白描当前的生意过程。"""
    template = textwrap.dedent("""
        <annual-report>
        {document}
        </annual-report>

        你在阅读一份上市公司年报，只说明生意是怎么做的。
        讲清客户、产品或服务、收入来源、成本去向、研发采购生产销售交付流程、上下游关系，以及区域和渠道结构。
        按披露内容白描，去掉管理层的宣传话术，不写财务数字，不标页码。全文控制在 600 字以内。
    """).strip()
    return generate_answer_from_long_document(agent, reader, pages, template)


def build_business_section(agent: Agent, stock_dir: Path) -> str:
    """选取最新年报，返回《生意模式》Markdown。"""
    annual_reports = sorted(stock_dir.glob("*.pdf", case_sensitive=False))
    if not annual_reports:
        raise FileNotFoundError(f"{stock_dir} 没有年报 PDF，请先下载公告")
    reader = PdfReader(annual_reports[-1], agent)
    pages = reader.select_relevant_physical_pages(textwrap.dedent("""
        选择公司介绍、主要业务、行业情况、管理层讨论和风险因素，用于理解生意模式。
        排除财务报告。
    """).strip())
    return describe_business(agent, reader, pages)


def main() -> None:
    parser = argparse.ArgumentParser(description="生成生意模式")
    parser.add_argument("--stock", required=True)
    parser.add_argument("--market", choices=["cn", "hk"], default="cn")
    parser.add_argument("--root", type=Path, default=Path(".data"))
    args = parser.parse_args()

    with Agent() as agent:
        print(build_business_section(agent, args.root / args.market / args.stock))


if __name__ == "__main__":
    main()
