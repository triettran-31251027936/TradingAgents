"""Retain the exact evidence associated with an interrupted desktop analysis."""

from __future__ import annotations

import json
import re
from pathlib import Path

from desktop.vietnam import digest, write_json
from tradingagents.graph.checkpointer import checkpoint_step


def _directory(cache_dir):
    directory = Path(cache_dir) / "desktop-evidence-checkpoints"
    if directory.is_symlink():
        raise ValueError("Thư mục dữ liệu checkpoint không được là liên kết.")
    return directory


class EvidenceCheckpoint:
    def __init__(self, cache_dir, key):
        if not re.fullmatch(r"[0-9a-f]{64}", key):
            raise ValueError("Mã dữ liệu checkpoint không hợp lệ.")
        self.cache_dir = cache_dir
        self.path = _directory(cache_dir) / f"{key}.json"

    def load(self, ticker, day):
        try:
            if self.path.is_symlink():
                raise ValueError("Evidence checkpoint is a symlink")
            if not self.path.exists():
                return None
            receipt = json.loads(self.path.read_text(encoding="utf-8"))
            evidence = receipt["evidence"]
            quant = evidence["quant"]
            signature = evidence["run_signature"]
            if (
                evidence["version"] != 1 or evidence["key"] != self.path.stem
                or quant["ticker"] != ticker or quant["analysis_date"] != day
                or receipt["sha256"] != digest(evidence)
                or not isinstance(signature, str) or not signature
            ):
                raise ValueError("Evidence checkpoint identity mismatch")
            if checkpoint_step(self.cache_dir, ticker, day, signature) is None:
                return None
            return evidence
        except (OSError, TypeError, KeyError, ValueError) as exc:
            raise ValueError(
                "Không xác minh được bộ dữ liệu đã lưu của checkpoint. "
                "Kiểm tra checkpoint trước khi chạy lại để tránh lặp lượt gọi model."
            ) from exc

    def save(self, quant, portfolio_risk, paper_fingerprint, signature):
        evidence = {
            "version": 1,
            "key": self.path.stem,
            "run_signature": signature,
            "quant": quant,
            "portfolio_risk": portfolio_risk,
            "paper_fingerprint": paper_fingerprint,
        }
        write_json(self.path, {"evidence": evidence, "sha256": digest(evidence)})

    def clear(self):
        self.path.unlink(missing_ok=True)


def clear_all(cache_dir):
    for path in _directory(cache_dir).glob("*.json"):
        if re.fullmatch(r"[0-9a-f]{64}", path.stem):
            path.unlink(missing_ok=True)
