"""OCR CLI：

    uv run cagent/ocr/cli.py --stock 09863 --market hk
    uv run cagent/ocr/cli.py --stock 600519 --market cn --force
    uv run cagent/ocr/cli.py -i cagent/ocr/test.pdf
"""

import argparse
import base64
import logging
import sys
from pathlib import Path

from cagent.ocr.llm_utils import request_llm_batch
from cagent.ocr.pdf_utils import render_pdf_to_images

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s", datefmt="%H:%M:%S", stream=sys.stderr)
logging.getLogger("httpx2").setLevel(logging.WARNING)
log = logging.getLogger("ocr")


def pdf_to_md(pdf_path: Path) -> str:
    images = render_pdf_to_images(pdf_path)
    images_base64 = [base64.b64encode(image).decode("utf-8") for image in images]
    md_pages = request_llm_batch(images_base64)
    return "\n".join(f"<!-- page {i + 1} -->\n{md_page}" for i, md_page in enumerate(md_pages))


def ocr_pdf_in_lakehouse(root: str | Path, market: str, stock: str, extract_images: bool = False, force: bool = False) -> list[Path]:
    stock_dir = Path(root) / market / stock
    pdfs = list(stock_dir.glob("*.pdf", case_sensitive=False))
    if not stock_dir.is_dir() or not pdfs:
        raise FileNotFoundError(f"{stock_dir} 不存在或没有 PDF，请先下载公告")
    pending = [pdf for pdf in pdfs if force or not pdf.with_suffix(".md").exists()]
    if not pending:
        log.info("已解析全部 PDF")
        return []
    log.info("待解析 PDF 数量: %s", len(pending))
    outputs = []
    for pdf_path in pending:
        log.info("解析 PDF: %s", pdf_path)
        if extract_images:
            (pdf_path.parent / "images").mkdir(exist_ok=True)
        output_path = pdf_path.with_suffix(".md")
        output_path.write_text(pdf_to_md(pdf_path), encoding="utf-8")
        outputs.append(output_path)
        log.info("输出 Markdown: %s", output_path)
    return outputs


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--stock", help="股票代码，如 09863、600519")
    parser.add_argument("--market", choices=["cn", "hk"], help="目标市场")
    parser.add_argument("--root", type=Path, default=Path(".data"))
    parser.add_argument("--extract-images", action="store_true")
    parser.add_argument("--force", action="store_true")
    parser.add_argument("-i", "--input", help="单文件调试模式，指定 PDF 文件路径")
    args = parser.parse_args()
    if args.input:
        pdf_path = Path(args.input)
        if not pdf_path.exists():
            log.error("%s 不存在", pdf_path)
            sys.exit(1)
        output_path = pdf_path.with_suffix(".md")
        output_path.write_text(pdf_to_md(pdf_path), encoding="utf-8")
        log.info("输出 Markdown: %s", output_path)
        return
    if not args.stock or not args.market:
        parser.error("批量模式必须提供 --stock 和 --market")
    ocr_pdf_in_lakehouse(args.root, args.market, args.stock, args.extract_images, args.force)


if __name__ == "__main__":
    main()
