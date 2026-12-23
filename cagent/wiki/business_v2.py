"""生意模式（基于 agent_loop 的 Skill / Hooks / run_workflow 与 document.select_chunks 实现）。

python -m cagent.wiki.business_v2 --stock 002584
"""

import argparse
from pathlib import Path

from cagent.core.agent_loop import CheckResult, Hooks, Skill, length_check, run_workflow, skill_judge
from cagent.core.document import open_document
from cagent.core.llm import Agent

SELECT_PROMPT = (
    "选择描述公司以下经营事实的章节（含正文章节和相关附注，宁多勿漏）："
    "主要产品或服务、客户类型、生产采购与交付方式、收费定价与结算方式（含收入确认与信用政策）、"
    "主要成本构成、以及存货应收固定资产等经营资产占用。"
)

BUSINESS_SKILL = Skill(
    name="生意模式",
    instructions=(
        "根据年报材料，按一笔生意发生的顺序白描这家公司的生意：卖什么、卖给谁、如何生产和交付、"
        "如何收费、成本花在哪、经营需要占用什么资本。\n"
        "开头用一两句话概览公司主要靠什么、向谁提供什么，随后按经营过程分成 2—4 个短小节，"
        "小节标题自拟并加粗（优先围绕产品客户、生产交付、收费成本、资本占用命名），只输出正文不写总标题。\n"
        "全文 400—600 字，只写经营事实，未披露的方面略去，重点讲主营业务。\n"
        "正文不写具体数值（金额、百分比、吨数等数字），去掉管理层宣传话术；\n"
        "经营资本占用只写存货、应收款、固定资产等经营资产，不写借款、融资、分红或现金流；\n"
        "收费规则按谁购买什么而付钱来讲，收入确认和结算规则未明确披露就不写。"
    ),
    examples=(
        "坏的写法：某公司是行业领先的新能源企业，汽车收入占八成，产品销往一百个国家，研发人员超过十万名。\n"
        "公司通过融资扩大产能，形成强大的核心竞争力。整体属于重资产、高投入的优质制造企业。\n\n"
        "好的写法：某公司向个人消费者销售汽车。公司自产电池等核心部件，采购其他零部件，\n"
        "在自有工厂完成整车制造，再通过经销网络交付。客户为整车销售付款，\n"
        "经营成本主要是原材料、制造、人工和研发。这项生意需要占用存货、应收款和生产设备等经营资产。"
    ),
)

JUDGE_SKILL = Skill(
    name="生意模式验收",
    instructions=(
        "你是严格的读者验收员。按 <requirements> 的要求检查 <input> 中的草稿是否合格；"
        "不合格时 feedback 写出具体原句和问题，合格时 passed=true 且 feedback 为空字符串。\n"
        "注意：字数是否达标已由程序精确检查，你不要估计字数、不要评论篇幅长短，只检查内容质量、结构与文风；"
        "判不通过时 feedback 必须把每处问题写成完整句子，不能只写半句话或几个词。"
    ),
    criteria=(
        "按一笔生意顺序讲清：卖什么、卖给谁、如何生产和交付、如何收费、成本花在哪、经营资本占用；"
        "开头一两句概览，2—4 个短小节且小节标题加粗，只输出正文；"
        "只写经营事实，未披露环节略去，重点讲主营（非主营次要业务最多一笔带过）；"
        "不写具体数值（金额、百分比、吨数等数字），无宣传口号或评价性句子；"
        "资本占用只写存货、应收款、固定资产等经营资产，不写借款、融资、分红或现金流；未披露结算规则不写。"
    ),
)

JUDGE_EXAMPLES = [
    (
        "某公司是行业领先企业，毛利率约 40%。",
        CheckResult(False, "“行业领先”是宣传评价；正文出现具体比例数值 40%。"),
    ),
    (
        "这项生意需要占用存货和厂房，短期借款约两亿元周转。",
        CheckResult(False, "资本占用部分混入了短期借款融资项目，并出现了金额数值。"),
    ),
    (
        "公司拥有超过五万个产品品种，提供一站式配套服务。",
        CheckResult(False, "“超过五万个”是用中文数字表达的具体数量，违反不写具体数值的要求。"),
    ),
    (
        "某公司向客户销售试剂，在自有工厂生产后按订单交付，成本为原材料和制造人工，占用存货、应收款与设备。",
        CheckResult(True, ""),
    ),
]


def build_business_section(agent: Agent, stock_dir: Path) -> str:
    reports = sorted(p for p in stock_dir.iterdir() if p.is_file() and p.suffix.lower() in {".pdf", ".htm", ".html"})
    if not reports:
        raise FileNotFoundError(f"{stock_dir} 没有年报文件，请先下载公告")
    reader = open_document(reports[-1], agent)
    materials = [c.content for c in reader.select_chunks(SELECT_PROMPT)]

    hooks = Hooks(
        check=[
            length_check(400, 800),
            skill_judge(JUDGE_SKILL, JUDGE_EXAMPLES),
        ],
        finish=[lambda text: f"# 生意模式\n\n{text}\n"],
    )
    return run_workflow(agent, BUSINESS_SKILL, materials, hooks, max_turns=3, max_tokens=2048)


def main() -> None:
    parser = argparse.ArgumentParser(description="生成生意模式（agent_loop 版）")
    parser.add_argument("--stock", required=True)
    parser.add_argument("--market", choices=["cn", "hk", "us"], default="cn")
    parser.add_argument("--root", type=Path, default=Path(".data"))
    args = parser.parse_args()

    with Agent() as agent:
        print(build_business_section(agent, args.root / args.market / args.stock))


if __name__ == "__main__":
    main()
