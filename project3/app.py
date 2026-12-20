import os
import sqlite3
from flask import (
    Flask, render_template, request, redirect, url_for, flash,
    get_flashed_messages,
)

app = Flask(__name__)
app.secret_key = "change-this-secret-key"

BASE_DIR = os.path.abspath(os.path.dirname(__file__))
DB_PATH = os.path.join(BASE_DIR, "db.sqlite")
PER_PAGE = 5


def get_db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    """Delete the DB if it exists, then regenerate it."""
    if os.path.exists(DB_PATH):
        os.remove(DB_PATH)

    conn = get_db()
    conn.execute(
        """
        CREATE TABLE employees (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            email TEXT NOT NULL UNIQUE,
            phone TEXT,
            department TEXT NOT NULL,
            position TEXT NOT NULL,
            salary REAL NOT NULL DEFAULT 0
        )
        """
    )
    conn.commit()
    conn.close()


def read_form():
    """Read and validate employee form data. Returns (data, error)."""
    name = request.form.get("name", "").strip()
    email = request.form.get("email", "").strip()
    phone = request.form.get("phone", "").strip()
    department = request.form.get("department", "").strip()
    position = request.form.get("position", "").strip()
    salary = request.form.get("salary", "0").strip()

    if not name or not email or not department or not position:
        return None, "Name, email, department and position are required."
    try:
        salary = float(salary)
    except ValueError:
        return None, "Salary must be a valid number."

    return (name, email, phone, department, position, salary), None


