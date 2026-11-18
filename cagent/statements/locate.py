import json
from dataclasses import dataclass
from pathlib import Path

from cagent.core.llm import Agent
from cagent.core.reader import AnnualReportReader

STATEMENTS = ("balance", "income", "cashflow")
SCOPE = "consolidated"


@dataclass
class StatementLocation:
    statement: str
    scope: str
    start: int
    end: int
    currency: str
    scale: int
    columns: list[str]


def locate_statements(reader: AnnualReportReader, agent: Agent) -> list[StatementLocation]:
    # 第一步：从目录里选出财务报表章节，确定候选页范围。
    catalog = [{"index": index, "title": chapter.title, "start": chapter.start, "end": chapter.end} for index, chapter in enumerate(reader.toc)]
    prompt = '从下面的年报目录中选择包含完整合并三大报表的章节，不要选择只有附注的章节。\n只输出 JSON：{"indexes":[章节索引]}。\n\n' + json.dumps(
        catalog, ensure_ascii=False
    )
    indexes = agent.chat_json(prompt, 256).get("indexes", [])
    pages = sorted({page for index in indexes if isinstance(index, int) and 0 <= index < len(reader.toc) for page in reader.toc[index].pages})
    if not pages:
        raise ValueError("未在目录中找到财务报表章节")

    # 第二步：用每页开头摘要粗定位合并三张报表的大致页码范围。
    index_lines = [f"[{page}] {reader.page(page)[:200].replace(chr(10), ' ')}" for page in pages]
    prompt = (
        "下面是财务报告章节每一页开头的摘要。找出合并资产负债表、合并利润表、合并现金流量表各占的连续物理页范围。\n"
        '只输出 JSON：{"statements":[{"statement":"balance|income|cashflow","start":页码,"end":页码}]}。\n'
        "每张表一条，共 3 条；页码必须来自下面给出的页。\n\n" + "\n".join(index_lines)
    )
    candidates = agent.chat_json(prompt, 1024).get("statements", [])

    # 汇总粗定位页范围，并记下单位说明页。
    focus_pages = set()
    starts = []
    for item in candidates:
        try:
            start, end = int(item["start"]), int(item["end"])
        except KeyError, TypeError, ValueError:
            continue
        starts.append(start)
        focus_pages.update(range(max(1, start), min(reader.page_count, end) + 1))
    if not focus_pages:
        focus_pages = {page for page in pages if page <= min(reader.page_count, min(pages) + 40)}
    unit_page = min(starts) if starts else min(pages)
    unit = f"<!-- page {unit_page} -->\n{reader.page(unit_page)}"

    # 第三步：确认精确范围、币种、金额倍率和期间列。
    prompt = (
        f"第 {unit_page} 页是财务报表单位说明，仅用于确认币种和金额倍率，不计入报表页范围：\n{unit}\n\n"
        "下面是合并三张财务报表所在页。确认资产负债表、利润表、现金流量表各自的物理页范围，并给出币种、金额倍率和期间列标题。\n"
        '只输出 JSON：{"statements":[{"statement":"balance|income|cashflow","start":页码,"end":页码,'
        '"currency":"CNY|HKD|USD","scale":金额倍率整数,"columns":["期间列标题"]}]}。\n'
        "期间列严格按原文从左到右，附注列不是期间列，跨页续表属于同一报表。\n"
        "页范围只覆盖报表表格本身，排除空白页、签署页和后续附注。\n\n" + reader.read(sorted(focus_pages))
    )
    result = agent.chat_json(prompt, 1024).get("statements", [])

    locations = []
    seen = set()
    for item in result:
        statement = str(item.get("statement", ""))
        if statement not in STATEMENTS or statement in seen:
            continue
        try:
            start, end = int(item["start"]), int(item["end"])
            scale = int(item.get("scale", 0))
            columns = [str(column) for column in item.get("columns", [])]
        except KeyError, TypeError, ValueError:
            continue
        if not (start in focus_pages and end in focus_pages and start <= end and scale > 0 and columns):
            continue
        while end > start and not reader.page(end).strip():
            end -= 1
        seen.add(statement)
        locations.append(StatementLocation(statement, SCOPE, start, end, str(item.get("currency", "")), scale, columns))

    # 三张报表必须齐全，并按资产负债表、利润表、现金流量表的固定顺序返回。
    missing = [statement for statement in STATEMENTS if statement not in seen]
    if missing:
        raise ValueError(f"未定位到报表：{', '.join(missing)}")
    order = {statement: index for index, statement in enumerate(STATEMENTS)}
    return sorted(locations, key=lambda location: order[location.statement])


def save_locations(locations: list[StatementLocation], path: str | Path) -> None:
    # 定位结果单独存 locations.json，按报表名索引。
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    data = {
        location.statement: {
            "start": location.start,
            "end": location.end,
            "currency": location.currency,
            "scale": location.scale,
            "columns": location.columns,
        }
        for location in locations
    }
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


if __name__ == "__main__":
    # 入口：定位 2026 年报的合并三张报表并保存到 locations.json。
    pdf_path = Path(".data/cn/002594/2026-03-28_1225045351.PDF")
    with Agent() as agent:
        reader = AnnualReportReader(pdf_path, agent)
        locations = locate_statements(reader, agent)
        save_locations(locations, reader.directory / "locations.json")
        for location in locations:
            print(f"{location.statement:9} {location.scope:12} {location.start}-{location.end} {location.currency} x{location.scale} {location.columns}")
