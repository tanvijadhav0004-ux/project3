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

# Fare per passenger for a one-way trip, by flight class
FARES = {
    "Economy": 4500,
    "Premium Economy": 7000,
    "Business": 12000,
    "First": 20000,
}
TRIP_TYPES = ["One-way", "Round-trip"]
STATUSES = ["Confirmed", "Completed", "Cancelled"]
STATUS_BADGES = {
    "Confirmed": "primary",
    "Completed": "success",
    "Cancelled": "danger",
}
CITIES = [
    "Ahmedabad", "Belagavi", "Bengaluru", "Chennai", "Delhi", "Goa",
    "Hyderabad", "Kolkata", "Mumbai", "Pune",
]
MAX_PASSENGERS = 9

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
            passenger_name TEXT NOT NULL,
            email TEXT NOT NULL,
            phone TEXT NOT NULL,
            source TEXT NOT NULL,
            destination TEXT NOT NULL,
            trip_type TEXT NOT NULL,
            travel_date TEXT NOT NULL,
            return_date TEXT NOT NULL DEFAULT '',
            flight_class TEXT NOT NULL,
            passengers INTEGER NOT NULL CHECK (passengers >= 1),
            total_cost REAL NOT NULL,
            status TEXT NOT NULL DEFAULT 'Confirmed'
        )
        """
    )
    conn.commit()
    conn.close()


# -------------------------------------------------------------- validation
def calc_total(flight_class, passengers, trip_type):
    legs = 2 if trip_type == "Round-trip" else 1
    return float(FARES[flight_class] * passengers * legs)


def parse_date(text):
    return datetime.strptime(text, "%Y-%m-%d").date()


def validate_booking(src):
    """Validate form data. Returns (values, errors)."""
    errors = []
    values = {
        "passenger_name": " ".join(src.get("passenger_name", "").split()),
        "email": src.get("email", "").strip().lower(),
        "phone": src.get("phone", "").strip(),
        "source": src.get("source", "").strip(),
        "destination": src.get("destination", "").strip(),
        "trip_type": src.get("trip_type", "").strip(),
        "travel_date": src.get("travel_date", "").strip(),
        "return_date": src.get("return_date", "").strip(),
        "flight_class": src.get("flight_class", "").strip(),
        "passengers": src.get("passengers", "").strip(),
        "status": src.get("status", "").strip() or "Confirmed",
    }

    # Passenger name
    if not values["passenger_name"]:
        errors.append("Passenger name is required.")
    elif not NAME_RE.match(values["passenger_name"]):
        errors.append(
            "Passenger name must be 2-100 characters, start with a letter and "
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

    # Route
    if values["source"] not in CITIES:
        errors.append("Select a valid departure city.")
    if values["destination"] not in CITIES:
        errors.append("Select a valid destination city.")
    if (
        values["source"] in CITIES
        and values["destination"] in CITIES
        and values["source"] == values["destination"]
    ):
        errors.append("Departure and destination cities must be different.")

    # Trip type and class
    if values["trip_type"] not in TRIP_TYPES:
        errors.append("Select a valid trip type.")
    if values["flight_class"] not in FARES:
        errors.append("Select a valid flight class.")

    # Travel date
    travel = None
    today = date.today()
    if not values["travel_date"]:
        errors.append("Travel date is required.")
    else:
        try:
            travel = parse_date(values["travel_date"])
            if travel < today - timedelta(days=365):
                errors.append("Travel date cannot be more than a year in the past.")
            elif travel > today + timedelta(days=365):
                errors.append("Travel date cannot be more than a year ahead.")
        except ValueError:
            errors.append("Travel date is not a valid date.")
            travel = None

    # Return date (only for round trips)
    if values["trip_type"] == "Round-trip":
        if not values["return_date"]:
            errors.append("Return date is required for a round trip.")
        else:
            try:
                ret = parse_date(values["return_date"])
                if travel is not None and ret < travel:
                    errors.append("Return date cannot be before the travel date.")
                elif ret > today + timedelta(days=400):
                    errors.append("Return date is too far ahead.")
            except ValueError:
                errors.append("Return date is not a valid date.")
    else:
        values["return_date"] = ""

    # Passengers
    passengers = None
    if not values["passengers"]:
        errors.append("Number of passengers is required.")
    else:
        try:
            passengers = int(values["passengers"])
            if passengers < 1 or passengers > MAX_PASSENGERS:
                errors.append(
                    "Passengers must be between 1 and {}.".format(MAX_PASSENGERS)
                )
                passengers = None
        except ValueError:
            errors.append("Passengers must be a whole number.")

    # Status
    if values["status"] not in STATUSES:
        errors.append("Select a valid status.")

    if not errors:
        values["passengers"] = passengers
        values["total_cost"] = calc_total(
            values["flight_class"], passengers, values["trip_type"]
        )

    return values, errors


# ----------------------------------------------------------------- helpers
def default_form():
    return {
        "passenger_name": "",
        "email": "",
        "phone": "",
        "source": "",
        "destination": "",
        "trip_type": "One-way",
        "travel_date": date.today().isoformat(),
        "return_date": "",
        "flight_class": "",
        "passengers": "1",
        "status": "Confirmed",
    }


def options(items, selected, label_fn=None):
    out = []
    for item in items:
        out.append({
            "value": item,
            "label": label_fn(item) if label_fn else item,
            "selected": item == selected,
        })
    return out


def render_home(form=None, errors=None, edit_id=None):
    search = request.args.get("search", "").strip()[:100]
    class_filter = request.args.get("flight_class", "").strip()
    status_filter = request.args.get("status", "").strip()
    if class_filter not in FARES:
        class_filter = ""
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
                    "passenger_name": row["passenger_name"],
                    "email": row["email"],
                    "phone": row["phone"],
                    "source": row["source"],
                    "destination": row["destination"],
                    "trip_type": row["trip_type"],
                    "travel_date": row["travel_date"],
                    "return_date": row["return_date"],
                    "flight_class": row["flight_class"],
                    "passengers": str(row["passengers"]),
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
        where.append(
            "(passenger_name LIKE ? OR email LIKE ? OR phone LIKE ? "
            "OR source LIKE ? OR destination LIKE ?)"
        )
        like = "%" + search + "%"
        params.extend([like, like, like, like, like])
    if class_filter:
        where.append("flight_class = ?")
        params.append(class_filter)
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
        args = {
            "search": search,
            "flight_class": class_filter,
            "status": status_filter,
        }
        args.update(extra)
        return {k: v for k, v in args.items() if v not in ("", None)}

    def page_url(p):
        return url_for("index", **keep(page=p))

    here_url = url_for("index", **keep(page=page))

    bookings = []
    for r in rows:
        bookings.append({
            "id": r["id"],
            "passenger_name": r["passenger_name"],
            "email": r["email"],
            "phone": r["phone"],
            "route": "{} to {}".format(r["source"], r["destination"]),
            "trip_type": r["trip_type"],
            "travel_date": r["travel_date"],
            "return_date": r["return_date"] or "-",
            "flight_class": r["flight_class"],
            "passengers": r["passengers"],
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
            "passenger_name": delete_row["passenger_name"],
            "route": "{} to {}".format(delete_row["source"], delete_row["destination"]),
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

    today = date.today()
    pages = [
        {"number": p, "url": page_url(p), "active": p == page}
        for p in range(1, total_pages + 1)
    ]
    messages = [
        {"category": c, "text": m}
        for c, m in get_flashed_messages(with_categories=True)
    ]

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
        source_options=options(CITIES, form["source"]),
        dest_options=options(CITIES, form["destination"]),
        trip_options=options(TRIP_TYPES, form["trip_type"]),
        class_options=options(
            list(FARES.keys()), form["flight_class"],
            lambda n: "{} - \u20b9{:,} per passenger".format(n, FARES[n]),
        ),
        status_options=options(STATUSES, form["status"]),
        filter_classes=options(list(FARES.keys()), class_filter),
        filter_statuses=options(STATUSES, status_filter),
        fares_text=", ".join(
            "{} \u20b9{:,}".format(n, r) for n, r in FARES.items()
        ),
        max_passengers=MAX_PASSENGERS,
        date_min=(today - timedelta(days=365)).isoformat(),
        date_max=(today + timedelta(days=400)).isoformat(),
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


def save_values(values):
    return (
        values["passenger_name"], values["email"], values["phone"],
        values["source"], values["destination"], values["trip_type"],
        values["travel_date"], values["return_date"], values["flight_class"],
        values["passengers"], values["total_cost"], values["status"],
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
        "INSERT INTO bookings (passenger_name, email, phone, source, destination, "
        "trip_type, travel_date, return_date, flight_class, passengers, "
        "total_cost, status) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        save_values(values),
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
        "UPDATE bookings SET passenger_name=?, email=?, phone=?, source=?, "
        "destination=?, trip_type=?, travel_date=?, return_date=?, "
        "flight_class=?, passengers=?, total_cost=?, status=? WHERE id=?",
        save_values(values) + (booking_id,),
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
        "SELECT COUNT(*), COALESCE(SUM(total_cost), 0), "
        "COALESCE(SUM(passengers), 0), COALESCE(AVG(total_cost), 0) "
        "FROM bookings WHERE status != 'Cancelled'"
    ).fetchone()
    active_count, revenue, passenger_total, avg_value = summary

    class_rows = conn.execute(
        "SELECT flight_class, COUNT(*) AS cnt, COALESCE(SUM(total_cost), 0) AS rev "
        "FROM bookings WHERE status != 'Cancelled' GROUP BY flight_class"
    ).fetchall()
    class_map = {r["flight_class"]: (r["cnt"], r["rev"]) for r in class_rows}
    class_labels = list(FARES.keys())
    class_counts = [class_map.get(n, (0, 0))[0] for n in class_labels]
    class_revenue = [round(class_map.get(n, (0, 0))[1], 2) for n in class_labels]

    status_rows = conn.execute(
        "SELECT status, COUNT(*) AS cnt FROM bookings GROUP BY status"
    ).fetchall()
    status_map = {r["status"]: r["cnt"] for r in status_rows}
    status_labels = list(STATUSES)
    status_counts = [status_map.get(s, 0) for s in status_labels]

    route_rows = conn.execute(
        "SELECT source || ' to ' || destination AS route, COUNT(*) AS cnt "
        "FROM bookings WHERE status != 'Cancelled' "
        "GROUP BY route ORDER BY cnt DESC, route LIMIT 6"
    ).fetchall()
    route_labels = [r["route"] for r in route_rows]
    route_counts = [r["cnt"] for r in route_rows]

    month_rows = conn.execute(
        "SELECT strftime('%Y-%m', travel_date) AS month, SUM(total_cost) AS rev "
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
        passenger_total=passenger_total,
        avg_value_text="{:,.2f}".format(avg_value),
        class_labels=class_labels,
        class_counts=class_counts,
        class_revenue=class_revenue,
        status_labels=status_labels,
        status_counts=status_counts,
        route_labels=route_labels,
        route_counts=route_counts,
        month_labels=month_labels,
        month_revenue=month_revenue,
    )


init_db()

if __name__ == "__main__":
    app.run(debug=True)