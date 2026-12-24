"""TaskSpec / Hook 与外层工作流修订 Loop 的轻量抽象。

run_workflow：首轮读材料起草 → 强制 check hooks → 基于上一稿按反馈修订，固定 max_turns 轮上限。
"""

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Annotated

from cagent.core.llm import Agent

__all__ = [
    "CheckResult",
    "Hooks",
    "TaskSpec",
    "length_check",
    "run_workflow",
    "spec_judge",
]


@dataclass(frozen=True)
class TaskSpec:
    """任务规格：任务指令、判据与可选写作示例。"""

    name: str
    instructions: str  # 任务要求（写作或验收的指令说明）
    criteria: str = ""  # 判官验收标准（spec_judge 使用）；为空时复用 instructions
    examples: list[tuple[str, str]] = field(default_factory=list)  # 写作示例：(标签, 范文文本)


@dataclass(frozen=True)
class CheckResult:
    passed: bool
    feedback: str = ""


@dataclass(frozen=True)
class _LineJudgement:
    passed: Annotated[bool, "所有行都符合标准为 true，存在违规行为为 false"]
    bad_lines: Annotated[list[int], "违反标准的行号（从 1 开始的整数）列表；全部合格时为空列表"]


# 检查钩子统一签名：(agent, 草稿) -> 检查结果（由 run_workflow 传入自己的 agent）；finish 只做纯文本收尾
CheckFn = Callable[[Agent, str], CheckResult]
FinishFn = Callable[[str], str]


@dataclass
class Hooks:
    """生命周期钩子：check 按列表顺序执行（前者不过则不再跑后面的贵检查），finish 按顺序收尾。"""

    check: list[CheckFn] = field(default_factory=list)
    finish: list[FinishFn] = field(default_factory=list)


def length_check(min_chars: int, max_chars: int, target_min: int | None = None, target_max: int | None = None) -> CheckFn:
    """纯 Python 字数检查：min/max 为硬门槛，纠偏时引导回到 target_min—target_max 目标区间。"""

    t_min = target_min if target_min is not None else min_chars
    t_max = target_max if target_max is not None else max_chars
    t_mid = (t_min + t_max) // 2

    def check(_agent: Agent, text: str) -> CheckResult:
        n = sum(1 for ch in text if not ch.isspace() and ch not in ("*", "#"))
        if min_chars <= n <= max_chars:
            return CheckResult(True)
        if n > max_chars:
            return CheckResult(False, f"当前正文约 {n} 字，超出 {max_chars} 字上限；请删减到约 {t_mid} 字（落在 {t_min}—{t_max} 字内），只精简次要修饰和重复表述。")
        return CheckResult(False, f"当前正文约 {n} 字，不足 {min_chars} 字下限；请补充约 {t_mid - n} 字已有事实细节，写到 {t_min}—{t_max} 字内（不要超过 {t_max} 字）。")

    return check


def spec_judge(spec: TaskSpec) -> CheckFn:
    """把声明式判官 TaskSpec 包装成验收钩子。

    判官只需输出 passed 与违规行号整数数组（避免模型写长句字符串时出现截断），feedback 由 Python 按行号取原句生成。
    """
    requirements = (spec.criteria or spec.instructions).strip()

    def check(agent: Agent, draft: str) -> CheckResult:
        lines = [ln.strip() for ln in draft.splitlines() if ln.strip()]
        numbered = "\n".join(f"{i}. {ln}" for i, ln in enumerate(lines, start=1))
        prompt = (
            f"{spec.instructions.strip()}\n验收标准：\n{requirements}\n\n"
            f"待检查文本（左侧数字为行号）：\n{numbered}\n\n请按行号指出不符合标准的行。"
        )
        result = agent.chat_parsed(prompt, _LineJudgement, max_tokens=256)
        if result.passed:
            return CheckResult(True, "")

        bad = sorted({n for n in result.bad_lines if 1 <= n <= len(lines)})
        if not bad:
            raise ValueError(f"判官 {spec.name} 判定不通过但未给出有效违规行号")
        feedback = "\n".join(f"第{n}行「{lines[n - 1][:60]}」不符合验收标准，请删除该行或删去其中违规表述。" for n in bad)
        return CheckResult(False, feedback)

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


def _revise_draft(
    agent: Agent,
    spec: TaskSpec,
    materials: list[str],
    draft: str,
    feedback: str,
    max_tokens: int,
) -> str:
    """逐块参考原文按反馈修订当前草稿：优先删除/精简点名内容，保留未点名句子的措辞，避免每轮换说法。"""
    current = draft
    task = (
        "<task>按 <feedback> 修订 <draft>，遵守 <requirements>。修订以删减为主："
        "优先删去 feedback 点名的条目或违规部分；未被点名的条目保持原文措辞不要改写换说法。"
        "如需压缩篇幅只做精简合并；禁止改变动作时态（计划不能改成已完成），禁止新增原草稿之外的事实。"
        "只输出修订后的完整正文，不加解释说明。</task>"
    )
    for chunk in materials:
        prompt = (
            f"{task}\n\n<requirements>\n{spec.instructions.strip()}\n</requirements>\n\n"
            f"<draft>\n{current}\n</draft>\n\n<feedback>\n{feedback}\n</feedback>\n\n"
            f"<document>\n{chunk}\n</document>"
        )
        updated = agent.chat_text(prompt, max_tokens=max_tokens)
        if updated.strip():
            current = updated
    return current


def run_workflow(
    agent: Agent,
    spec: TaskSpec,
    materials: list[str],
    hooks: Hooks,
    max_turns: int = 3,
    max_tokens: int = 2048,
) -> str:
    """外层修订 Loop：首轮读材料起草，后续基于上一稿删减修订；全过 check 后跑 finish hooks 返回。"""
    if not materials:
        raise ValueError(f"任务 {spec.name} 的输入材料为空")

    parts = [f"<task>\n{spec.instructions.strip()}\n</task>"]
    if spec.examples:
        examples_text = "\n\n".join(f"{label}：\n{body}" for label, body in spec.examples)
        parts.append(f"<examples>\n{examples_text}\n</examples>")
    template = "\n\n".join(parts) + "\n\n<document>\n{document}\n</document>\n\n<feedback>\n{feedback}\n</feedback>"

    attempts: list[str] = []
    draft = ""
    fail_msg = ""
    for turn in range(1, max_turns + 1):
        if turn == 1:
            draft = _draft_once(agent, template, materials, "", max_tokens)
        else:
            draft = _revise_draft(agent, spec, materials, draft, fail_msg, max_tokens)

        if not draft.strip():
            fail_msg = "草稿内容为空"
            attempts.append(f"第{turn}轮：{fail_msg}")
            continue

        fail_msg = ""
        for check in hooks.check:
            result = check(agent, draft)
            if not result.passed:
                fail_msg = result.feedback or "未通过检查"
                break

        if not fail_msg:
            for finish in hooks.finish:
                draft = finish(draft)
            return draft

        attempts.append(f"第{turn}轮：{fail_msg}")

    raise ValueError(
        f"任务 {spec.name} 在 {max_turns} 轮内未通过检查：\n"
        + "\n".join(attempts)
        + f"\n最后草稿：\n{draft}\n日志：{agent.log_path}"
    )
