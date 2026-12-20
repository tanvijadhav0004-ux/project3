import os
import re
import sqlite3
from datetime import date, datetime, timedelta
from flask import (
    Flask, render_template, request, redirect, url_for, flash,
    get_flashed_messages,
)

app = Flask(__name__)
app.secret_key = "change-this-secret-key"

BASE_DIR = os.path.abspath(os.path.dirname(__file__))
DB_PATH = os.path.join(BASE_DIR, "db.sqlite")
PER_PAGE = 5

# Room type -> price per night (used to calculate the total cost automatically)
ROOM_RATES = {"Single": 1500, "Double": 2500, "Deluxe": 4000, "Suite": 7000}
STATUSES = ["Booked", "Checked-in", "Checked-out", "Cancelled"]
STATUS_BADGES = {
    "Booked": "primary",
    "Checked-in": "success",
    "Checked-out": "secondary",
    "Cancelled": "danger",
}
MAX_DAYS = 90

NAME_RE = re.compile(r"^[A-Za-z][A-Za-z .'\-]{1,99}$")
EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}$")
PHONE_RE = re.compile(r"^(?:\+91|91|0)?([6-9][0-9]{9})$")


# ---------------------------------------------------------------- database
def get_db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    """Create db.sqlite and the bookings table if they do not exist."""
    conn = get_db()
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS bookings (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            guest_name TEXT NOT NULL,
            email TEXT NOT NULL,
            phone TEXT NOT NULL,
            room_type TEXT NOT NULL,
            check_in TEXT NOT NULL,
            days INTEGER NOT NULL CHECK (days >= 1),
            total_cost REAL NOT NULL,
            status TEXT NOT NULL DEFAULT 'Booked'
        )
        """
    )
    conn.commit()
    conn.close()


# -------------------------------------------------------------- validation
def calc_total(room_type, days):
    return float(ROOM_RATES[room_type] * days)


def validate_booking(src):
    """Validate form data. Returns (values, errors)."""
    errors = []
    values = {
        "guest_name": " ".join(src.get("guest_name", "").split()),
        "email": src.get("email", "").strip().lower(),
        "phone": src.get("phone", "").strip(),
        "room_type": src.get("room_type", "").strip(),
        "check_in": src.get("check_in", "").strip(),
        "days": src.get("days", "").strip(),
        "status": src.get("status", "").strip() or "Booked",
    }

    # Guest name
    if not values["guest_name"]:
        errors.append("Guest name is required.")
    elif not NAME_RE.match(values["guest_name"]):
        errors.append(
            "Guest name must be 2-100 characters, start with a letter and "
            "contain only letters, spaces, dots, apostrophes or hyphens."
        )

    # Email
    if not values["email"]:
        errors.append("Email is required.")
    elif len(values["email"]) > 120:
        errors.append("Email must be at most 120 characters.")
    elif not EMAIL_RE.match(values["email"]) or ".." in values["email"]:
        errors.append("Enter a valid email address (for example name@example.com).")

    # Phone (10-digit Indian mobile, optional +91 / 91 / 0 prefix)
    if not values["phone"]:
        errors.append("Phone number is required.")
    else:
        cleaned = re.sub(r"[\s\-()]", "", values["phone"])
        match = PHONE_RE.match(cleaned)
        if match:
            values["phone"] = match.group(1)
        else:
            errors.append(
                "Phone must be a 10-digit mobile number starting with 6-9 "
                "(optional +91 prefix)."
            )

    # Room type
    if values["room_type"] not in ROOM_RATES:
        errors.append("Select a valid room type.")

    # Check-in date
    check_in_date = None
    if not values["check_in"]:
        errors.append("Check-in date is required.")
    else:
        try:
            check_in_date = datetime.strptime(values["check_in"], "%Y-%m-%d").date()
            today = date.today()
            if check_in_date < today - timedelta(days=365):
                errors.append("Check-in date cannot be more than a year in the past.")
            elif check_in_date > today + timedelta(days=730):
                errors.append("Check-in date cannot be more than 2 years ahead.")
        except ValueError:
            errors.append("Check-in date is not a valid date.")

    # Number of days
    days = None
    if not values["days"]:
        errors.append("Number of days is required.")
    else:
        try:
            days = int(values["days"])
            if days < 1 or days > MAX_DAYS:
                errors.append("Number of days must be between 1 and {}.".format(MAX_DAYS))
                days = None
        except ValueError:
            errors.append("Number of days must be a whole number.")

    # Status
    if values["status"] not in STATUSES:
        errors.append("Select a valid status.")

    if not errors:
        values["days"] = days
        values["total_cost"] = calc_total(values["room_type"], days)

    return values, errors


# ----------------------------------------------------------------- helpers
def default_form():
    return {
        "guest_name": "",
        "email": "",
        "phone": "",
        "room_type": "",
        "check_in": date.today().isoformat(),
        "days": "1",
        "status": "Booked",
    }


def render_home(form=None, errors=None, edit_id=None):
    search = request.args.get("search", "").strip()[:100]
    room_filter = request.args.get("room_type", "").strip()
    status_filter = request.args.get("status", "").strip()
    if room_filter not in ROOM_RATES:
        room_filter = ""
    if status_filter not in STATUSES:
        status_filter = ""
    page = request.args.get("page", 1, type=int) or 1
    if page < 1:
        page = 1

    errors = list(errors or [])
    conn = get_db()

    # Edit mode: load the booking into the form
    if form is None:
        edit_arg = request.args.get("edit", type=int)
        if edit_arg:
            row = conn.execute(
                "SELECT * FROM bookings WHERE id = ?", (edit_arg,)
            ).fetchone()
            if row:
                edit_id = row["id"]
                form = {
                    "guest_name": row["guest_name"],
                    "email": row["email"],
                    "phone": row["phone"],
                    "room_type": row["room_type"],
                    "check_in": row["check_in"],
                    "days": str(row["days"]),
                    "status": row["status"],
                }
            else:
                errors.append("Booking not found.")
    if form is None:
        form = default_form()

    # Delete confirmation (no JavaScript needed)
    delete_row = None
    delete_arg = request.args.get("confirm_delete", type=int)
    if delete_arg:
        delete_row = conn.execute(
            "SELECT * FROM bookings WHERE id = ?", (delete_arg,)
        ).fetchone()

    # Search + filter + pagination
    where = []
    params = []
    if search:
        where.append("(guest_name LIKE ? OR email LIKE ? OR phone LIKE ?)")
        like = "%" + search + "%"
        params.extend([like, like, like])
    if room_filter:
        where.append("room_type = ?")
        params.append(room_filter)
    if status_filter:
        where.append("status = ?")
        params.append(status_filter)
    where_sql = ("WHERE " + " AND ".join(where)) if where else ""

    total = conn.execute(
        "SELECT COUNT(*) FROM bookings " + where_sql, params
    ).fetchone()[0]
    total_pages = max((total + PER_PAGE - 1) // PER_PAGE, 1)
    if page > total_pages:
        page = total_pages
    offset = (page - 1) * PER_PAGE

    rows = conn.execute(
        "SELECT * FROM bookings " + where_sql + " ORDER BY id DESC LIMIT ? OFFSET ?",
        params + [PER_PAGE, offset],
    ).fetchall()
    conn.close()

    def keep(**extra):
        args = {"search": search, "room_type": room_filter, "status": status_filter}
        args.update(extra)
        return {k: v for k, v in args.items() if v not in ("", None)}

    def page_url(p):
        return url_for("index", **keep(page=p))

    here_url = url_for("index", **keep(page=page))

    bookings = []
    for r in rows:
        check_out = datetime.strptime(r["check_in"], "%Y-%m-%d").date() + timedelta(days=r["days"])
        bookings.append({
            "id": r["id"],
            "guest_name": r["guest_name"],
            "email": r["email"],
            "phone": r["phone"],
            "room_type": r["room_type"],
            "check_in": r["check_in"],
            "check_out": check_out.isoformat(),
            "days": r["days"],
            "cost_text": "{:,.2f}".format(r["total_cost"]),
            "status": r["status"],
            "badge": STATUS_BADGES.get(r["status"], "secondary"),
            "edit_url": url_for("index", **keep(page=page, edit=r["id"])),
            "delete_url": url_for("index", **keep(page=page, confirm_delete=r["id"])),
        })

    delete_target = None
    if delete_row:
        delete_target = {
            "id": delete_row["id"],
            "guest_name": delete_row["guest_name"],
            "action": url_for("delete_booking", booking_id=delete_row["id"]),
            "cancel_url": here_url,
        }

    editing = edit_id is not None
    if editing:
        form_action = url_for("update_booking", booking_id=edit_id)
        form_title = "Edit Booking #{}".format(edit_id)
        submit_label = "Update Booking"
    else:
        form_action = url_for("add_booking")
        form_title = "Add New Booking"
        submit_label = "Save Booking"

    room_options = [
        {
            "value": name,
            "label": "{} - \u20b9{:,} per night".format(name, rate),
            "selected": name == form["room_type"],
        }
        for name, rate in ROOM_RATES.items()
    ]
    status_options = [
        {"value": s, "selected": s == form["status"]} for s in STATUSES
    ]
    filter_rooms = [
        {"value": name, "selected": name == room_filter} for name in ROOM_RATES
    ]
    filter_statuses = [
        {"value": s, "selected": s == status_filter} for s in STATUSES
    ]

    pages = [
        {"number": p, "url": page_url(p), "active": p == page}
        for p in range(1, total_pages + 1)
    ]

    messages = [
        {"category": c, "text": m}
        for c, m in get_flashed_messages(with_categories=True)
    ]

    today = date.today()
    return render_template(
        "index.html",
        messages=messages,
        errors=errors,
        delete_target=delete_target,
        form=form,
        editing=editing,
        form_action=form_action,
        form_title=form_title,
        submit_label=submit_label,
        cancel_url=here_url,
        room_options=room_options,
        status_options=status_options,
        filter_rooms=filter_rooms,
        filter_statuses=filter_statuses,
        rates_text=", ".join(
            "{} \u20b9{:,}".format(n, r) for n, r in ROOM_RATES.items()
        ),
        max_days=MAX_DAYS,
        check_in_min=(today - timedelta(days=365)).isoformat(),
        check_in_max=(today + timedelta(days=730)).isoformat(),
        search=search,
        bookings=bookings,
        total=total,
        show_pagination=total_pages > 1,
        pages=pages,
        has_prev=page > 1,
        has_next=page < total_pages,
        prev_url=page_url(page - 1),
        next_url=page_url(page + 1),
    )


# ------------------------------------------------------------------ routes
@app.route("/")
def index():
    return render_home()


@app.route("/add", methods=["POST"])
def add_booking():
    values, errors = validate_booking(request.form)
    if errors:
        return render_home(form=values, errors=errors)

    conn = get_db()
    conn.execute(
        "INSERT INTO bookings (guest_name, email, phone, room_type, check_in, "
        "days, total_cost, status) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (
            values["guest_name"], values["email"], values["phone"],
            values["room_type"], values["check_in"], values["days"],
            values["total_cost"], values["status"],
        ),
    )
    conn.commit()
    conn.close()
    flash(
        "Booking added. Total cost: \u20b9{:,.2f}".format(values["total_cost"]),
        "success",
    )
    return redirect(url_for("index"))


@app.route("/update/<int:booking_id>", methods=["POST"])
def update_booking(booking_id):
    conn = get_db()
    exists = conn.execute(
        "SELECT id FROM bookings WHERE id = ?", (booking_id,)
    ).fetchone()
    if not exists:
        conn.close()
        flash("Booking not found. It may have been deleted.", "danger")
        return redirect(url_for("index"))

    values, errors = validate_booking(request.form)
    if errors:
        conn.close()
        return render_home(form=values, errors=errors, edit_id=booking_id)

    conn.execute(
        "UPDATE bookings SET guest_name=?, email=?, phone=?, room_type=?, "
        "check_in=?, days=?, total_cost=?, status=? WHERE id=?",
        (
            values["guest_name"], values["email"], values["phone"],
            values["room_type"], values["check_in"], values["days"],
            values["total_cost"], values["status"], booking_id,
        ),
    )
    conn.commit()
    conn.close()
    flash(
        "Booking updated. Total cost: \u20b9{:,.2f}".format(values["total_cost"]),
        "success",
    )
    return redirect(url_for("index"))


@app.route("/delete/<int:booking_id>", methods=["POST"])
def delete_booking(booking_id):
    conn = get_db()
    cur = conn.execute("DELETE FROM bookings WHERE id = ?", (booking_id,))
    conn.commit()
    conn.close()
    if cur.rowcount == 0:
        flash("Booking not found. It may have been deleted already.", "danger")
    else:
        flash("Booking deleted successfully.", "success")
    return redirect(url_for("index"))


@app.route("/dashboard")
def dashboard():
    conn = get_db()

    total_bookings = conn.execute("SELECT COUNT(*) FROM bookings").fetchone()[0]

    # Revenue figures ignore cancelled bookings
    summary = conn.execute(
        "SELECT COUNT(*), COALESCE(SUM(total_cost), 0), COALESCE(AVG(days), 0), "
        "COALESCE(AVG(total_cost), 0) FROM bookings WHERE status != 'Cancelled'"
    ).fetchone()
    active_count, revenue, avg_days, avg_value = summary

    room_rows = conn.execute(
        "SELECT room_type, COUNT(*) AS cnt, COALESCE(SUM(total_cost), 0) AS rev "
        "FROM bookings WHERE status != 'Cancelled' GROUP BY room_type"
    ).fetchall()
    room_map = {r["room_type"]: (r["cnt"], r["rev"]) for r in room_rows}
    room_labels = list(ROOM_RATES.keys())
    room_counts = [room_map.get(n, (0, 0))[0] for n in room_labels]
    room_revenue = [round(room_map.get(n, (0, 0))[1], 2) for n in room_labels]

    status_rows = conn.execute(
        "SELECT status, COUNT(*) AS cnt FROM bookings GROUP BY status"
    ).fetchall()
    status_map = {r["status"]: r["cnt"] for r in status_rows}
    status_labels = list(STATUSES)
    status_counts = [status_map.get(s, 0) for s in status_labels]

    month_rows = conn.execute(
        "SELECT strftime('%Y-%m', check_in) AS month, SUM(total_cost) AS rev "
        "FROM bookings WHERE status != 'Cancelled' "
        "GROUP BY month ORDER BY month"
    ).fetchall()
    month_rows = month_rows[-12:]
    month_labels = [r["month"] for r in month_rows]
    month_revenue = [round(r["rev"], 2) for r in month_rows]
    conn.close()

    return render_template(
        "dashboard.html",
        has_data=total_bookings > 0,
        total_bookings=total_bookings,
        active_count=active_count,
        revenue_text="{:,.2f}".format(revenue),
        avg_days_text="{:.1f}".format(avg_days),
        avg_value_text="{:,.2f}".format(avg_value),
        room_labels=room_labels,
        room_counts=room_counts,
        room_revenue=room_revenue,
        status_labels=status_labels,
        status_counts=status_counts,
        month_labels=month_labels,
        month_revenue=month_revenue,
    )


init_db()

if __name__ == "__main__":
    app.run(debug=True)