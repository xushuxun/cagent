"""Skill / Hook / Tool 与两层 Loop 的轻量抽象。

外层 run_workflow：生成 → 强制 check hooks → 带反馈修订的固定轮数循环（写作、提取类任务）。
内层 run_agent_loop：模型按需自主调用 tools 的工具循环（需要在分析过程中自主补读材料时使用）。
"""

import json
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Annotated, Any

from cagent.core.llm import Agent
from cagent.core.prompt import build_prompt

__all__ = [
    "CheckResult",
    "Hooks",
    "Skill",
    "Tool",
    "length_check",
    "run_agent_loop",
    "run_workflow",
    "skill_judge",
]


@dataclass(frozen=True)
class Skill:
    """可复用的任务规范：写作/提取指令、验收标准与可选 fewshot 文本。"""

    name: str
    instructions: str  # 任务要求；在写作 Skill 中作生成指令，在判官 Skill 中作判官任务说明
    criteria: str = ""  # 判官验收标准（skill_judge 使用）；为空时复用 instructions
    examples: str = ""  # fewshot 文本：写作 Skill 放范文/反例，判官 Skill 放 <draft> + JSON 判定示例


@dataclass(frozen=True)
class CheckResult:
    passed: Annotated[bool, "成品是否通过验收"]
    feedback: Annotated[str, "未通过时的具体问题和修改建议；通过时为空字符串"] = ""


# 检查钩子统一签名：(agent, 草稿) -> 检查结果（由 run_workflow 传入自己的 agent）；finish 只做纯文本收尾
CheckFn = Callable[[Agent, str], CheckResult]
FinishFn = Callable[[str], str]


@dataclass
class Hooks:
    """生命周期钩子：check 按列表顺序执行（前者不过则不再跑后面的贵检查），finish 按顺序收尾。"""

    check: list[CheckFn] = field(default_factory=list)
    finish: list[FinishFn] = field(default_factory=list)


def length_check(min_chars: int, max_chars: int) -> CheckFn:
    """纯 Python 字数检查（零模型开销），放在 LLM 验收判官前面。"""

    def check(_agent: Agent, text: str) -> CheckResult:
        # 只计可见字符（不计空白与 Markdown 加粗/标题符号），与读者直观字数一致
        n = sum(1 for ch in text if not ch.isspace() and ch not in ("*", "#"))
        if min_chars <= n <= max_chars:
            return CheckResult(True)
        target = (min_chars + max_chars) // 2
        if n > max_chars:
            return CheckResult(False, f"当前正文约 {n} 字，超出 {max_chars} 字上限；请删减约 {n - target} 字，压到 {min_chars + 30}—{target} 字左右，直接删减少数形容词、次要细节和重复表述。")
        return CheckResult(False, f"当前正文约 {n} 字，不足 {min_chars} 字下限；请补充约 {target - n} 字已有事实细节，写到 {target}—{max_chars - 30} 字左右。")

    return check


def skill_judge(skill: Skill, examples: list[tuple[str, CheckResult]] | None = None) -> CheckFn:
    """把声明式判官 Skill 包装成验收钩子：内部用 build_prompt + 单次 chat_parsed，业务模块只声明数据。"""

    examples = examples or []

    def check(agent: Agent, draft: str) -> CheckResult:
        requirements = (skill.criteria or skill.instructions).strip()
        task = f"{skill.instructions.strip()}\n\n<requirements>\n{requirements}\n</requirements>"
        prompt = build_prompt(
            task=task,
            content=draft,
            response_format=CheckResult,
            examples=[(ex_input, ex_out) for ex_input, ex_out in examples],
        )
        verdict = agent.chat_parsed(prompt, CheckResult, max_tokens=512)
        if not verdict.passed and not verdict.feedback.strip():
            raise ValueError(f"判官 {skill.name} 判定不通过但未给出 feedback")
        return verdict

    return check


def _draft_once(agent: Agent, template: str, materials: list[str], feedback: str, max_tokens: int) -> str:
    """对选好的材料起草：首块完整回答，后续块只补充改变原答案的新信息，最后合并。"""
    fb = feedback or "无"

    def render(chunk: str) -> str:
        return template.replace("{document}", chunk).replace("{feedback}", fb)

    answers: list[str] = []
    for index, chunk in enumerate(materials):
        prompt = render(chunk)
        if index == 0:
            prompt += "\n\n这是文档的第一块，请根据现有内容尽量完整地回答。"
        elif answers:
            prev = "\n\n".join(f"<answer>\n{a}\n</answer>" for a in answers)
            prompt += (
                f"\n\n以下是前面已累计的答案：\n{prev}\n"
                "参照已有答案，只补充当前块中会实质改变原答案的新信息；不要重复或改写已有答案，没有新信息时留空。"
            )
        answer = agent.chat_text(prompt, max_tokens=max_tokens)
        if answer:
            answers.append(answer)
        elif index == 0:
            raise ValueError("首块起草返回空内容")

    if len(answers) == 1:
        return answers[0]
    if not answers:
        return ""
    merged_input = "\n\n".join(f"<answer>\n{a}\n</answer>" for a in answers)
    merge_prompt = template.replace("{document}", "").replace("{feedback}", fb) + (
        f"\n\n以下是根据文档不同部分分别得到的答案：\n{merged_input}\n"
        "合并这些答案，只保留完成原始任务所必需的内容，不得加入草稿之外的新事实或突破原任务篇幅限制。只输出合并后正文。"
    )
    return agent.chat_text(merge_prompt, max_tokens=max_tokens)