@app.route("/")
def index():
    search = request.args.get("search", "").strip()
    department = request.args.get("department", "").strip()
    page = request.args.get("page", 1, type=int)
    if page < 1:
        page = 1

    conn = get_db()

    where = []
    params = []

    if search:
        where.append("(name LIKE ? OR email LIKE ? OR position LIKE ? OR phone LIKE ?)")
        like = "%" + search + "%"
        params.extend([like, like, like, like])

    if department:
        where.append("department = ?")
        params.append(department)

    where_sql = ("WHERE " + " AND ".join(where)) if where else ""

    total = conn.execute(
        "SELECT COUNT(*) FROM employees " + where_sql, params
    ).fetchone()[0]

    total_pages = max((total + PER_PAGE - 1) // PER_PAGE, 1)
    if page > total_pages:
        page = total_pages
    offset = (page - 1) * PER_PAGE

    rows = conn.execute(
        "SELECT * FROM employees " + where_sql + " ORDER BY id DESC LIMIT ? OFFSET ?",
        params + [PER_PAGE, offset],
    ).fetchall()

    dept_rows = conn.execute(
        "SELECT DISTINCT department FROM employees ORDER BY department"
    ).fetchall()
    conn.close()

    employees = []
    for r in rows:
        employees.append({
            "id": r["id"],
            "name": r["name"],
            "email": r["email"],
            "phone": r["phone"] or "",
            "department": r["department"],
            "position": r["position"],
            "salary": r["salary"],
            "salary_text": "{:.2f}".format(r["salary"]),
        })

    departments = []
    for r in dept_rows:
        departments.append({
            "name": r["department"],
            "selected": r["department"] == department,
        })

    def page_url(p):
        return url_for("index", page=p, search=search, department=department)

    pages = []
    for p in range(1, total_pages + 1):
        pages.append({"number": p, "url": page_url(p), "active": p == page})

    messages = []
    for category, message in get_flashed_messages(with_categories=True):
        messages.append({"category": category, "text": message})

    return render_template(
        "index.html",
        messages=messages,
        employees=employees,
        departments=departments,
        search=search,
        total=total,
        show_pagination=total_pages > 1,
        pages=pages,
        has_prev=page > 1,
        has_next=page < total_pages,
        prev_url=page_url(page - 1),
        next_url=page_url(page + 1),
    )


@app.route("/dashboard")
def dashboard():
    conn = get_db()

    total = conn.execute("SELECT COUNT(*) FROM employees").fetchone()[0]
    payroll = conn.execute("SELECT COALESCE(SUM(salary), 0) FROM employees").fetchone()[0]
    avg_salary = conn.execute("SELECT COALESCE(AVG(salary), 0) FROM employees").fetchone()[0]
    max_salary = conn.execute("SELECT COALESCE(MAX(salary), 0) FROM employees").fetchone()[0]

    dept_rows = conn.execute(
        "SELECT department, COUNT(*) AS cnt, AVG(salary) AS avg_sal "
        "FROM employees GROUP BY department ORDER BY department"
    ).fetchall()

    pos_rows = conn.execute(
        "SELECT position, COUNT(*) AS cnt FROM employees "
        "GROUP BY position ORDER BY cnt DESC, position LIMIT 8"
    ).fetchall()

    salaries = [r["salary"] for r in conn.execute("SELECT salary FROM employees").fetchall()]
    conn.close()

    dept_labels = [r["department"] for r in dept_rows]
    dept_counts = [r["cnt"] for r in dept_rows]
    dept_avg_salary = [round(r["avg_sal"], 2) for r in dept_rows]

    pos_labels = [r["position"] for r in pos_rows]
    pos_counts = [r["cnt"] for r in pos_rows]

    range_labels = ["Below 30k", "30k - 60k", "60k - 100k", "100k and above"]
    range_counts = [0, 0, 0, 0]
    for s in salaries:
        if s < 30000:
            range_counts[0] += 1
        elif s < 60000:
            range_counts[1] += 1
        elif s < 100000:
            range_counts[2] += 1
        else:
            range_counts[3] += 1

    return render_template(
        "dashboard.html",
        has_data=total > 0,
        total=total,
        dept_total=len(dept_labels),
        payroll_text="{:,.2f}".format(payroll),
        avg_text="{:,.2f}".format(avg_salary),
        max_text="{:,.2f}".format(max_salary),
        dept_labels=dept_labels,
        dept_counts=dept_counts,
        dept_avg_salary=dept_avg_salary,
        pos_labels=pos_labels,
        pos_counts=pos_counts,
        range_labels=range_labels,
        range_counts=range_counts,
    )


@app.route("/add", methods=["POST"])
def add_employee():
    data, error = read_form()
    if error:
        flash(error, "danger")
        return redirect(url_for("index"))

    conn = get_db()
    try:
        conn.execute(
            "INSERT INTO employees (name, email, phone, department, position, salary) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            data,
        )
        conn.commit()
        flash("Employee added successfully.", "success")
    except sqlite3.IntegrityError:
        flash("An employee with that email already exists.", "danger")
    finally:
        conn.close()

    return redirect(url_for("index"))


@app.route("/edit/<int:emp_id>", methods=["POST"])
def edit_employee(emp_id):
    data, error = read_form()
    target = request.referrer or url_for("index")
    if error:
        flash(error, "danger")
        return redirect(target)

    conn = get_db()
    try:
        conn.execute(
            "UPDATE employees SET name=?, email=?, phone=?, department=?, "
            "position=?, salary=? WHERE id=?",
            data + (emp_id,),
        )
        conn.commit()
        flash("Employee updated successfully.", "success")
    except sqlite3.IntegrityError:
        flash("An employee with that email already exists.", "danger")
    finally:
        conn.close()

    return redirect(target)


@app.route("/delete/<int:emp_id>", methods=["POST"])
def delete_employee(emp_id):
    conn = get_db()
    conn.execute("DELETE FROM employees WHERE id = ?", (emp_id,))
    conn.commit()
    conn.close()
    flash("Employee deleted successfully.", "success")
    return redirect(request.referrer or url_for("index"))


if __name__ == "__main__":
    # use_reloader=False so init_db() doesn't run twice and wipe data
    init_db()
    app.run(debug=True, use_reloader=False)