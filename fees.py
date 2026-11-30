"""FOMO fee schedule on Solana (each side), then minus fees_ref_discount.

$5 to $47.50  -> 2% of the ticket
$47.50 to $190 -> flat $0.95
above $190    -> 0.50%
Then subtract fees_ref_discount (default 0.10 = 10% off through the referral).
Gas = 0; FOMO pays it.
"""

from __future__ import annotations


def fee_usd(ticket_usd: float, ref_discount: float = 0.10) -> float:
    t = float(ticket_usd)
    if t < 5:
        raw = 0.0
    elif t < 47.50:
        raw = t * 0.02
    elif t <= 190:
        raw = 0.95
    else:
        raw = t * 0.005
    disc = max(0.0, min(float(ref_discount), 1.0))
    return raw * (1.0 - disc)


def round_trip_fees(ticket_usd: float, ref_discount: float = 0.10) -> float:
    """Entry + exit, same ticket size (paper approx)."""
    return 2 * fee_usd(ticket_usd, ref_discount)
