"""历年经营决策（基于 agent_loop 的 TaskSpec / Hooks / run_workflow 重构）。

python -m cagent.wiki.evolution --stock 002584 --latest
"""

import argparse
from pathlib import Path

from cagent.core.agent_loop import Hooks, TaskSpec, length_check, run_workflow, spec_judge
from cagent.core.document import DocumentReader, open_document
from cagent.core.llm import Agent

SELECT_PROMPT = (
    "选择披露公司当年经营环境、行业趋势、主要业务经营情况、重大投资扩产并购、业务转型与重要经营事项的章节。"
    "排除财务报表附注、会计政策细节和纯董监高履历章节。"
)

VIEW_SPEC = TaskSpec(
    name="管理层环境判断",
    instructions=(
        "提取本年管理层对宏观经济、行业趋势、政策、技术和竞争格局的判断。\n"
        "每项一行，每条一句话简短（30 字左右），挑最重要的 3—6 条（重大判断少就写 2—3 条，不凑条数）；"
        "只输出条目本身，不加序号、标题或说明；不写具体数值，不评价管理层。"
    ),
    examples=[
        ("好的写法", "新能源汽车已从政策驱动转向市场拉动。\n原材料价格上涨将压缩行业利润。\n智能驾驶成为汽车竞争焦点。"),
        ("坏的写法", "公司推出高端品牌，品牌影响力持续扩大。\n公司新能源汽车销量大幅增长。"),
    ],
)

VIEW_JUDGE_SPEC = TaskSpec(
    name="管理层环境判断验收",
    instructions="请逐行检查编号后的待检查文本，找出不符合下方标准的行。",
    criteria=(
        "合格行：管理层对宏观、行业、政策、技术或竞争格局的判断观点。"
        "不合格行：公司自身产品动作（如推出品牌）、公司实力宣传口号、含百分比或金额等具体数值的行、带序号或标题的行。"
    ),
)

DECISIONS_SPEC = TaskSpec(
    name="重大经营决策",
    instructions=(
        "提取本年管理层改变公司经营路径的重大经营决策。\n"
        "每项一行，每条一句话简短（30 字左右），挑最重要的 3—6 条（当年重大决策少就写 2—3 条，不凑条数）；"
        "只写动作和对象（如投建什么基地、收购或停售什么业务），不写具体百分比或金额数值，未披露结果就不写结果；"
        "只输出条目本身，不加序号、标题或说明。"
    ),
    examples=[
        ("好的写法", "停止燃油车整车生产。\n全资投建泰国海外乘用车工厂。\n收购捷普移动电子制造业务。"),
        ("坏的写法", "委托券商进行现金管理。\n发布全新汽车品牌标识。\n调整公司债券票面利率并实施投资者回售。"),
    ],
)

DECISIONS_JUDGE_SPEC = TaskSpec(
    name="重大经营决策验收",
    instructions="请逐行检查编号后的待检查文本，找出不符合下方标准的行。",
    criteria=(
        "属于重大经营决策的合格行：建设或扩产具体业务产线/项目/基地、新设子公司或经营主体、收购或出售子公司与股权资产、"
        "停售或退出某业务、明确收缩或扩张具体业务板块。"
        "不合格应指出的行：委托理财与现金管理、债券发行兑付与利率调整、品牌标识或形象宣传、一般战略合作签约、"
        "会计政策变更、无具体业务对象的口号表态；带百分比或金额等具体数值的行；带序号或标题的行。"
    ),
)


def _extract_report_year(agent: Agent, reader: DocumentReader) -> int:
    cover_text = reader.select_chunks()[0].content[:3000]
    prompt = f"从下面年报封面文字识别报告年度（例如封面写 2025 年年度报告则填 2025），不要用公告日期。\n封面文字：\n{cover_text}"
    return agent.chat_parsed(prompt, int, max_tokens=64)


def _render_cell(text: str) -> str:
    return "<br>".join(line.strip() for line in text.splitlines() if line.strip()) or "—"


def generate_evolution_section(agent: Agent, stock_dir: Path, latest: bool = False) -> str:
    """逐年提取管理层环境判断与重大经营决策，组装成时间线表格。"""
    annual_reports = sorted(p for p in stock_dir.iterdir() if p.is_file() and p.suffix.lower() in {".pdf", ".htm", ".html"})
    if latest:
        annual_reports = annual_reports[-1:]
    if not annual_reports:
        raise FileNotFoundError(f"{stock_dir} 没有年报文件，请先下载公告")

    rows = [
        "# 历年经营决策\n",
        "| 年份 | 管理层对行业大环境的判断 | 当年的重大经营决策 |",
        "|---|---|---|",
    ]
    for report in annual_reports:
        reader = open_document(report, agent)
        year = _extract_report_year(agent, reader)
        materials = [c.content for c in reader.select_chunks(SELECT_PROMPT)]

        view = run_workflow(
            agent,
            VIEW_SPEC,
            materials,
            Hooks(check=[length_check(30, 380, target_min=100, target_max=200), spec_judge(VIEW_JUDGE_SPEC)]),
            max_turns=3,
            max_tokens=1024,
        )
        decisions = run_workflow(
            agent,
            DECISIONS_SPEC,
            materials,
            Hooks(check=[length_check(30, 460, target_min=100, target_max=240), spec_judge(DECISIONS_JUDGE_SPEC)]),
            max_turns=3,
            max_tokens=1024,
        )
        rows.append(f"| {year} | {_render_cell(view)} | {_render_cell(decisions)} |")

    return "\n".join(rows)


def main() -> None:
    parser = argparse.ArgumentParser(description="生成历年经营演变与决策")
    parser.add_argument("--stock", required=True)
    parser.add_argument("--market", choices=["cn", "hk", "us"], default="cn")
    parser.add_argument("--root", type=Path, default=Path(".data"))
    parser.add_argument("--latest", action="store_true", help="只处理最新一份年报，便于快速测试")
    args = parser.parse_args()

    with Agent() as agent:
        print(generate_evolution_section(agent, args.root / args.market / args.stock, latest=args.latest))


if __name__ == "__main__":
    main()
