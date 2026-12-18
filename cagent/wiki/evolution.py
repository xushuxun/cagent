"""逐年识别报告年度，分别提取管理层观点与重大经营决策。"""

import argparse
import textwrap
from pathlib import Path

from cagent.core.document import DocumentReader, DocumentSection, open_document
from cagent.core.document_qa import generate_answer_from_long_document
from cagent.core.llm import Agent


def extract_report_year(agent: Agent, reader: DocumentReader) -> int:
    """从年报封面识别报告年度，不使用公告日期。"""
    prompt = '从年报封面识别报告年度，不要使用公告日期。例如封面写“2021 年年度报告”，应输出 {"value": 2021}。\n\n' + reader.read_opening()
    return agent.chat_parsed(prompt, int)


def extract_management_view(agent: Agent, reader: DocumentReader, sections: list[DocumentSection]) -> str:
    """单独提取管理层对经营环境的判断。"""
    template = textwrap.dedent("""
        <annual-report>
        {document}
        </annual-report>

        <task>
        只提取本年管理层对宏观经济、行业、政策、技术和竞争格局的观点，不提取经营决策或业务数据。
        </task>

        <requirements>
        每项一行，每条不超过 30 字，最终输出不超过 200 字，只写与主营业务直接相关、足以影响经营判断的外部环境变化。
        其他行业动态、一般行业背景和业绩宣传不写；标题、编号、提取说明、修改说明或评价过程不写。
        保留管理层原意和年度语境，不写成客观事实或模型预测，不评价管理层。
        不写金额、比例、人数、产量等具体数字，只写判断本身。
        </requirements>

        <examples>
        <good-case>
        新能源汽车已从政策驱动转向市场拉动。
        原材料价格上涨将压缩行业利润。
        </good-case>

        <bad-case>
        管理层认为行业竞争将加剧。
        </bad-case>
        </examples>
    """).strip()
    return generate_answer_from_long_document(agent, reader, sections, template, max_tokens=512)


def extract_major_decisions(agent: Agent, reader: DocumentReader, sections: list[DocumentSection]) -> str:
    """单独提取改变经营路径的重大决策。"""
    template = textwrap.dedent("""
        <annual-report>
        {document}
        </annual-report>

        <task>
        只提取本年管理层的重大经营决策，不提取宏观或行业观点。
        重大决策限于进入或退出业务、重大产能建设、收购出售、融资还债、分红回购及其他会改变经营路径的动作。
        </task>

        <requirements>
        每项一行，每条不超过 30 字，最终输出不超过 300 字，只写改变业务结构、产能布局、资本结构或长期经营路径的决策。
        一般理财、资产管理、普通人事和日常经营事项不写；未披露结果就不写结果。
        不写背景、分析、标题、编号、提取说明、修改说明或评价过程。
        不推测，不评价管理层。决策只写动作、对象和直接结果。
        不写金额、比例、人数、产量等具体数字，只写动作、对象和直接结果。
        </requirements>

        <examples>
        <good-case>
        停止燃油车生产。
        终止半导体分拆。
        </good-case>

        <bad-case>
        与荣耀共建车机生态，与美的整合智能汽车与家居，与港科大成立联合实验室。
        委托中信证券资管。
        对全资子公司增资。
        授权管理层申请融资。
        统一采用中国企业会计准则编制财务报表。
        </bad-case>
        </examples>
    """).strip()
    return generate_answer_from_long_document(agent, reader, sections, template, max_tokens=512)


def compact_cell(agent: Agent, text: str, max_chars: int = 200) -> str:
    """把单元格压缩到限定长度，避免长文档累积造成巨型表格。"""
    while len(text) > max_chars:
        previous = text
        prompt = textwrap.dedent(f"""
            以下表格单元格有 {len(text)} 字，压缩到 160 字以内。
            只保留能改变经营路径的决策或最重要的管理层判断，删除一般经营细节、宣传、背景铺陈和重复内容。
            不写金额、比例、人数、产量等具体数字。
            每项一行，不写标题、编号或提取说明。
            <draft>
            {text}
            </draft>
        """).strip()
        text = agent.chat_text(prompt)
        if not text:
            raise ValueError("单元格压缩结果为空")
        if len(text) >= len(previous):
            return previous
    return text


def render_cell(text: str) -> str:
    """把模型返回的多项短文本拼成一个表格单元格。"""
    return "<br>".join(line.strip() for line in text.splitlines() if line.strip()) or "—"


def generate_evolution_section(agent: Agent, stock_dir: Path, latest: bool = False) -> str:
    """按年份、管理层观点、重大决策的顺序逐年提取并装配。"""
    annual_reports = sorted(path for path in stock_dir.iterdir() if path.is_file() and path.suffix.lower() in {".pdf", ".htm", ".html"})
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
        year = extract_report_year(agent, reader)

        sections = reader.select_relevant_sections(
            textwrap.dedent("""
            选择行业情况、管理层讨论、主要业务、投资、重要事项、公司治理和股东变动相关章节，用于同时提取管理层环境判断和重大经营决策。
            排除财务报告中的报表附注。
        """).strip()
        )
        view = extract_management_view(agent, reader, sections)
        decisions = extract_major_decisions(agent, reader, sections)

        rows.append(f"| {year} | {render_cell(compact_cell(agent, view))} | {render_cell(compact_cell(agent, decisions))} |")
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
