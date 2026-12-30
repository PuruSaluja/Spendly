import os
import sqlite3
from datetime import date

from werkzeug.security import check_password_hash, generate_password_hash

DB_PATH = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "expense_tracker.db",
)

CATEGORIES = [
    "Food",
    "Transport",
    "Bills",
    "Health",
    "Entertainment",
    "Shopping",
    "Other",
]


def get_db():
    """Return a SQLite connection with Row access and foreign keys enforced."""
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def create_user(name, email, password):
    """Insert a user and return the new id, or None if the email is taken."""
    conn = get_db()
    try:
        with conn:
            cur = conn.execute(
                "INSERT INTO users (name, email, password_hash) VALUES (?, ?, ?)",
                (name, email, generate_password_hash(password)),
            )
        return cur.lastrowid
    except sqlite3.IntegrityError:
        return None
    finally:
        conn.close()


def verify_user(email, password):
    """Return the user row if the email and password match, otherwise None."""
    conn = get_db()
    try:
        user = conn.execute("SELECT * FROM users WHERE email = ?", (email,)).fetchone()
    finally:
        conn.close()

    if user is None or not check_password_hash(user["password_hash"], password):
        return None
    return user


def create_expense(user_id, amount, category, date, description):
    """Insert an expense and return its new id."""
    conn = get_db()
    try:
        with conn:
            cur = conn.execute(
                "INSERT INTO expenses (user_id, amount, category, date, description) "
                "VALUES (?, ?, ?, ?, ?)",
                (user_id, amount, category, date, description),
            )
        return cur.lastrowid
    finally:
        conn.close()


def get_expense(expense_id, user_id):
    """Return the user's expense row, or None if they have no such expense."""
    # A URL can carry an id too big for SQLite, which would raise, not miss.
    if isinstance(expense_id, int) and expense_id > 2**63 - 1:
        return None

    conn = get_db()
    try:
        return conn.execute(
            "SELECT id, amount, category, date, description FROM expenses "
            "WHERE id = ? AND user_id = ?",
            (expense_id, user_id),
        ).fetchone()
    finally:
        conn.close()


def update_expense(expense_id, user_id, amount, category, date, description):
    """Change one of the user's expenses."""
    conn = get_db()
    try:
        with conn:
            conn.execute(
                "UPDATE expenses SET amount = ?, category = ?, date = ?, "
                "description = ? WHERE id = ? AND user_id = ?",
                (amount, category, date, description, expense_id, user_id),
            )
    finally:
        conn.close()


def delete_expense(expense_id, user_id):
    """Remove one of the user's expenses."""
    conn = get_db()
    try:
        with conn:
            conn.execute(
                "DELETE FROM expenses WHERE id = ? AND user_id = ?",
                (expense_id, user_id),
            )
    finally:
        conn.close()


def init_db():
    """Create all tables if they do not already exist."""
    conn = get_db()
    try:
        with conn:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS users (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT NOT NULL,
                    email TEXT NOT NULL UNIQUE,
                    password_hash TEXT NOT NULL,
                    created_at TEXT DEFAULT (datetime('now'))
                )
                """)
            conn.execute("""
                CREATE TABLE IF NOT EXISTS expenses (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id INTEGER NOT NULL REFERENCES users(id),
                    amount REAL NOT NULL,
                    category TEXT NOT NULL,
                    date TEXT NOT NULL,
                    description TEXT,
                    created_at TEXT DEFAULT (datetime('now'))
                )
                """)
    finally:
        conn.close()


def seed_db():
    """Insert a demo user and sample expenses, once."""
    conn = get_db()
    try:
        if conn.execute("SELECT COUNT(*) FROM users").fetchone()[0] > 0:
            return

        today = date.today()

        entries = [
            (42.50, "Food", "Weekly groceries"),
            (18.00, "Transport", "Metro card top-up"),
            (120.00, "Bills", "Electricity bill"),
            (35.75, "Health", "Pharmacy"),
            (24.99, "Entertainment", "Movie night"),
            (89.90, "Shopping", "New running shoes"),
            (15.00, "Other", "Gift card"),
            (27.40, "Food", "Dinner out"),
        ]

        # Spread evenly from the 1st of the month up to today, so dates stay
        # in the current month and are never in the future.
        last = len(entries) - 1
        samples = [
            (
                amount,
                category,
                date(
                    today.year,
                    today.month,
                    1 + round(i * (today.day - 1) / last),
                ).isoformat(),
                description,
            )
            for i, (amount, category, description) in enumerate(entries)
        ]

        with conn:
            cur = conn.execute(
                "INSERT INTO users (name, email, password_hash) VALUES (?, ?, ?)",
                ("Demo User", "demo@spendly.com", generate_password_hash("demo123")),
            )
            user_id = cur.lastrowid
            conn.executemany(
                "INSERT INTO expenses (user_id, amount, category, date, description) "
                "VALUES (?, ?, ?, ?, ?)",
                [(user_id, amt, cat, d, desc) for amt, cat, d, desc in samples],
            )
    finally:
        conn.close()
