import argparse
from datetime import datetime
from pathlib import Path

from cagent.filings import download_filings, fetch_filings


def _date(value: str) -> datetime:
    try:
        return datetime.strptime(value, "%Y-%m-%d")
    except ValueError as exc:
        raise argparse.ArgumentTypeError("日期格式应为 YYYY-MM-DD") from exc


def main() -> None:
    parser = argparse.ArgumentParser(
        description="获取公告列表并合并保存 index.jsonl",
        epilog="示例：uv run python -m cagent.filings --market us --stock AAPL --kind annual --download",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--stock", required=True, help="股票代码，例如比亚迪 A 股 002594、港股 01211、美股 AAPL")
    parser.add_argument("--market", choices=["cn", "hk", "us"], default="cn", help="市场，默认 cn")
    parser.add_argument(
        "--kind",
        choices=["annual", "quarterly", "prospectus", "dividend", "rights_issue", "share_placement", "convertible_bond"],
        default="annual",
        help="公告类型，默认 annual",
    )
    parser.add_argument("--from", dest="date_from", type=_date, help="开始日期，默认过去 5 年")
    parser.add_argument("--to", dest="date_to", type=_date, help="结束日期，默认今天")
    parser.add_argument("--output", type=Path, default=Path(".data"), help="数据根目录，默认 .data")
    parser.add_argument("--download", action="store_true", help="下载缺失的公告原文，并更新 localFile")
    args = parser.parse_args()
    filings = fetch_filings(args.output, args.stock, args.kind, args.date_from, args.date_to, market=args.market)
    index_path = args.output / args.market / args.stock / "index.jsonl"
    print(f"本次获取 {len(filings)} 条，已自动合并到 {index_path}")
    if args.download:
        downloaded = download_filings(args.output, args.stock, args.kind, args.market)
        print(f"本次下载 {len(downloaded)} 份文件，已有文件自动跳过")


if __name__ == "__main__":
    main()
