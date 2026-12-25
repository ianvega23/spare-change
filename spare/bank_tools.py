"""`spare bank-check`: read-only look at your linked bank, to confirm the setup once."""
from __future__ import annotations

from datetime import date, timedelta

from .core.engine import round_up_cents


def bank_check(bank, today: date | None = None, days: int = 14, out=print) -> int:
    today = today or date.today()
    txns = bank.transactions((today - timedelta(days=days)).isoformat(), today.isoformat())
    out(f"\nLast {days} days: {len(txns)} transactions. Check that purchases show as 'purchase':")
    for t in sorted(txns, key=lambda t: t.date, reverse=True)[:15]:
        kind = "purchase" if t.amount_cents > 0 else "money in / skipped"
        state = "posted" if t.posted else "pending (counted once posted)"
        roundup = f"+${round_up_cents(t.amount_cents) / 100:.2f}" if t.amount_cents > 0 else ""
        out(f"  {t.date}  {t.description[:28]:<28} ${abs(t.amount_cents) / 100:>9.2f}  {kind:<18} {state} {roundup}")
    return 0
