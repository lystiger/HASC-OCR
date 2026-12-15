"""Seeds for the screenshot and UI-check scripts: every demo account has seen the tour, so its overlay does not cover
the page being checked. `NEW_OFFICE_USER` is the one office account left without it, for the tour screenshots."""
from datetime import datetime, timezone

NEW_OFFICE_USER = "moi"


def mark_tour_seen(conn, *, except_names=(NEW_OFFICE_USER,)):
    marks = ",".join("?" for _ in except_names)
    with conn:
        conn.execute(f"UPDATE users SET tour_seen_at = ? WHERE tour_seen_at IS NULL AND username NOT IN ({marks})",
                     (datetime.now(timezone.utc).isoformat(), *except_names))
