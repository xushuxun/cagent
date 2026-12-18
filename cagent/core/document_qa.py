"""长文档问答分析引擎：首块完整回答，后续块累积补充，最后合并答案。"""

from typing import Any

from cagent.core.document import DocumentReader, DocumentSection
from cagent.core.llm import Agent


def generate_answer_from_long_document(
    agent: Agent,
    reader: DocumentReader,
    sections: list[DocumentSection],
    template: str,
    max_tokens: int = 2048,
    **values: Any,
) -> str:
    """用包含 {document} 的模板回答长文档任务；values 提供模板中的其他变量。"""
    chunks = reader.read_sections(sections)
    return generate_answer_from_text_chunks(agent, [chunk.content for chunk in chunks], template, max_tokens, **values)


def generate_answer_from_text_chunks(agent: Agent, chunks: list[str], template: str, max_tokens: int = 2048, **values: Any) -> str:
    fixed_prompt = template.format(document="", **values)
    if not chunks:
        raise ValueError("没有可生成的文档内容")

    # 原文 chunk 保持在 prompt 前缀，动态答案只能追加在模板之后，以复用 prefix cache。
    answers = []
    for index, chunk in enumerate(chunks):
        prompt = template.format(document=chunk, **values)
        if index == 0:
            prompt += "\n\n这是文档的第一块，请根据现有内容尽量完整地回答。"
        elif answers:
            content = "\n\n".join(f"<answer>\n{answer}\n</answer>" for answer in answers)
            prompt += (
                f"\n\n以下是前面各块已累计的答案：\n{content}\n"
                "参照已有答案，只补充当前块中会实质改变原答案的新信息。"
                "同类例子、项目清单、科目细节或次要内容展开不算必要补充；不要重复或改写已有答案。没有新信息时留空。"
            )
        answer = agent.chat_text(prompt, max_tokens=max_tokens)
        if answer:
            answers.append(answer)
        elif index == 0:
            raise ValueError("模型返回空内容")
    if len(answers) == 1:
        return answers[0]

    content = "\n\n".join(f"<answer>\n{answer}\n</answer>" for answer in answers)
    prompt = fixed_prompt + (
        f"\n\n以下是根据文档不同部分依次积累的答案：\n{content}\n"
        "合并这些答案，只保留完成原始任务所必需的内容，不得加入草稿之外的新事实。"
        "优先保留核心答案和主要过程，删除评价、宣传、重复及次要细节；不得为补充内容而突破原任务的字数限制。只输出最终答案。"
    )
    return agent.chat_text(prompt, max_tokens=max_tokens)
