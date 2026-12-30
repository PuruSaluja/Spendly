"""Read queries for the profile page."""

from datetime import date, datetime, timezone

from database.db import get_db


def get_user_by_id(user_id):
    """Return the user's profile details, or None if there is no such user."""
    conn = get_db()
    try:
        user = conn.execute(
            "SELECT name, email, created_at FROM users WHERE id = ?", (user_id,)
        ).fetchone()
    finally:
        conn.close()

    if user is None:
        return None

    # SQLite's datetime('now') is UTC, so convert before picking the month.
    created_at = datetime.fromisoformat(user["created_at"])
    created_at = created_at.replace(tzinfo=timezone.utc).astimezone()

    words = user["name"].split()
    initials = "".join(word[0] for word in words[:1] + words[1:][-1:])
    return {
        "name": user["name"],
        "email": user["email"],
        "member_since": created_at.strftime("%B %Y"),
        "initials": initials.upper(),
    }


def get_summary_stats(user_id, date_from=None, date_to=None):
    """Return total spent, number of transactions and the top category."""
    # date_from and date_to go together; without them every date counts.
    params = (user_id, date_from, date_to, date_from, date_to)
    conn = get_db()
    try:
        totals = conn.execute(
            "SELECT COALESCE(SUM(amount), 0) AS total_spent, "
            "COUNT(*) AS transaction_count "
            "FROM expenses WHERE user_id = ? "
            "AND (? IS NULL OR ? IS NULL OR date BETWEEN ? AND ?)",
            params,
        ).fetchone()
        top = conn.execute(
            "SELECT category FROM expenses WHERE user_id = ? "
            "AND (? IS NULL OR ? IS NULL OR date BETWEEN ? AND ?) "
            "GROUP BY category ORDER BY ROUND(SUM(amount), 2) DESC, category ASC LIMIT 1",
            params,
        ).fetchone()
    finally:
        conn.close()

    return {
        "total_spent": totals["total_spent"],
        "transaction_count": totals["transaction_count"],
        "top_category": top["category"] if top else "—",
    }


def get_recent_transactions(user_id, limit=10, date_from=None, date_to=None):
    """Return the user's latest expenses, newest first."""
    conn = get_db()
    try:
        rows = conn.execute(
            "SELECT id, date, description, category, amount FROM expenses "
            "WHERE user_id = ? AND (? IS NULL OR ? IS NULL OR date BETWEEN ? AND ?) "
            "ORDER BY date DESC, id DESC LIMIT ?",
            (user_id, date_from, date_to, date_from, date_to, limit),
        ).fetchall()
    finally:
        conn.close()

    return [
        {
            "id": row["id"],
            "date": date.fromisoformat(row["date"]).strftime("%d %b %Y"),
            "description": row["description"] or "",
            "category": row["category"],
            "amount": row["amount"],
        }
        for row in rows
    ]


def get_category_breakdown(user_id, date_from=None, date_to=None):
    """Return the total and percentage for each category, highest first."""
    conn = get_db()
    try:
        # Rounding to paise lets equal totals tie despite float addition.
        rows = conn.execute(
            "SELECT category, ROUND(SUM(amount), 2) AS total FROM expenses "
            "WHERE user_id = ? AND (? IS NULL OR ? IS NULL OR date BETWEEN ? AND ?) "
            "GROUP BY category ORDER BY total DESC, category",
            (user_id, date_from, date_to, date_from, date_to),
        ).fetchall()
    finally:
        conn.close()

    grand_total = sum(row["total"] for row in rows)
    if not grand_total:
        return []

    categories = [
        {
            "name": row["category"],
            "amount": row["total"],
            "percent": round(row["total"] * 100 / grand_total),
        }
        for row in rows
    ]
    # The largest category absorbs the rounding remainder, so they total 100.
    categories[0]["percent"] += 100 - sum(c["percent"] for c in categories)
    return categories
