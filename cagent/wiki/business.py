"""生意模式：白描经营过程，不写财务数字和页码。"""

import argparse
import textwrap
from pathlib import Path

from cagent.core.document import open_document
from cagent.core.document_qa import generate_answer_from_long_document
from cagent.core.llm import Agent
from cagent.wiki.acceptance import accept_business


def _generate_business(agent: Agent, reader, sections, template: str, feedback: str) -> str:
    business = generate_answer_from_long_document(agent, reader, sections, template, feedback=feedback or "无")

    # 结构与内容分开处理：这里只重排已有事实，不让模型继续补充年报内容。
    structure_prompt = textwrap.dedent(f"""
        以下是生意模式内容草稿：
        <draft>
        {business}
        </draft>

        只做结构改写。开头用一两句话概括公司主要靠什么、向谁提供什么。
        随后按实际经营过程分成 2—4 个短小节，标题根据本节内容自拟，每节聚焦一个核心问题。
        小节标题加粗，使用简短书面语，优先围绕产品客户、生产交付、收费成本、资本占用等经营环节命名，可按业务特点调整；不用问句或宣传语。
        内容关联紧密的可以合并，未披露或不重要的环节不写，不按年报目录或业务板块命名。
        不改变事实，不增加数字、评价或宣传，不重复内容。全文 400—600 字，只输出正文，不写总标题。
    """).strip()
    business = agent.chat_text(structure_prompt)
    if not business:
        raise ValueError("生意模式结构改写结果为空")

    while len(business) > 800:
        prompt = textwrap.dedent(f"""
            以下生意模式正文有 {len(business)} 字，超过限制：
            <draft>
            {business}
            </draft>

            压缩为 400—600 字，保留一两句概览和 2—4 个标题自拟的短小节。
            删除次要业务展开、评价和宣传，不加入新事实，不写其他标题。
        """).strip()
        business = agent.chat_text(prompt)
        if not business:
            raise ValueError("生意模式压缩结果为空")
    return business


def build_business_section(agent: Agent, stock_dir: Path) -> str:
    """读取最新年报并生成生意过程白描。"""
    annual_reports = sorted(path for path in stock_dir.iterdir() if path.is_file() and path.suffix.lower() in {".pdf", ".htm", ".html"})
    if not annual_reports:
        raise FileNotFoundError(f"{stock_dir} 没有年报文件，请先下载公告")
    reader = open_document(annual_reports[-1], agent)
    sections = reader.select_sections(
        textwrap.dedent("""
        选择公司介绍、主要业务、行业情况、管理层讨论和风险因素，用于理解生意模式。
        排除财务报告。
    """).strip()
    )
    template = textwrap.dedent("""
        <annual-report>
        {document}
        </annual-report>

        <task>
        按一笔生意的发生顺序讲清：卖什么、卖给谁、如何生产和交付、如何收费、成本花在哪、经营需要占用什么资本。
        如何收费指谁因购买什么而付钱、按什么方式收费；收入确认和结算规则未明确披露就不写。
        资本占用只指存货、应收、固定资产等经营资产，不写融资和分红。
        </task>

        <requirements>
        全文 400—600 字，只输出内容草稿，不写标题或小节，结构由后续步骤处理。
        多业务公司优先讲主要业务，其他业务简要带过；年报未披露的方面略去。
        不按业务板块罗列，不罗列品牌、技术项目、合作事项和经营里程碑。
        去掉管理层宣传话术，不写任何金额、比例或数量，不标页码。
        </requirements>

        <reader-feedback>
        {feedback}
        </reader-feedback>

        <examples>
        坏的写法：某公司是行业领先的新能源企业，汽车收入占八成，产品销往一百个国家，研发人员超过十万名。
        公司通过融资扩大产能，形成强大的核心竞争力。整体属于重资产、高投入的优质制造企业。

        好的写法：某公司向个人消费者销售汽车。公司自产电池等核心部件，采购其他零部件，
        在自有工厂完成整车制造，再通过经销网络交付。客户为整车销售付款，
        经营成本主要是原材料、制造、人工和研发。这项生意需要占用存货、应收款和生产设备等经营资产。
        </examples>
    """).strip()

    feedback = ""
    attempts = []
    business = ""
    for attempt in range(1, 4):
        business = _generate_business(agent, reader, sections, template, feedback)
        verdict = accept_business(agent, business)
        if verdict.passed:
            return f"# 生意模式\n\n{business}\n"
        attempts.append(f"第{attempt}轮：{'；'.join(verdict.feedback)}")
        feedback = "上次成品未通过读者验收，重新阅读年报后只修正以下问题：\n" + "\n".join(f"- {item}" for item in verdict.feedback)
    raise ValueError("生意模式验收未通过：\n" + "\n".join(attempts) + f"\n最后被拒内容：\n{business}\n日志：{agent.log_path}")


def main() -> None:
    parser = argparse.ArgumentParser(description="生成生意模式")
    parser.add_argument("--stock", required=True)
    parser.add_argument("--market", choices=["cn", "hk", "us"], default="cn")
    parser.add_argument("--root", type=Path, default=Path(".data"))
    args = parser.parse_args()

    with Agent() as agent:
        print(build_business_section(agent, args.root / args.market / args.stock))


if __name__ == "__main__":
    main()
