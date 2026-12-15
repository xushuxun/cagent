"""长文档问答分析引擎：首块完整回答，后续块累积补充，最后合并答案。"""

from typing import Any

from cagent.core.chunk import PdfReader
from cagent.core.llm import Agent


def generate_answer_from_long_document(
    agent: Agent,
    reader: PdfReader,
    pages: list[int],
    template: str,
    max_tokens: int = 2048,
    **values: Any,
) -> str:
    """用包含 {document} 的模板回答长文档任务；values 提供模板中的其他变量。"""
    fixed_prompt = template.format(document="", **values)
    chunks = reader.read_physical_pages_by_token_budget(pages)
    if not chunks:
        raise ValueError("没有可生成的文档内容")

    answers = []
    for index, chunk in enumerate(chunks):
        prompt = template.format(document=chunk, **values)
        if index == 0:
            prompt += "\n\n这是文档的第一块，请根据现有内容尽量完整地回答。"
        elif answers:
            content = "\n\n".join(f"<answer>\n{answer}\n</answer>" for answer in answers)
            prompt += (
                f"\n\n以下是前面各块已累计的答案：\n{content}\n"
                "参照已有答案，只补充当前块中尚未覆盖的新事实；不要重复或改写已有答案。没有新信息时留空。"
            )
        response = agent.chat(messages=[{"role": "user", "content": prompt}], max_tokens=max_tokens, temperature=0)
        answer = str(response["choices"][0]["message"].get("content") or "").strip()
        if answer:
            answers.append(answer)
        elif index == 0:
            raise ValueError("模型返回空内容")
    if len(answers) == 1:
        return answers[0]

    content = "\n\n".join(f"<answer>\n{answer}\n</answer>" for answer in answers)
    prompt = fixed_prompt + (
        f"\n\n以下是根据文档不同部分依次积累的答案：\n{content}\n"
        "合并这些答案，删除重复和无关细节，消解冲突并补足遗漏，遵守原写作要求与字数限制，只输出最终答案。"
    )
    response = agent.chat(messages=[{"role": "user", "content": prompt}], max_tokens=max_tokens, temperature=0)
    return str(response["choices"][0]["message"].get("content") or "").strip()
