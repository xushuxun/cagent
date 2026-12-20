"""验收：AI 判官只读成品，判断是否符合本节要求。"""

import textwrap
from dataclasses import dataclass
from typing import Annotated

from cagent.core.llm import Agent


@dataclass
class Acceptance:
    passed: Annotated[bool, "成品是否通过本节检查"]
    feedback: Annotated[list[str], "未通过时逐条写出成品原句和具体问题；通过时为空列表"]


def _judge(agent: Agent, prompt: str) -> Acceptance:
    for attempt in range(2):
        verdict = agent.chat_parsed(prompt, Acceptance, max_tokens=512)
        if verdict.passed:
            return verdict
        feedback = [item.strip() for item in verdict.feedback if item.strip()]
        if feedback:
            return Acceptance(False, feedback)
        if attempt == 1:
            raise ValueError(f"验收判官未返回有效反馈：passed={verdict.passed}, feedback={verdict.feedback}")
        prompt += "\n上一次未通过但 feedback 为空，请重新判断；未通过时指出具体原句和问题。"
    raise AssertionError("unreachable")


def accept_business(agent: Agent, content: str) -> Acceptance:
    prompt = textwrap.dedent(f"""
        <task>
        下面是一段公司生意描述。检查它是否按经营过程讲清了公司怎么做生意。
        不合格时指出成品原句和问题；合格时 feedback 为空。
        </task>

        <examples>
        <example>
        <content>某公司向个人消费者销售汽车。公司自产电池等核心部件，采购其他零部件，在自有工厂完成整车制造，再通过经销网络交付。客户为整车销售付款，经营成本主要是原材料、制造、人工和研发。这项生意需要占用存货、应收款和生产设备等经营资产。</content>
        {{"passed": true, "feedback": []}}
        </example>
        <example>
        <content>某公司是行业领先的新能源企业，产品销往一百个国家，拥有强大竞争力，毛利率同比增长。</content>
        {{"passed": false, "feedback": ["“行业领先”“强大竞争力”是评价，“一百个国家”是数量，“毛利率同比增长”是跨年比较。", "读者看不出公司卖什么、怎么交付和收费、成本与资本占用在哪。"]}}
        </example>
        </examples>

        <content>
        {content}
        </content>
    """).strip()
    return _judge(agent, prompt)


def accept_evolution_year(agent: Agent, content: str) -> Acceptance:
    prompt = textwrap.dedent(f"""
        <task>
        下面是一张历年经营决策表中的一行。检查它是否写清管理层当年对行业环境的判断，以及公司当年改变经营路径的重大决策。
        不合格时指出成品原句和问题；合格时 feedback 为空。
        </task>

        <examples>
        <example>
        <content>| 年份 | 管理层对行业大环境的判断 | 当年的重大经营决策 |
        | 2022 | 原材料价格上涨将压缩行业利润。 | 停止燃油车整车生产。 |</content>
        {{"passed": true, "feedback": []}}
        </example>
        <example>
        <content>| 年份 | 管理层对行业大环境的判断 | 当年的重大经营决策 |
        | 2022 | 行业竞争加剧。 | 委托券商进行现金管理。向市场传递管理层信心。 |</content>
        {{"passed": false, "feedback": ["“委托券商进行现金管理”是日常理财，不是改变经营路径的重大决策。", "“向市场传递管理层信心”是对管理层决策的评价，不是经营事实。"]}}
        </example>
        </examples>

        <content>
        {content}
        </content>
    """).strip()
    return _judge(agent, prompt)
