import argparse
from datetime import datetime
from pathlib import Path

from cagent.filings import download_filings, fetch_filings
from cagent.ocr.cli import ocr_pdf_in_lakehouse
from cagent.pipeline.services import model_services


def _date(value: str) -> datetime:
    try:
        return datetime.strptime(value, "%Y-%m-%d")
    except ValueError as error:
        raise argparse.ArgumentTypeError("日期格式应为 YYYY-MM-DD") from error


def main() -> None:
    parser = argparse.ArgumentParser(description="抓取并下载公告，启动模型服务，将 PDF 转为 content.md")
    parser.add_argument("--stock", required=True)
    parser.add_argument("--market", choices=["cn", "hk"], default="cn")
    parser.add_argument("--kind", default="annual")
    parser.add_argument("--from", dest="date_from", type=_date)
    parser.add_argument("--to", dest="date_to", type=_date)
    parser.add_argument("--root", type=Path, default=Path(".data"))
    parser.add_argument("--force", action="store_true", help="重新 OCR 已有 content.md 的 PDF")
    parser.add_argument("--extract-images", action="store_true")
    args = parser.parse_args()
    stock_dir = args.root / args.market / args.stock
    local_pdfs = list(stock_dir.glob("*.pdf", case_sensitive=False))
    if local_pdfs:
        print(f"本地已有 {len(local_pdfs)} 份 PDF，跳过公告抓取和下载")
    else:
        filings = fetch_filings(args.root, args.stock, args.kind, args.date_from, args.date_to, market=args.market)
        print(f"本次获取 {len(filings)} 条公告")
        downloaded = download_filings(args.root, args.stock, args.kind, args.market)
        print(f"本次下载 {len(downloaded)} 份 PDF，已有文件自动跳过")
    with model_services():
        outputs = ocr_pdf_in_lakehouse(args.root, args.market, args.stock, args.extract_images, args.force)
    print(f"本次转换 {len(outputs)} 份 PDF，模型服务已停止")
    for output in outputs:
        print(output)


if __name__ == "__main__":
    main()
