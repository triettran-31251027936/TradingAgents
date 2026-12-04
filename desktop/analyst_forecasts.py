"""Dated broker forecasts transcribed from verified report editions."""

from datetime import date
from statistics import median

import requests

from desktop.issuer_governance import verified_document

REPORTS = (
    {
        "firm": "KAFI", "report_date": "2026-12-01", "published": "2026-12-02",
        "public_release_at": "2026-12-02T14:05:55+07:00",
        "url": "https://cdn.24hmoney.vn/upload/file/2026-4/2026-12-02/KAFI_BID_20261201.pdf",
        "publication_index": "https://24hmoney.vn/bao-cao-phan-tich/bid-khuyen-nghi-kha-quan-voi-gia-muc-tieu-40-400-dong-co-phieu-rpid6408.html",
        "sha256": "621776e132e06c9ac6e21dd60ca3d9f394b085c96cc9cd4660a6c1cdb3664d0e",
        "rating": "Khả quan", "target_vnd": 40_400, "target_page": 1, "table_page": 2,
        "annual": {
            "2026": {"pretax_profit_vnd": 42_199_000_000_000, "nim": 0.0217},
            "2027": {"pretax_profit_vnd": 46_487_000_000_000, "nim": 0.0214},
        },
        "notes": "Bản PDF do KAFI lập, đăng lại công khai ngày 02/12. Cột LNTT lịch sử 2025 khác BCTC kiểm toán, nên chỉ trích số dự phóng tuyệt đối.",
    },
    {
        "firm": "SHS", "report_date": "2026-11-13", "published": "2026-11-13",
        "url": "https://s3-storage.shs.com.vn/shs-website/BIDV_Cap_nhat_Analyst_Meeting_Q3_2026_d4cfa5645c.pdf",
        "publication_index": "https://shs.com.vn/bao-cao-phan-tich/bidv-cap-nhat-analyst-meeting-q32026",
        "sha256": "e4cc1e5c96349544595b67eca65721514045b869288ec44a628b2bc79f0cee8c",
        "rating": "Khả quan", "target_vnd": 38_500, "target_page": 1, "table_page": 1,
        "valuation_assumptions": {
            "pdf_page": 1, "long_run_roe_pct": 15.5, "cost_of_equity_pct": 13.1,
            "growth_pct": 5.0, "risk_free_assumption_pct": 6.0, "reported_pb": 1.3,
            "reported_book_year": 2027,
        },
        "annual": {
            "2026": {"parent_net_profit_vnd": 31_049_000_000_000},
            "2027": {"pretax_profit_vnd": 43_875_000_000_000, "parent_net_profit_vnd": 34_469_000_000_000},
        },
        "notes": "P/B mục tiêu 1,3 lần trên BVPS 2027. Ngày 11/11 trên tiêu đề là ngày họp nhà đầu tư.",
    },
    {
        "firm": "ACBS", "report_date": "2026-11-11", "published": "2026-11-11",
        "url": "https://acbs.com.vn/acbsmedia/2026/11/BID_cap-nhat_ACBS_11.11.2026-VN.pdf",
        "publication_index": "https://acbs.com.vn/trung-tam-phan-tich/chi-tiet/cap-nhat-bid-kha-quan",
        "sha256": "122f9285ba4603d60c6ded622ee35dafc0f9c1281af81bf8ea2ddf6d54a67fb1",
        "rating": "Khả quan", "target_vnd": 36_400, "target_page": 1, "table_page": 4,
        "annual": {
            "2026": {"pretax_profit_vnd": 41_708_000_000_000, "parent_net_profit_vnd": 32_788_000_000_000,
                     "operating_income_vnd": 99_063_000_000_000, "eps_vnd": 3782, "nim": 0.022},
            "2027": {"pretax_profit_vnd": 45_968_000_000_000, "parent_net_profit_vnd": 36_138_000_000_000,
                     "operating_income_vnd": 111_444_000_000_000, "eps_vnd": 4172, "nim": 0.0215},
        },
        "notes": "EPS điều chỉnh do ACBS công bố. Dự phóng chưa gồm các đợt tăng vốn mới. Giá mục tiêu và EPS giữ theo bảng gốc.",
    },
    {
        "firm": "Shinhan", "report_date": "2026-10-26", "published": "2026-10-26",
        "url": "https://shinhansec.com.vn/api/media/research-archive/3004/vi/BID_VN_2026.pdf",
        "publication_index": "https://shinhansec.com.vn/bao-cao-chuyen-sau/bid-hoa-chung-vao-xu-huong-3004",
        "sha256": "66de0d76bb8ecb293fe0f0fc02b81609cc7df637df5ad5e1d7500869538a0bfa",
        "rating": "Mua", "target_vnd": 40_800, "target_page": 1, "table_page": 22,
        "valuation_assumptions": {
            "pdf_page": 18, "cost_of_equity_pct": 13.7, "growth_pct": 2.0,
            "risk_free_assumption_pct": 4.5, "equity_risk_premium_assumption_pct": 9.16,
            "beta_assumption": 1.0,
            "initial_book_billion_vnd": 198_783, "explicit_ri_pv_billion_vnd": 26_187,
            "terminal_ri_pv_billion_vnd": 45_146, "reported_equity_billion_vnd": 270_116,
            "reported_shares_billion": 7.78, "reported_ri_per_share_vnd": 34_719,
            "reported_pb_per_share_vnd": 44_859, "ri_weight_pct": 40, "pb_weight_pct": 60,
            "reported_blended_vnd": 40_803, "pb_in_text": 1.6, "pb_in_table": 1.5,
        },
        "annual": {
            "2026": {"pretax_profit_vnd": 42_735_000_000_000, "parent_net_profit_vnd": 33_597_000_000_000,
                     "operating_income_vnd": 98_801_000_000_000, "eps_vnd": 4394, "nim": 0.0211},
            "2027": {"pretax_profit_vnd": 48_602_000_000_000, "parent_net_profit_vnd": 38_210_000_000_000,
                     "operating_income_vnd": 111_624_000_000_000, "eps_vnd": 4998, "nim": 0.0202},
        },
        "notes": "Báo cáo trước ngày BIDV công bố BCTC quý III. Định giá kết hợp thu nhập thặng dư và P/B.",
    },
)
SCOPE = (
    "Mẫu báo cáo công khai đã đối chiếu từng phiên bản. Dự phóng và giá mục tiêu thuộc từng công ty chứng khoán. "
    "EPS và giá mục tiêu giữ nguyên cơ sở số cổ phiếu của báo cáo. Chưa xác minh đồng thuận thị trường."
)


