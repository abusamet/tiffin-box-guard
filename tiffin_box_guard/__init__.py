# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Abu Samet Ibna Haque
"""tiffin-box-guard: offline audit for tiffin / office-lunch subscriptions."""

from .core import (
    AuditConfig,
    AuditReport,
    Delivery,
    Payment,
    Subscriber,
    audit,
    mask_phone,
    normalize_phone,
    parse_deliveries,
    parse_payments,
    parse_subscribers,
    plan_meals,
    render_csv,
    render_text,
)

__version__ = "0.1.0"
__author__ = "Abu Samet Ibna Haque"

__all__ = [
    "AuditConfig",
    "AuditReport",
    "Delivery",
    "Payment",
    "Subscriber",
    "audit",
    "mask_phone",
    "normalize_phone",
    "parse_deliveries",
    "parse_payments",
    "parse_subscribers",
    "plan_meals",
    "render_csv",
    "render_text",
    "__version__",
]
