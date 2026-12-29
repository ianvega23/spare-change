"""The closed lists of strings a snapshot may contain. Anything else fails validation.

Free text (messages, reasons, summaries, errors) and ids never reach a snapshot; the exporter maps
them onto these codes. The one exception is the sanitized merchant at transactions.rows.merchant
(spare.export.merchant, docs/adr/0007). Order matters where noted (it is the canonical order).
"""
from __future__ import annotations

__all__ = ["MODES", "STATE_SOURCES", "NULL_REASONS", "POT_BASES", "BROKERS", "ALPACA_ENVS", "BANKS",
           "BLOCKERS", "TARGET_STATUSES", "ALERT_CODES", "RUN_STATUSES", "STALE_REASONS",
           "BANK_STATUSES", "EXECUTION_STATES", "FILL_STATES", "TXN_STATUSES"]

MODES = ("demo", "dry_run", "paper", "live")
STATE_SOURCES = ("git", "directory", "fixture")
NULL_REASONS = ("not_available_yet", "no_data", "not_applicable", "unreadable")
POT_BASES = ("committed", "filled")  # "filled" arrives with money-path fix 3.6
BROKERS = ("alpaca",)
ALPACA_ENVS = ("paper", "live")
BANKS = ("plaid", "teller")  # config.toml still allows teller (docs/adr/0005); the site hides it

# Canonical order: a snapshot lists blockers in exactly this order, once each.
BLOCKERS = ("paused", "disabled", "dry_run", "no_targets", "invalid_targets", "pot_below_minimum",
            "cap_reached", "already_bought_this_week", "config_invalid", "cash_short")
TARGET_STATUSES = ("none", "valid", "invalid")

ALERT_CODES = ("relink", "order_not_ours", "order_dead_refunded", "cash_short",
               "guardrail_block", "other")

# jobs.run_invest records these (config_invalid, paused, error) plus every invest.RunResult status.
RUN_STATUSES = ("not_buy_day", "bought", "dry_run", "no_targets", "cash_short", "invalid", "paused",
                "config_invalid", "error", "disabled", "pot_too_small", "cap_reached",
                "market_closed", "other")
STALE_REASONS = ("none", "never_run", "run_old", "run_failed", "paused")

BANK_STATUSES = ("connected", "relink_required", "failed", "unknown")  # after 3.4
EXECUTION_STATES = ("idle", "pending_submission", "awaiting_reconciliation", "partially_completed",
                    "outcome_unknown", "completed")  # after 3.2
FILL_STATES = ("pending", "filled", "partial", "canceled", "rejected")  # after 3.6

# transactions weeks rows status: first-in-first-out coverage by non-voided buy orders (docs/adr/0007).
# "committed" is an order placed, not a confirmed fill; "waiting" is not yet in an order.
TXN_STATUSES = ("committed", "waiting")