def load(asof, cache_dir, stock_rights):
    from desktop.depreciation_notes import BID_Q3_2026

    records, sources, warnings = [], [], []
    latest_filing = BID_Q3_2026["published"]
    for report in REPORTS:
        if report["published"] > asof:
            continue
        try:
            verified_document(report, cache_dir, max_bytes=4_000_000)
        except (OSError, ValueError, requests.RequestException) as exc:
            warnings.append(f"{report['firm']} · chưa xác minh được bản dự phóng BID: {type(exc).__name__}")
            continue
        per_share_events = [
            {
                "record_date": right["record_date"], "published": right["published"],
                "new_shares_per_existing_share": right["issued"] / right["held"], "source_url": right["url"],
            }
            for right in stock_rights
            if report["report_date"] < right["published"][:10] <= asof and right["held"] > 0
        ]
        records.append({
            **report,
            "age_days": (date.fromisoformat(asof) - date.fromisoformat(report["published"])).days,
            "published_after_q3_filing": report["report_date"] > latest_filing,
            "later_share_distributions": per_share_events,
        })
        sources.append({
            "name": f"{report['firm']} · Dự phóng BID", "url": report["url"],
            "sha256": report["sha256"], "published": report["published"], "status": "verified",
        })
    ranges = {}
    for year in ("2026", "2027"):
        samples = {
            row["firm"]: row["annual"][year]["pretax_profit_vnd"]
            for row in records
            if row["published_after_q3_filing"] and "pretax_profit_vnd" in row["annual"][year]
        }
        if len(samples) >= 2:
            values = list(samples.values())
            ranges[year] = {"count": len(samples), "firms": list(samples), "min_vnd": min(values),
                            "median_vnd": median(values), "max_vnd": max(values)}
    return {"status": "partial" if records and warnings else "available" if records else "unavailable",
            "scope": SCOPE, "records": records, "post_q3_pretax_profit_range": ranges,
            "sources": sources, "warnings": warnings}


def report(coverage):
    if not coverage["records"]:
        return ""

    def value(number, unit=1):
        return f"{number // unit:,}".replace(",", ".") if number is not None else "—"

    text = "\n### Dự phóng BID từ các công ty chứng khoán\n\n"
    text += (
        "Giá mục tiêu và EPS tính bằng đồng/cổ phiếu theo bản gốc. Lợi nhuận trước thuế tính bằng tỷ đồng.\n\n"
        "| Nguồn | Ngày báo cáo | Giá mục tiêu | EPS 2026F / 2027F | LNTT 2026F / 2027F |\n"
        "|---|---|---:|---:|---:|\n"
    )
    later = {}
    for row in coverage["records"]:
        link = f"{row['url']}#page={row['table_page']}"
        date_text = row["report_date"]
        if row["published"] != date_text:
            date_text += f" (đăng {row['published']})"
        eps = " / ".join(value(row["annual"][year].get("eps_vnd")) for year in ("2026", "2027"))
        pbt = " / ".join(value(row["annual"][year].get("pretax_profit_vnd"), 1_000_000_000) for year in ("2026", "2027"))
        target = f"[{value(row['target_vnd'])}]({row['url']}#page={row['target_page']})"
        text += f"| [{row['firm']}]({link}) | {date_text} | {target} | {eps} | {pbt} |\n"
        for notice in row["later_share_distributions"]:
            later[notice["source_url"]] = notice
    for year, sample in coverage["post_q3_pretax_profit_range"].items():
        low = value(sample["min_vnd"], 1_000_000_000)
        high = value(sample["max_vnd"], 1_000_000_000)
        text += f"\nDải LNTT {year}F trong {sample['count']} báo cáo công bố sau BCTC quý III là **{low}–{high} tỷ đồng**.\n"
    for notice in later.values():
        ratio = f"{notice['new_shares_per_existing_share']:.4%}".replace(".", ",")
        text += (
            f"\nVSDC công bố quyền nhận cổ phiếu tỷ lệ **{ratio}**, chốt danh sách ngày **{notice['record_date']}**. "
            f"Cần xác minh cùng cơ sở quyền trước khi so các giá mục tiêu và EPS với giá thị trường. [Thông báo VSDC]({notice['source_url']})\n"
        )
    text += "\n".join(f"- **{row['firm']}** · {row['notes']}" for row in coverage["records"])
    return text + "\n\n" + coverage["scope"] + "\n\n"
