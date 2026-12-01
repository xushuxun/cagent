import argparse
from pathlib import Path

from cagent.core.llm import Agent
from cagent.wiki.business import build_business_section


def main() -> None:
    parser = argparse.ArgumentParser(description="生成公司 wiki 的生意模式章节")
    parser.add_argument("--stock", required=True)
    parser.add_argument("--market", choices=["cn", "hk"], default="cn")
    parser.add_argument("--root", type=Path, default=Path(".data"))
    args = parser.parse_args()
    with Agent() as agent:
        print(build_business_section(args.root / args.market / args.stock, agent))


if __name__ == "__main__":
    main()
