import json
from dataclasses import asdict, dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any

from cagent.core.llm import Agent
from cagent.core.reader import AnnualReportReader
from cagent.statements.locate import SCOPE, StatementLocation
from cagent.statements.schema import SPECS, StatementSpec

MAX_ATTEMPTS = 4
TEST_STATEMENTS = ("balance",)


@dataclass
class Table:
    rows: list[tuple[str, int | float | None]]


def extract(reader: AnnualReportReader, agent: Agent, statements: tuple[str, ...] = TEST_STATEMENTS) -> dict[str, dict[str, Any]]:
    locations = json.loads((reader.directory / "locations.json").read_text(encoding="utf-8"))
    results = {}
    for statement in statements:
        spec = SPECS[statement]
        if statement not in locations:
            continue
        location = StatementLocation(statement=statement, scope=SCOPE, **locations[statement])
        (reader.directory / f"{statement}.schema.json").write_text(json.dumps(asdict(spec), ensure_ascii=False, indent=2), encoding="utf-8")
        result = fill(reader, location, agent, spec)
        (reader.directory / f"{statement}.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        results[statement] = result
    return results


def fill(reader: AnnualReportReader, location: StatementLocation, agent: Agent, spec: StatementSpec) -> dict[str, Any]:
    pages = reader.read(range(location.start, location.end + 1))
    periods = location.columns[:1]
    table = _extract_table(agent, location, spec, pages)
    previous = None
    feedback = ""
    for _ in range(MAX_ATTEMPTS):
        try:
            mapping = _map_core(agent, spec, table.rows, previous, feedback)
            data = _build(spec, table, mapping, periods, location.scale)
        except (TypeError, ValueError) as error:
            feedback = str(error)
            continue
        problems = _check(data["items"], spec, periods)
        if not problems:
            return data
        feedback = "\n".join(problems)
        previous = mapping
    raise ValueError(f"{spec.title} 勾稽未通过：\n{feedback}")


def _extract_table(agent: Agent, location: StatementLocation, spec: StatementSpec, pages: str) -> Table:
    example = {"rows": [["货币资金", 100], ["资产总计", 200]]}
    feedback = ""
    for _ in range(MAX_ATTEMPTS):
        prompt = (
            f"从下面的{spec.title}中提取所有科目，只输出 JSON：\n"
            f"{json.dumps(example, ensure_ascii=False)}\n"
            "rows 是 [科目名, 当期数字] 的二元组，按原表顺序。\n"
            "负数用负号，零用 0，未披露用 null。\n"
        )
        if feedback:
            prompt += "上次输出有错误：\n" + feedback + "\n请重新输出完整 rows。\n"
        prompt += "\n原表：\n" + pages
        try:
            return _parse_table(agent.chat_json(prompt, 8192))
        except (TypeError, ValueError) as error:
            feedback = str(error)
    raise ValueError(f"{spec.title} 抽取失败：\n{feedback}")


def _parse_table(result: Any) -> Table:
    if not isinstance(result, dict):
        raise TypeError("输出不是对象")
    rows = result.get("rows")
    if not isinstance(rows, list):
        raise TypeError("缺少 rows 数组")
    if not rows:
        raise ValueError("rows 为空")
    cleaned = []
    for index, row in enumerate(rows):
        if not isinstance(row, (list, tuple)) or len(row) != 2:
            raise TypeError(f"rows[{index}] 不是二元组")
        label = str(row[0]).strip()
        value = row[1]
        if not label:
            raise ValueError(f"rows[{index}] 缺少科目名")
        if value is not None and not isinstance(value, (int, float)):
            raise TypeError(f"rows[{index}] 不是数字")
        cleaned.append((label, value))
    return Table(cleaned)


def _map_core(agent: Agent, spec: StatementSpec, rows: list[tuple[str, int | float | None]], previous: Any, feedback: str) -> dict[str, int]:
    indexed = "\n".join(f"{index}: {row[0]}" for index, row in enumerate(rows))
    first_field = spec.fields[0].name
    fields = "\n".join(f"- {field.name}: {field.label}" for field in spec.fields)
    prompt = (
        "把核心字段映射到 rows 的下标，只输出 JSON：\n"
        f'{{"{first_field}":31,...}}\n'
        f"字段：\n{fields}\n\n"
        "示例：\nrows:\n0: 货币资金\n1: 资产总计\n"
        f'输出：{{"{first_field}":1}}\n\n'
        f"rows:\n{indexed}"
    )
    if previous and feedback:
        prompt += "\n\n上次映射：\n" + json.dumps(previous, ensure_ascii=False) + "\n错误：\n" + feedback + "\n请重新映射。"
    result = agent.chat_json(prompt, 512)
    if not isinstance(result, dict):
        raise TypeError("映射不是 JSON 对象")
    mapping = {}
    for field in spec.fields:
        value = result.get(field.name)
        if not isinstance(value, int):
            raise TypeError(f"{field.name} 没有映射到整数下标")
        mapping[field.name] = value
    return mapping


def _build(spec: StatementSpec, table: Table, mapping: dict[str, int], periods: list[str], scale: int) -> dict[str, Any]:
    item = {}
    for field in spec.fields:
        index = mapping.get(field.name)
        if not isinstance(index, int) or not 0 <= index < len(table.rows):
            raise ValueError(f"核心字段 {field.name} 未映射到有效行")
        label, value = table.rows[index]
        if value is None:
            raise ValueError(f"核心字段 {field.name} 映射到 {label}，但当期没有值")
        item[field.name] = int(value * scale) if field.money else float(value)
    return {"periods": periods, "items": [item], "rows": table.rows}


def _check(items: list[dict[str, Any]], spec: StatementSpec, periods: list[str]) -> list[str]:
    problems = []
    tolerance = Decimal(1)
    for index, item in enumerate(items):
        for equation in spec.equations:
            expected = sum(item[name] * coefficient for name, coefficient in equation.terms)
            actual = item[equation.lhs]
            difference = Decimal(actual) - Decimal(expected)
            if abs(difference) > tolerance:
                problems.append(f"{periods[index]} {equation.name}: expected {expected}, actual {actual}, difference {difference}")
    return problems


def main() -> None:
    pdf_path = Path(".data/cn/002594/2026-03-28_1225045351.PDF")
    with Agent() as agent:
        reader = AnnualReportReader(pdf_path, agent)
        results = extract(reader, agent)
        for statement, result in results.items():
            print(f"{statement}: items={len(result['items'])} rows={len(result['rows'])}")


if __name__ == "__main__":
    main()
