"""Sector exclusions are explicit; they must never disguise unavailable bank inputs."""

BANK_INDUSTRIAL_ONLY = frozenset(
    {
        "revenue",
        "revenue_ttm",
        "revenue_yoy",
        "gross_profit",
        "gross_margin",
        "operating_profit",
        "operating_profit_ttm",
        "operating_margin_ttm",
        "net_margin_ttm",
        "current_assets",
        "current_liabilities",
        "current_ratio",
        "short_term_borrowings",
        "long_term_borrowings",
        "borrowings_to_equity",
        "fcf_ttm",
        "cash_conversion_ttm",
        "cash_less_borrowings",
        "net_borrowings",
        "cfo_receivables_change_ttm",
        "cfo_inventory_change_ttm",
        "cfo_payables_change_ttm",
        "cfo_payables_change_quarter",
        "cfo_prepaid_expense_change_ttm",
        "cash_and_equivalents",
        "gross_borrowings",
        "cash_to_short_borrowings",
        "pretax_plus_interest_coverage_ttm",
        "ebitda_proxy_ttm",
    }
)


def apply_bank(metrics, bank_proof):
    if not bank_proof:
        return
    alternatives = {
        "interest_expense_signed_ttm": (
            "bank_interest_expense_signed_ttm",
            "Bank statement uses Interest and Similar Expenses.",
        ),
        "interest_paid_signed_ttm": (
            "bank_interest_cash_payments_signed_ttm",
            "Bank cash-flow statement uses Interest and similar payments.",
        ),
    }
    for name, (alternate, reason) in alternatives.items():
        if name in metrics and metrics[name]["value"] is None and alternate in metrics:
            metrics[name] = {
                **metrics[name], "status": "not_applicable", "alternate_metric": alternate,
                "formula": f"{reason} See {alternate} for its signed value and reporting window.",
            }
    for name in BANK_INDUSTRIAL_ONLY:
        if name in metrics:
            metrics[name] = {
                **metrics[name],
                "value": None,
                "status": "not_applicable",
                "formula": "Not applicable to this banking statement presentation. Use bank-specific income, funding, signed provisions and liquidity notes; deposit-driven CFO is not industrial FCF. Original definition: "
                + metrics[name]["formula"],
            }


def missing(metrics):
    return [
        k for k, m in metrics.items() if m["value"] is None and m.get("status") != "not_applicable"
    ]