def run_workflow(
    agent: Agent,
    skill: Skill,
    materials: list[str],
    hooks: Hooks,
    max_turns: int = 3,
    max_tokens: int = 2048,
) -> str:
    """外层修订 Loop：每轮生成草稿后按序跑 check hooks，全过则跑 finish hooks 返回；失败带反馈修订至 max_turns 上限。"""
    if not materials:
        raise ValueError(f"任务 {skill.name} 的输入材料为空")

    parts = [f"<task>\n{skill.instructions.strip()}\n</task>"]
    if skill.examples.strip():
        parts.append(f"<examples>\n{skill.examples.strip()}\n</examples>")
    template = "\n\n".join(parts) + "\n\n<document>\n{document}\n</document>\n\n<feedback>\n{feedback}\n</feedback>"

    attempts: list[str] = []
    draft = ""
    fail_msg = ""
    for turn in range(1, max_turns + 1):
        if turn == 1:
            draft = _draft_once(agent, template, materials, "", max_tokens)
        else:
            # 后续轮基于上一稿定向修订，不推倒重写也不重读材料，避免字数/结构振荡
            revise_prompt = (
                "<task>按 <feedback> 修改 <draft> 草稿：只修正被指出的问题，其余合格句子和事实保持不变，"
                "不新增原草稿之外的信息；按精确字数提示调整篇幅。</task>\n\n"
                f"<requirements>\n{skill.instructions.strip()}\n</requirements>\n\n"
                f"<draft>\n{draft}\n</draft>\n\n<feedback>\n{fail_msg}\n</feedback>"
            )
            draft = agent.chat_text(revise_prompt, max_tokens=max_tokens)

        if not draft.strip():
            fail_msg = "草稿内容为空"
            attempts.append(f"第{turn}轮：{fail_msg}")
            continue

        fail_msg = ""
        for check in hooks.check:
            result = check(agent, draft)
            if not result.passed:
                fail_msg = result.feedback or "未通过检查"
                break  # 前面的硬检查未过，不再浪费后续 LLM 验收调用

        if not fail_msg:
            for finish in hooks.finish:
                draft = finish(draft)
            return draft

        attempts.append(f"第{turn}轮：{fail_msg}")

    raise ValueError(
        f"任务 {skill.name} 在 {max_turns} 轮内未通过检查：\n"
        + "\n".join(attempts)
        + f"\n最后草稿：\n{draft}\n日志：{agent.log_path}"
    )


@dataclass(frozen=True)
class Tool:
    """模型可自主调用的原子工具：名称、说明、JSON Schema 参数与执行函数。"""

    name: str
    description: str
    parameters: dict[str, Any]
    handler: Callable[..., Any]

    def to_schema(self) -> dict[str, Any]:
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": self.parameters,
            },
        }


def run_agent_loop(
    agent: Agent,
    prompt: str,
    tools: list[Tool],
    max_steps: int = 8,
    max_tokens: int = 4096,
) -> str:
    """内层工具调用 Loop：模型发起 tool_calls 时由程序执行并回传结果；模型直接给出文本回复时结束。

    安全约束：必须有 max_steps 硬上限；模型调用未声明的工具或参数非 JSON 时直接抛错暴露。
    """
    if not tools:
        raise ValueError("run_agent_loop 至少需要一个 Tool")

    tool_map = {t.name: t for t in tools}
    schemas = [t.to_schema() for t in tools]
    messages: list[dict[str, Any]] = [{"role": "user", "content": prompt}]

    for _ in range(max_steps):
        response = agent.chat(messages=messages, tools=schemas, max_tokens=max_tokens)
        message = response["choices"][0]["message"]
        tool_calls = message.get("tool_calls") or []

        if not tool_calls:
            text = str(message.get("content") or "").strip()
            if text:
                return text
            messages.append({"role": "user", "content": "请基于已获取的材料给出结论，或继续调用工具补读。"})
            continue

        messages.append({"role": "assistant", "content": message.get("content") or "", "tool_calls": tool_calls})
        for call in tool_calls:
            name = call["function"]["name"]
            if name not in tool_map:
                raise ValueError(f"模型调用了未声明的工具: {name}")
            arguments = json.loads(call["function"].get("arguments") or "{}")
            output = tool_map[name].handler(**arguments)
            messages.append({"role": "tool", "tool_call_id": call["id"], "content": str(output)})

    raise ValueError(f"内层工具循环超过最大步数 {max_steps} 仍未结束")
