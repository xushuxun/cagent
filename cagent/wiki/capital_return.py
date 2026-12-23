"""资本回报检索：全页小分块扫描，判断每个分块命中哪些稳定概念。"""

import argparse
import json
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Literal

from cagent.core.document import open_document
from cagent.core.llm import Agent
from cagent.core.prompt import build_prompt

Concept = Literal[
    "资本与隐藏项",
    "利润及其分配",
    "利润相对资本的回报",
    "利润转化为现金",
    "资本开支与所有者收益",
    "普通股股东整体净现金流",
    "支撑口径与经营决策",
]

CONCEPTS: list[tuple[Concept, str]] = [
    ("资本与隐藏项", "资产转化、隐藏/低报/冗余资产、隐形负债、短期借款/长期借款/应付债券/租赁负债等有息负债及其他负债结构、所有者权益、其他综合收益、少数股东权益"),
    ("利润及其分配", "收入成本费用、经营与非经营损益、归母/少数股东/其他权益工具分配"),
    ("利润相对资本的回报", "主要财务指标、ROE/ROA/每股指标、有息负债/租赁负债/债券等资本结构与杠杆、留存收益与分配及再投资披露"),
    ("利润转化为现金", "合并现金流量表及补充资料/间接法调节表、经营现金流调节、营运资本变动、利润与经营现金差异说明"),
    ("资本开支与所有者收益", "合并现金流量表中的购建固定资产/无形资产/其他长期资产支付的现金及处置长期资产收回现金、资本开支、长期资产核对、投资筹资、承诺、折旧摊销/减值/股份支付/租赁/税务等"),
    ("普通股股东整体净现金流", "分红、利润分配方案、回购、股本变动、IPO/配股/增发/期权/可转债、股份支付、股数稀释"),
    ("支撑口径与经营决策", "基本口径、审计、会计政策/范围变化、经营决策及后续结果、业务变化与解释"),
]
CONCEPT_ORDER = {name: index for index, (name, _) in enumerate(CONCEPTS)}
MAX_LABEL_TOKENS = 512


@dataclass
class ChunkLabels:
    concepts: list[Concept]


@dataclass(frozen=True)
class MaterialLocation:
    concepts: tuple[Concept, ...]
    start_page: int
    end_page: int


@dataclass(frozen=True)
class FailedChunk:
    start_page: int
    end_page: int
    error: str


@dataclass(frozen=True)
class ReportMaterials:
    report: str
    locations: list[MaterialLocation]
    failed_chunks: list[FailedChunk] = field(default_factory=list)
    error: str | None = None


def _build_prompt(content: str) -> str:
    concepts = "\n".join(f"- {name}：{description}" for name, description in CONCEPTS)
    task = (
        "<input> 是一份年报的连续页面。只判断这些页面中是否出现与下列概念相关的材料，返回命中的概念名；\n"
        "不提取、不摘录、不概括页面内容。只要有一段相关内容就命中，宁多勿漏。\n"
        "概念名必须是下面给定的名称之一，没有相关内容时返回空列表。\n\n"
        f"<concepts>\n{concepts}\n</concepts>"
    )
    return build_prompt(
        task=task,
        content=content,
        response_format=ChunkLabels,
        examples=[
            (
                "<!-- page 80 -->\n## 4、合并现金流量表 ... 经营活动产生的现金流量净额 ... 购建固定资产、无形资产和其他长期资产支付的现金 ...",
                ChunkLabels(concepts=["利润转化为现金", "资本开支与所有者收益"]),
            ),
            (
                "<!-- page 151 -->\n## 24、短期借款 ... 信用借款 ... 于 2025 年 12 月 31 日，本集团无已到期但尚未偿还的短期借款。",
                ChunkLabels(concepts=["资本与隐藏项", "利润相对资本的回报"]),
            ),
            (
                "<!-- page 42 -->\n## 九、公司利润分配及资本公积金转增股本情况 ... 现金分红总额 ... 利润分配预案 ...",
                ChunkLabels(concepts=["普通股股东整体净现金流"]),
            ),
            ("<!-- page 2 -->\n目录 释义 公司简介 ...", ChunkLabels(concepts=[])),
        ],
    )


def locate_report(agent: Agent, report: Path) -> ReportMaterials:
    reader = open_document(report, agent)
    locations: list[MaterialLocation] = []
    failed_chunks: list[FailedChunk] = []
    for chunk in reader.chunks:
        try:
            content = reader.read_chunk(chunk)
            labels = agent.chat_parsed(_build_prompt(content), ChunkLabels, max_tokens=MAX_LABEL_TOKENS)
        except Exception as error:
            failed_chunks.append(FailedChunk(chunk.start_page, chunk.end_page, f"{type(error).__name__}: {error}"))
            continue
        concepts = tuple(sorted(set(labels.concepts), key=lambda concept: CONCEPT_ORDER[concept]))
        if concepts:
            locations.append(MaterialLocation(concepts, chunk.start_page, chunk.end_page))
    return ReportMaterials(report.name, locations, failed_chunks)


def retrieve_capital_materials(agent: Agent, stock_dir: Path, latest: bool = False) -> list[ReportMaterials]:
    reports = sorted(path for path in stock_dir.iterdir() if path.is_file() and path.suffix.lower() in {".pdf", ".htm", ".html"})
    if latest:
        reports = reports[-1:]
    if not reports:
        raise FileNotFoundError(f"{stock_dir} 没有年报文件，请先下载公告")
    results = []
    for report in reports:
        try:
            results.append(locate_report(agent, report))
        except Exception as error:
            results.append(ReportMaterials(report.name, [], [], f"{type(error).__name__}: {error}"))
    return results


def main() -> None:
    parser = argparse.ArgumentParser(description="定位一家公司各年报中资本回报概念的位置")
    parser.add_argument("--stock", required=True)
    parser.add_argument("--market", choices=["cn", "hk", "us"], default="cn")
    parser.add_argument("--root", type=Path, default=Path(".data"))
    parser.add_argument("--latest", action="store_true", help="只处理最新一份年报，便于快速测试")
    args = parser.parse_args()

    with Agent() as agent:
        results = retrieve_capital_materials(agent, args.root / args.market / args.stock, latest=args.latest)
    print(json.dumps([asdict(item) for item in results], ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
