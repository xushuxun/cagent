from dataclasses import dataclass


@dataclass(frozen=True)
class FieldSpec:
    name: str
    label: str
    money: bool = True


@dataclass(frozen=True)
class Equation:
    name: str
    lhs: str
    terms: tuple[tuple[str, int], ...]


@dataclass(frozen=True)
class StatementSpec:
    statement: str
    title: str
    fields: tuple[FieldSpec, ...]
    equations: tuple[Equation, ...]


BALANCE = StatementSpec(
    statement="balance",
    title="合并资产负债表",
    fields=(
        FieldSpec("assets_total", "资产总计"),
        FieldSpec("total_current_assets", "流动资产合计"),
        FieldSpec("non_current_nets_total", "非流动资产合计"),
        FieldSpec("cash", "货币资金"),
        FieldSpec("accounts_receivable", "应收账款"),
        FieldSpec("total_debt", "负债合计"),
        FieldSpec("holder_equity_total", "所有者权益（股东权益）合计"),
    ),
    equations=(
        Equation("资产总计=流动资产合计+非流动资产合计", "assets_total", (("total_current_assets", 1), ("non_current_nets_total", 1))),
        Equation("资产总计=负债合计+股东权益合计", "assets_total", (("total_debt", 1), ("holder_equity_total", 1))),
    ),
)

INCOME = StatementSpec(
    statement="income",
    title="合并利润表",
    fields=(
        FieldSpec("operating_income", "营业收入"),
        FieldSpec("operating_costs", "营业成本"),
        FieldSpec("operating_expenses", "营业总成本"),
        FieldSpec("sales_fee", "销售费用"),
        FieldSpec("manage_fee", "管理费用"),
        FieldSpec("research_and_development_expenses", "研发费用"),
        FieldSpec("operating_profit", "营业利润"),
        FieldSpec("interest_expenses", "利息费用"),
        FieldSpec("profit_total", "利润总额"),
        FieldSpec("income_tax_expense", "所得税费用"),
        FieldSpec("net_profit", "净利润"),
        FieldSpec("parent_holder_net_profit", "归属于母公司股东的净利润"),
        FieldSpec("basic_eps", "基本每股收益", money=False),
    ),
    equations=(Equation("净利润=利润总额-所得税费用", "net_profit", (("profit_total", 1), ("income_tax_expense", -1))),),
)

CASHFLOW = StatementSpec(
    statement="cashflow",
    title="合并现金流量表",
    fields=(
        FieldSpec("act_cash_flow_net", "经营活动产生的现金流量净额"),
        FieldSpec("invest_cash_flow_net", "投资活动产生的现金流量净额"),
        FieldSpec("financing_cash_flow_net", "筹资活动产生的现金流量净额"),
        FieldSpec("pay_fixed_assets_etc_cash", "购建固定资产、无形资产和其他长期资产支付的现金"),
        FieldSpec("pay_dividends_profits_interest_cash", "分配股利、利润或偿付利息支付的现金"),
        FieldSpec("cash_equivalents_net_addition", "现金及现金等价物净增加额"),
    ),
    equations=(),
)

SPECS = {spec.statement: spec for spec in (BALANCE, INCOME, CASHFLOW)}
