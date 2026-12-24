"""生意模式：白描经营过程，不写财务数字和页码。

python -m cagent.wiki.business --stock 002584
"""

import argparse
from pathlib import Path

from cagent.core.agent_loop import Hooks, TaskSpec, length_check, run_workflow, spec_judge
from cagent.core.document import open_document
from cagent.core.llm import Agent

SELECT_PROMPT = (
    "选择描述公司以下经营事实的章节（含正文章节和相关附注，宁多勿漏）："
    "主要产品或服务、客户类型、生产采购与交付方式、收费定价与结算方式（含收入确认与信用政策）、"
    "主要成本构成、以及存货应收固定资产等经营资产占用。"
)

BUSINESS_SPEC = TaskSpec(
    name="生意模式",
    instructions=(
        "根据年报材料，按一笔生意发生的顺序白描这家公司的生意：卖什么、卖给谁、如何生产和交付、"
        "如何收费、成本花在哪、经营需要占用什么资本。\n"
        "开头用一两句话概览公司主要靠什么、向谁提供什么，随后按经营过程分成 2—4 个短小节，"
        "小节标题自拟并加粗（优先围绕产品客户、生产交付、收费成本、资本占用命名），只输出正文不写总标题。\n"
        "篇幅以把生意过程讲清楚为准（一般 300—600 字，业务简单可更短，不必凑字数），只写经营事实，未披露的方面略去，重点讲主营业务。\n"
        "正文不写具体数值（金额、百分比、吨数等数字），去掉管理层宣传话术；\n"
        "经营资本占用只写存货、应收款、固定资产等经营资产，不写借款、融资、分红或现金流；\n"
        "收费规则按谁购买什么而付钱来讲，收入确认和结算规则未明确披露就不写。"
    ),
    examples=[
        (
            "坏的写法",
            ("某公司是行业领先的新能源企业，汽车收入占八成，产品销往一百个国家，研发人员超过十万名。\n"
             "公司通过融资扩大产能，形成强大的核心竞争力。整体属于重资产、高投入的优质制造企业。"),
        ),
        (
            "好的写法",
            ("某公司向个人消费者销售汽车。公司自产电池等核心部件，采购其他零部件，\n"
             "在自有工厂完成整车制造，再通过经销网络交付。客户为整车销售付款，\n"
             "经营成本主要是原材料、制造、人工和研发。这项生意需要占用存货、应收款和生产设备等经营资产。"),
        ),
    ],
)

JUDGE_SPEC = TaskSpec(
    name="生意模式验收",
    instructions="请检查待检查文本中编号后的各行。只挑出存在下列客观硬违规的行，正常陈述业务事实的行一律视为合格，不要按内容取舍偏好判不合格。",
    criteria=(
        "只有以下三种情况算硬违规：1) 该行出现具体金额、百分比、吨数或中文数字具体数量（如五万个），但“按品种和数量付款”中数量二字不是数值不算违规；"
        "2) 经营资本占用段落里写入借款、融资、分红或现金流（概览和其他段提到融资经营事实不算）；3) 整行都是宣传口号或自我评价，没有任何经营事实。"
        "注意：小节标题行（如加粗标题）不算违规；字数由程序检查，绝不按字数判不合格。"
    ),
)


def build_business_section(agent: Agent, stock_dir: Path) -> str:
    reports = sorted(p for p in stock_dir.iterdir() if p.is_file() and p.suffix.lower() in {".pdf", ".htm", ".html"})
    if not reports:
        raise FileNotFoundError(f"{stock_dir} 没有年报文件，请先下载公告")
    reader = open_document(reports[-1], agent)
    materials = [c.content for c in reader.select_chunks(SELECT_PROMPT)]

    hooks = Hooks(
        check=[
            length_check(150, 900, target_min=350, target_max=550),  # 下限只防异常过短，上限防失控长篇
            spec_judge(JUDGE_SPEC),
        ],
        finish=[lambda text: f"# 生意模式\n\n{text}\n"],
    )
    return run_workflow(agent, BUSINESS_SPEC, materials, hooks, max_turns=3, max_tokens=2048)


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
