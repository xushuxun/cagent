"""Prompt 拼接工具：固定 input → task → examples 结构。

年报等输入 content 大且跨多次任务不变，放在最前以复用其 prefix cache；task 和 examples 放后面，变化时不影响 content 缓存。
examples 输出传入业务值（如 ChunkLabels(...) 或 list/dict），由 response_format 自动校验并渲染成与 chat_parsed 一致的 JSON。
"""

import json
from collections.abc import Iterable
from dataclasses import dataclass, is_dataclass
from typing import Any

from pydantic import TypeAdapter


def _render_example_output(response_format: Any, output: Any) -> str:
    # 包装规则与 Agent.chat_parsed 保持一致：非 dataclass 包一层 value
    adapter = TypeAdapter(response_format)
    value = adapter.dump_python(adapter.validate_python(output), mode="json")
    payload = {"value": value} if not is_dataclass(response_format) else value
    return json.dumps(payload, ensure_ascii=False)


def build_prompt(
    task: str,
    content: str,
    response_format: Any,
    examples: Iterable[tuple[str, Any]] = (),
) -> str:
    """渲染固定结构：本次输入 input → task → examples（每个含 input/output）。"""
    parts = [f"<input>\n{content.strip()}\n</input>", f"<task>\n{task.strip()}\n</task>"]

    example_blocks = []
    for example_input, example_output in examples:
        example_blocks.append(
            "<example>\n"
            f"<input>\n{example_input.strip()}\n</input>\n"
            f"<output>\n{_render_example_output(response_format, example_output)}\n</output>\n"
            "</example>"
        )
    if example_blocks:
        parts.append("<examples>\n" + "\n".join(example_blocks) + "\n</examples>")

    return "\n\n".join(parts)


if __name__ == "__main__":
    from typing import Literal

    from cagent.core.llm import Agent

    # 例 1：dataclass 输出，不包 value
    @dataclass
    class LabelOutput:
        label: Literal["正面", "负面", "中性"]

    # 例 2：非 dataclass（list[dataclass]）输出，自动包 value
    @dataclass
    class Chapter:
        title: str
        start_page: int

    with Agent() as agent:
        prompt1 = build_prompt(
            task="给 <input> 中的句子打情绪标签。",
            content="公司债务暴雷，现金流严重恶化。",
            response_format=LabelOutput,
            examples=[
                ("今天股票涨停了，业绩超预期。", LabelOutput(label="正面")),
                ("公司利润下滑，订单流失严重。", LabelOutput(label="负面")),
            ],
        )
        r1 = agent.chat_parsed(prompt1, LabelOutput, max_tokens=128)
        assert r1.label == "负面", f"例 1 结果不符预期: {r1}"
        print(f"[PASS] 例 1 dataclass 输出: {r1}")

        prompt2 = build_prompt(
            task="从 <input> 的 OCR 标题里挑出章节目录，返回标题和起始物理页码。",
            content="第 4 页: 第二节 公司简介\n第 5 页: 第二节 公司简介（续）\n第 9 页: 第三节 管理层讨论与分析",
            response_format=list[Chapter],
            examples=[
                (
                    "第 7 页: 第四节 公司治理\n第 8 页: 第四节 公司治理（续）",
                    [{"title": "第四节 公司治理", "start_page": 7}],
                ),
            ],
        )
        r2 = agent.chat_parsed(prompt2, list[Chapter], max_tokens=512)
        assert [c.start_page for c in r2] == [4, 9], f"例 2 结果不符预期: {r2}"
        print(f"[PASS] 例 2 list[dataclass] 输出: {r2}")

        prompt3 = build_prompt(
            task="判断 <input> 是否包含买卖股票的建议或收益预测。",
            content="预计该股未来一年将上涨 50%，建议买入。",
            response_format=bool,
            examples=[
                ("公司年报披露前三季度营业收入构成。", False),
            ],
        )
        r3 = agent.chat_parsed(prompt3, bool, max_tokens=128)
        assert r3 is True, f"例 3 结果不符预期: {r3}"
        print(f"[PASS] 例 3 bool 输出: {r3}")
