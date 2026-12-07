import calendar
import csv
import io
import os
import sqlite3
from datetime import datetime, timedelta
from functools import wraps

from dotenv import load_dotenv
from flask import (
    Flask,
    Response,
    flash,
    redirect,
    render_template,
    request,
    session,
    url_for,
)

load_dotenv()

app = Flask(__name__)
app.secret_key = os.environ.get("SECRET_KEY", "enterprise_resource_tracker_sso_ready")
DB_NAME = "resource_tracker.db"
DATABASE_URL = os.environ.get("DATABASE_URL")

TIME_SLOTS = [
    "08:00 AM", "08:30 AM", "09:00 AM", "09:30 AM",
    "10:00 AM", "10:30 AM", "11:00 AM", "11:30 AM",
    "12:00 PM", "12:30 PM", "01:00 PM", "01:30 PM",
    "02:00 PM", "02:30 PM", "03:00 PM", "03:30 PM",
    "04:00 PM", "04:30 PM", "05:00 PM", "05:30 PM",
    "06:00 PM"
]

STANDARD_JOB_TITLES = [
    "Project Manager",
    "Senior Project Manager",
    "Solution Architect",
    "Lead Solution Architect",
    "Delivery Lead",
    "Business Analyst"
]

VALID_LOG_PERIODS = ("daily", "weekly", "monthly", "cumulative")


class UniqueConstraintError(Exception):
    pass


class DBConnection:
    def __init__(self, raw_conn, is_postgres):
        self._conn = raw_conn
        self.is_postgres = is_postgres

    def _adapt_sql(self, sql):
        if not self.is_postgres:
            return sql
        return sql.replace("?", "%s").replace(
            "INTEGER PRIMARY KEY AUTOINCREMENT", "SERIAL PRIMARY KEY"
        )

    def _wrap_cursor(self, cur):
        if not self.is_postgres:
            return cur
        orig_fetchone = cur.fetchone

        def _fetchone():
            row = orig_fetchone()
            if row is None:
                return None
            if len(row) == 1:
                return (next(iter(row.values())),)
            return row

        cur.fetchone = _fetchone
        return cur

    def execute(self, sql, params=()):
        adapted = self._adapt_sql(sql)
        try:
            if self.is_postgres:
                import psycopg2.extras
                cur = self._conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor)
                cur.execute(adapted, params)
                return self._wrap_cursor(cur)
            return self._conn.execute(adapted, params)
        except sqlite3.IntegrityError as exc:
            raise UniqueConstraintError(str(exc)) from exc
        except Exception as exc:
            if self.is_postgres:
                import psycopg2
                if isinstance(exc, psycopg2.IntegrityError):
                    self._conn.rollback()
                    raise UniqueConstraintError(str(exc)) from exc
            raise

    def executemany(self, sql, seq_of_params):
        adapted = self._adapt_sql(sql)
        try:
            if self.is_postgres:
                import psycopg2.extras
                cur = self._conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor)
                cur.executemany(adapted, seq_of_params)
                return self._wrap_cursor(cur)
            return self._conn.executemany(adapted, seq_of_params)
        except sqlite3.IntegrityError as exc:
            raise UniqueConstraintError(str(exc)) from exc
        except Exception as exc:
            if self.is_postgres:
                import psycopg2
                if isinstance(exc, psycopg2.IntegrityError):
                    self._conn.rollback()
                    raise UniqueConstraintError(str(exc)) from exc
            raise

    def commit(self):
        self._conn.commit()

    def close(self):
        self._conn.close()


def get_db():
    if DATABASE_URL:
        import psycopg2
        raw_conn = psycopg2.connect(DATABASE_URL)
        return DBConnection(raw_conn, is_postgres=True)
    raw_conn = sqlite3.connect(DB_NAME)
    raw_conn.row_factory = sqlite3.Row
    return DBConnection(raw_conn, is_postgres=False)


def init_db():
    conn = get_db()
    conn.execute("""
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            email TEXT UNIQUE NOT NULL,
            password TEXT NOT NULL,
            full_name TEXT NOT NULL,
            job_title TEXT NOT NULL,
            sa_specialization TEXT DEFAULT '',
            is_admin INTEGER NOT NULL DEFAULT 0,
            is_sa INTEGER NOT NULL DEFAULT 0
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS solution_architects (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT UNIQUE NOT NULL,
            email TEXT,
            item TEXT NOT NULL
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS projects (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            project_name TEXT UNIQUE NOT NULL,
            project_manager TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'Approved',
            requested_by TEXT
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS resource_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            date TEXT NOT NULL,
            resource_name TEXT NOT NULL,
            item TEXT NOT NULL,
            project TEXT NOT NULL,
            project_manager TEXT NOT NULL,
            requestor TEXT NOT NULL,
            start_time TEXT NOT NULL,
            end_time TEXT NOT NULL,
            remarks TEXT
        )
    """)
    conn.commit()

    if conn.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 0:
        conn.executemany(
            "INSERT INTO users (email, password, full_name, job_title, sa_specialization, is_admin, is_sa) VALUES (?, ?, ?, ?, ?, ?, ?)",
            [
                ("admin@company.com", "admin123", "System Admin", "IT Operations Lead", "", 1, 0),
                ("denver.balan@company.com", "denver123", "Denver Balan", "Senior Project Manager", "", 0, 0),
                ("vishan.s@company.com", "vishan123", "Vishan S", "Lead Solution Architect", "Lead Solution Architect", 1, 1),
                ("chandana.k@company.com", "chandana123", "Chandana K", "Solution Architect", "Solution Architect - PP", 0, 1),
                ("chandika@company.com", "chandika123", "Chandika", "Solution Architect", "Solution Architect - Non SAP", 0, 1),
            ]
        )

    if conn.execute("SELECT COUNT(*) FROM solution_architects").fetchone()[0] == 0:
        conn.executemany(
            "INSERT INTO solution_architects (name, email, item) VALUES (?, ?, ?)",
            [
                ("Chandana K", "chandana.k@company.com", "Solution Architect - PP"),
                ("Chandika", "chandika@company.com", "Solution Architect - Non SAP"),
                ("Vishan S", "vishan.s@company.com", "Lead Solution Architect"),
            ]
        )

    if conn.execute("SELECT COUNT(*) FROM projects").fetchone()[0] == 0:
        conn.executemany(
            "INSERT INTO projects (project_name, project_manager, status, requested_by) VALUES (?, ?, ?, ?)",
            [
                ("IBP", "Denver Balan", "Approved", "System Admin"),
                ("Meta CI", "Denver Balan", "Approved", "System Admin"),
            ]
        )

    conn.commit()
    conn.close()


def sync_sa_record(conn, full_name, email, is_sa, sa_specialization, job_title):
    if is_sa:
        spec = sa_specialization.strip() if sa_specialization.strip() else job_title
        existing = conn.execute(
            "SELECT id FROM solution_architects WHERE email = ? OR name = ?",
            (email, full_name)
        ).fetchone()
        if existing:
            conn.execute(
                "UPDATE solution_architects SET name = ?, email = ?, item = ? WHERE id = ?",
                (full_name, email, spec, existing["id"])
            )
        else:
            conn.execute(
                "INSERT INTO solution_architects (name, email, item) VALUES (?, ?, ?)",
                (full_name, email, spec)
            )
    else:
        conn.execute(
            "DELETE FROM solution_architects WHERE email = ? OR name = ?",
            (email, full_name)
        )


def get_project_managers(conn):
    return conn.execute(
        "SELECT full_name, job_title FROM users WHERE LOWER(job_title) LIKE '%project manager%' ORDER BY full_name ASC"
    ).fetchall()


def send_admin_notification(project_name, pm_name, requested_by):
    print(f"[EMAIL ALERT TO ADMINS] New Project '{project_name}' (PM: {pm_name}) requested by {requested_by}.")


def time_to_minutes(time_str):
    parts = time_str.split(" ")
    hh, mm = map(int, parts[0].split(":"))
    period = parts[1]
    if period == "PM" and hh != 12:
        hh += 12
    if period == "AM" and hh == 12:
        hh = 0
    return hh * 60 + mm


def can_view_booking_details(booking, user_name, is_admin, is_sa):
    if is_admin:
        return True
    if booking["project_manager"] == user_name or booking["requestor"] == user_name:
        return True
    if is_sa and booking["resource_name"] == user_name:
        return True
    return False


def get_period_window(selected_date_str, period):
    try:
        anchor = datetime.strptime(selected_date_str, "%Y-%m-%d").date()
    except ValueError:
        anchor = datetime.now().date()

    if period == "daily":
        return anchor, anchor, selected_date_str
    if period == "weekly":
        week_start = anchor - timedelta(days=anchor.weekday())
        week_end = week_start + timedelta(days=6)
        return week_start, week_end, f"{week_start.strftime('%Y-%m-%d')} to {week_end.strftime('%Y-%m-%d')}"
    if period == "monthly":
        last_day = calendar.monthrange(anchor.year, anchor.month)[1]
        month_start = anchor.replace(day=1)
        month_end = anchor.replace(day=last_day)
        return month_start, month_end, anchor.strftime("%B %Y")
    return None, None, "All dates"


def filter_logs_by_period(logs, selected_date_str, period):
    if period == "cumulative":
        return list(logs)
    start_date, end_date, _ = get_period_window(selected_date_str, period)
    filtered = []
    for row in logs:
        try:
            row_date = datetime.strptime(row["date"], "%Y-%m-%d").date()
        except ValueError:
            continue
        if start_date <= row_date <= end_date:
            filtered.append(row)
    return filtered


def matches_dashboard_filters(row, selected_project, selected_sa):
    if selected_project and selected_project != "ALL" and row["project"] != selected_project:
        return False
    if selected_sa and selected_sa != "ALL" and row["resource_name"] != selected_sa:
        return False
    return True


@app.context_processor
def inject_globals():
    pending_count = 0
    if "user_id" in session and session.get("is_admin"):
        conn = get_db()
        try:
            pending_count = conn.execute("SELECT COUNT(*) FROM projects WHERE status = 'Pending'").fetchone()[0]
        finally:
            conn.close()
    return dict(pending_project_count=pending_count)


def login_required(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        if "user_id" not in session:
            return redirect(url_for("home"))
        return f(*args, **kwargs)
    return decorated


def admin_required(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        if not session.get("is_admin"):
            flash("Access denied: Administrator privileges required.", "error")
            return redirect(url_for("dashboard"))
        return f(*args, **kwargs)
    return decorated


# ---------------- AUTH & ROLE SWITCHING ROUTES ----------------
@app.route("/", methods=["GET"])
def home():
    if "user_id" in session:
        return redirect(url_for("admin_dashboard") if session.get("active_mode") == "admin" else url_for("dashboard"))
    return render_template("login.html")


@app.route("/login", methods=["POST"])
def login():
    email = request.form.get("email", "").strip().lower()
    password = request.form.get("password", "").strip()
    sso_mode = request.form.get("sso_mode", "")

    conn = get_db()
    try:
        if sso_mode == "microsoft":
            user = conn.execute("SELECT * FROM users WHERE email = 'vishan.s@company.com'").fetchone()
        else:
            user = conn.execute(
                "SELECT * FROM users WHERE LOWER(email) = ? AND password = ?",
                (email, password)
            ).fetchone()
    finally:
        conn.close()

    if not user:
        flash("Invalid corporate email or password.", "error")
        return redirect(url_for("home"))

    session["user_id"] = user["id"]
    session["email"] = user["email"]
    session["full_name"] = user["full_name"]
    session["job_title"] = user["job_title"]
    session["is_admin"] = bool(user["is_admin"])
    session["is_sa"] = bool(user["is_sa"])
    session["active_mode"] = "user"

    return redirect(url_for("dashboard"))


@app.route("/switch-mode/<mode>")
@login_required
def switch_mode(mode):
    if mode == "admin":
        if not session.get("is_admin"):
            flash("Your account does not have Administrator privileges.", "error")
            return redirect(url_for("dashboard"))
        session["active_mode"] = "admin"
        return redirect(url_for("admin_dashboard"))
    else:
        session["active_mode"] = "user"
        return redirect(url_for("dashboard"))


@app.route("/logout")
def logout():
    session.clear()
    flash("Signed out of your corporate session.", "success")
    return redirect(url_for("home"))


# ---------------- EXECUTIVE HOME DASHBOARD ----------------
@app.route("/dashboard")
@login_required
def dashboard():
    session["active_mode"] = "user"
    today_str = datetime.now().strftime("%Y-%m-%d")
    selected_date = request.args.get("date", today_str)
    period = request.args.get("period", "cumulative").lower()
    if period not in VALID_LOG_PERIODS:
        period = "cumulative"

    selected_project = request.args.get("project", "ALL").strip() or "ALL"
    selected_sa = request.args.get("sa", "ALL").strip() or "ALL"

    user_name = session["full_name"]
    is_admin = bool(session.get("is_admin"))
    is_sa = bool(session.get("is_sa"))

    conn = get_db()
    try:
        sas = conn.execute("SELECT * FROM solution_architects ORDER BY name ASC").fetchall()
        approved_projects = conn.execute("SELECT * FROM projects WHERE status = 'Approved' ORDER BY project_name ASC").fetchall()
        managed_projects = conn.execute(
            "SELECT * FROM projects WHERE project_manager = ? ORDER BY project_name ASC",
            (user_name,)
        ).fetchall()
        all_logs = conn.execute("SELECT * FROM resource_log").fetchall()
        day_logs = conn.execute("SELECT * FROM resource_log WHERE date = ?", (selected_date,)).fetchall()
    finally:
        conn.close()

    valid_sa_names = {sa["name"] for sa in sas}
    if selected_sa != "ALL" and selected_sa not in valid_sa_names:
        selected_sa = "ALL"

    valid_project_names = {p["project_name"] for p in approved_projects}
    if selected_project != "ALL" and selected_project not in valid_project_names:
        selected_project = "ALL"

    visible_day_logs = [
        b for b in day_logs
        if can_view_booking_details(b, user_name, is_admin, is_sa)
        and matches_dashboard_filters(b, selected_project, selected_sa)
    ]
    visible_all_logs = [
        b for b in all_logs
        if can_view_booking_details(b, user_name, is_admin, is_sa)
        and matches_dashboard_filters(b, selected_project, selected_sa)
    ]
    period_visible_logs = filter_logs_by_period(visible_all_logs, selected_date, period)
    _, _, period_label = get_period_window(selected_date, period)

    pm_allocations = sorted(
        [
            b for b in all_logs
            if b["project_manager"] == user_name
            and matches_dashboard_filters(b, selected_project, selected_sa)
        ],
        key=lambda b: (b["date"], time_to_minutes(b["start_time"])),
        reverse=True
    )
    pm_total_minutes = sum(
        max(0, time_to_minutes(b["end_time"]) - time_to_minutes(b["start_time"]))
        for b in pm_allocations
    )
    pm_total_hours = round(pm_total_minutes / 60, 1)

    filtered_sas = [sa for sa in sas if selected_sa == "ALL" or sa["name"] == selected_sa]
    total_sas = len(filtered_sas)
    total_projects = len(managed_projects) if (managed_projects and not is_admin) else len(approved_projects)
    bookings_on_date = len(visible_day_logs)

    total_booked_minutes = sum(
        max(0, time_to_minutes(row["end_time"]) - time_to_minutes(row["start_time"]))
        for row in period_visible_logs
    )
    total_hours_period = round(total_booked_minutes / 60, 1)

    sa_utilization = []
    for sa in filtered_sas:
        mins = 0
        for b in day_logs:
            if b["resource_name"] == sa["name"] and (selected_project == "ALL" or b["project"] == selected_project):
                mins += max(0, time_to_minutes(b["end_time"]) - time_to_minutes(b["start_time"]))
        hours = round(mins / 60, 1)
        pct = min(100, int((mins / 600) * 100))
        sa_utilization.append({
            "name": sa["name"],
            "item": sa["item"],
            "hours": hours,
            "free_hours": round(max(0, 10 - hours), 1),
            "pct": pct
        })

    day_logs_sorted = sorted(visible_day_logs, key=lambda b: time_to_minutes(b["start_time"]))

    return render_template(
        "dashboard.html",
        selected_date=selected_date,
        period=period,
        period_label=period_label,
        selected_project=selected_project,
        selected_sa=selected_sa,
        approved_projects=approved_projects,
        all_sas=sas,
        total_sas=total_sas,
        total_projects=total_projects,
        bookings_on_date=bookings_on_date,
        total_hours_period=total_hours_period,
        sa_utilization=sa_utilization,
        day_logs=day_logs_sorted,
        managed_projects=managed_projects,
        pm_allocations=pm_allocations,
        pm_total_hours=pm_total_hours
    )


# ---------------- TRACKER & ARCHITECT SCHEDULE ROUTES ----------------
@app.route("/tracker", methods=["GET", "POST"])
@login_required
def tracker():
    session["active_mode"] = "user"
    user_name = session["full_name"]
    is_admin = bool(session.get("is_admin"))
    is_sa = bool(session.get("is_sa"))

    conn = get_db()
    try:
        master_sa = conn.execute("SELECT * FROM solution_architects ORDER BY name ASC").fetchall()
        approved_projects = conn.execute("SELECT * FROM projects WHERE status = 'Approved' ORDER BY project_name ASC").fetchall()
        project_managers = get_project_managers(conn)

        today_str = datetime.now().strftime("%Y-%m-%d")
        view_tab = request.args.get("tab", "allocate")
        default_sa = user_name if is_sa else (master_sa[0]["name"] if master_sa else "")
        selected_date = request.args.get("date", today_str)
        selected_sa = request.args.get("sa", default_sa)

        if request.method == "POST":
            date = request.form["date"]
            resource_name = request.form["resource_name"]
            project = request.form["project"]
            start_time = request.form["start_time"]
            end_time = request.form["end_time"]
            remarks = request.form.get("remarks", "").strip()
            requestor = user_name

            sa_row = conn.execute("SELECT item FROM solution_architects WHERE name = ?", (resource_name,)).fetchone()
            proj_row = conn.execute(
                "SELECT project_manager FROM projects WHERE project_name = ? AND status = 'Approved'",
                (project,)
            ).fetchone()

            if not proj_row:
                flash("Error: Selected project is not approved.", "error")
                return redirect(url_for("tracker", date=date, sa=resource_name))

            item = sa_row["item"] if sa_row else ""
            pm = proj_row["project_manager"]

            start_min = time_to_minutes(start_time)
            end_min = time_to_minutes(end_time)

            if end_min <= start_min:
                flash("Error: End Time must be later than Start Time.", "error")
                return redirect(url_for("tracker", date=date, sa=resource_name))

            existing = conn.execute(
                "SELECT * FROM resource_log WHERE date = ? AND resource_name = ?",
                (date, resource_name)
            ).fetchall()

            for row in existing:
                if start_min < time_to_minutes(row["end_time"]) and end_min > time_to_minutes(row["start_time"]):
                    flash(f"Blocked: {resource_name} is already booked ({row['start_time']} - {row['end_time']}) on {date}!", "error")
                    return redirect(url_for("tracker", date=date, sa=resource_name))

            conn.execute("""
                INSERT INTO resource_log (date, resource_name, item, project, project_manager, requestor, start_time, end_time, remarks)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (date, resource_name, item, project, pm, requestor, start_time, end_time, remarks))
            conn.commit()
            flash("Allocation saved successfully!", "success")
            return redirect(url_for("tracker", date=date, sa=resource_name))

        all_slot_bookings = conn.execute(
            "SELECT * FROM resource_log WHERE date = ? AND resource_name = ?",
            (selected_date, selected_sa)
        ).fetchall()

        visible_bookings = [b for b in all_slot_bookings if can_view_booking_details(b, user_name, is_admin, is_sa)]

        my_allocations = []
        if is_sa:
            raw_my = conn.execute(
                "SELECT * FROM resource_log WHERE resource_name = ? ORDER BY date ASC",
                (user_name,)
            ).fetchall()
            my_allocations = sorted(raw_my, key=lambda b: (b["date"], time_to_minutes(b["start_time"])))

        pm_allocations = sorted(
            conn.execute("SELECT * FROM resource_log WHERE project_manager = ?", (user_name,)).fetchall(),
            key=lambda b: (b["date"], time_to_minutes(b["start_time"])),
            reverse=True
        )
    finally:
        conn.close()

    bookings_sorted = sorted(visible_bookings, key=lambda b: time_to_minutes(b["start_time"]))
    all_slot_sorted = sorted(all_slot_bookings, key=lambda b: time_to_minutes(b["start_time"]))

    timeline = []
    for i in range(len(TIME_SLOTS) - 1):
        slot_start = TIME_SLOTS[i]
        slot_end = TIME_SLOTS[i + 1]
        s_min = time_to_minutes(slot_start)
        e_min = time_to_minutes(slot_end)
        booked_label = None
        for b in all_slot_sorted:
            if s_min >= time_to_minutes(b["start_time"]) and e_min <= time_to_minutes(b["end_time"]):
                if can_view_booking_details(b, user_name, is_admin, is_sa):
                    booked_label = f"{b['project']} ({b['requestor']})"
                else:
                    booked_label = "Busy / Unavailable"
                break
        timeline.append({"label": f"{slot_start} - {slot_end}", "booked_by": booked_label})

    return render_template(
        "index.html",
        master_sa=master_sa,
        master_projects=approved_projects,
        project_managers=project_managers,
        time_slots=TIME_SLOTS,
        selected_date=selected_date,
        selected_sa=selected_sa,
        bookings=bookings_sorted,
        timeline=timeline,
        view_tab=view_tab,
        my_allocations=my_allocations,
        pm_allocations=pm_allocations
    )


@app.route("/projects/request", methods=["POST"])
@login_required
def request_project():
    project_name = request.form.get("project_name", "").strip()
    project_manager = request.form.get("project_manager", "").strip()
    requested_by = session["full_name"]

    conn = get_db()
    try:
        status = "Approved" if session.get("is_admin") else "Pending"
        conn.execute(
            "INSERT INTO projects (project_name, project_manager, status, requested_by) VALUES (?, ?, ?, ?)",
            (project_name, project_manager, status, requested_by)
        )
        conn.commit()
        if status == "Pending":
            send_admin_notification(project_name, project_manager, requested_by)
            flash(f"Project '{project_name}' submitted for Admin approval. Admins have been notified.", "success")
        else:
            flash(f"Project '{project_name}' added and approved.", "success")
    except UniqueConstraintError:
        flash(f"Error: Project '{project_name}' already exists or is pending approval.", "error")
    finally:
        conn.close()
    return redirect(url_for("tracker"))


@app.route("/update/<int:booking_id>", methods=["POST"])
@login_required
def update_booking(booking_id):
    conn = get_db()
    try:
        booking = conn.execute("SELECT * FROM resource_log WHERE id = ?", (booking_id,)).fetchone()
        if not booking:
            return redirect(url_for("tracker"))

        if (
            not session.get("is_admin")
            and booking["requestor"] != session.get("full_name")
            and booking["project_manager"] != session.get("full_name")
        ):
            flash("Permission denied: You can only edit allocations for your projects or requests.", "error")
            return redirect(url_for("tracker", date=booking["date"], sa=booking["resource_name"]))

        project = request.form["project"]
        start_time = request.form["start_time"]
        end_time = request.form["end_time"]
        remarks = request.form.get("remarks", "").strip()

        proj_row = conn.execute("SELECT project_manager FROM projects WHERE project_name = ?", (project,)).fetchone()
        pm = proj_row["project_manager"] if proj_row else booking["project_manager"]

        start_min = time_to_minutes(start_time)
        end_min = time_to_minutes(end_time)

        if end_min <= start_min:
            flash("Error: End Time must be later than Start Time.", "error")
            return redirect(url_for("tracker", date=booking["date"], sa=booking["resource_name"]))

        existing = conn.execute(
            "SELECT * FROM resource_log WHERE date = ? AND resource_name = ? AND id != ?",
            (booking["date"], booking["resource_name"], booking_id)
        ).fetchall()

        for row in existing:
            if start_min < time_to_minutes(row["end_time"]) and end_min > time_to_minutes(row["start_time"]):
                flash(f"Update blocked: Overlaps with {row['start_time']} - {row['end_time']}.", "error")
                return redirect(url_for("tracker", date=booking["date"], sa=booking["resource_name"]))

        conn.execute("""
            UPDATE resource_log
            SET project = ?, project_manager = ?, start_time = ?, end_time = ?, remarks = ?
            WHERE id = ?
        """, (project, pm, start_time, end_time, remarks, booking_id))
        conn.commit()
        flash("Allocation updated successfully!", "success")
        return redirect(url_for("tracker", date=booking["date"], sa=booking["resource_name"]))
    finally:
        conn.close()


@app.route("/delete/<int:booking_id>", methods=["POST"])
@login_required
def delete_booking(booking_id):
    conn = get_db()
    try:
        booking = conn.execute("SELECT * FROM resource_log WHERE id = ?", (booking_id,)).fetchone()
        if not booking:
            return redirect(url_for("tracker"))

        if (
            not session.get("is_admin")
            and booking["requestor"] != session.get("full_name")
            and booking["project_manager"] != session.get("full_name")
        ):
            flash("Permission denied: You can only remove allocations for your projects or requests.", "error")
            return redirect(url_for("tracker", date=booking["date"], sa=booking["resource_name"]))

        conn.execute("DELETE FROM resource_log WHERE id = ?", (booking_id,))
        conn.commit()
        flash("Allocation removed.", "success")
        return redirect(url_for("tracker", date=booking["date"], sa=booking["resource_name"]))
    finally:
        conn.close()


@app.route("/export")
@login_required
def export_csv():
    user_name = session["full_name"]
    is_admin = bool(session.get("is_admin"))
    is_sa = bool(session.get("is_sa"))

    conn = get_db()
    try:
        rows = conn.execute("SELECT * FROM resource_log ORDER BY date DESC, start_time ASC").fetchall()
    finally:
        conn.close()

    visible_rows = [r for r in rows if can_view_booking_details(r, user_name, is_admin, is_sa)]

    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(["ID", "Date", "ResourceName", "Item", "Project", "ProjectManager", "Requestor", "StartTime", "EndTime", "Remarks"])
    for r in visible_rows:
        writer.writerow([
            r["id"], r["date"], r["resource_name"], r["item"], r["project"],
            r["project_manager"], r["requestor"], r["start_time"], r["end_time"], r["remarks"]
        ])

    return Response(
        output.getvalue(),
        mimetype="text/csv",
        headers={"Content-Disposition": "attachment;filename=Resource_Allocations.csv"}
    )


# ---------------- ADMIN PORTAL ROUTES ----------------
@app.route("/admin")
@login_required
@admin_required
def admin_dashboard():
    session["active_mode"] = "admin"
    conn = get_db()
    try:
        sas = conn.execute("SELECT * FROM solution_architects ORDER BY name ASC").fetchall()
        pending_projects = conn.execute("SELECT * FROM projects WHERE status = 'Pending' ORDER BY id DESC").fetchall()
        approved_projects = conn.execute("SELECT * FROM projects WHERE status = 'Approved' ORDER BY project_name ASC").fetchall()
        users = conn.execute("SELECT * FROM users ORDER BY is_admin DESC, full_name ASC").fetchall()
        project_managers = get_project_managers(conn)
    finally:
        conn.close()

    return render_template(
        "admin.html",
        sas=sas,
        pending_projects=pending_projects,
        projects=approved_projects,
        users=users,
        project_managers=project_managers,
        standard_titles=STANDARD_JOB_TITLES
    )


@app.route("/admin/project/approve/<int:proj_id>", methods=["POST"])
@login_required
@admin_required
def approve_project(proj_id):
    conn = get_db()
    try:
        conn.execute("UPDATE projects SET status = 'Approved' WHERE id = ?", (proj_id,))
        conn.commit()
    finally:
        conn.close()
    flash("Project approved and is now live for all users.", "success")
    return redirect(url_for("admin_dashboard"))


@app.route("/admin/project/reject/<int:proj_id>", methods=["POST"])
@login_required
@admin_required
def reject_project(proj_id):
    conn = get_db()
    try:
        conn.execute("DELETE FROM projects WHERE id = ?", (proj_id,))
        conn.commit()
    finally:
        conn.close()
    flash("Project request rejected and removed.", "success")
    return redirect(url_for("admin_dashboard"))


@app.route("/admin/sa/update/<int:sa_id>", methods=["POST"])
@login_required
@admin_required
def update_sa(sa_id):
    name = request.form["name"].strip()
    item = request.form["item"].strip()
    conn = get_db()
    try:
        sa = conn.execute("SELECT email FROM solution_architects WHERE id = ?", (sa_id,)).fetchone()
        conn.execute("UPDATE solution_architects SET name = ?, item = ? WHERE id = ?", (name, item, sa_id))
        if sa and sa["email"]:
            conn.execute("UPDATE users SET sa_specialization = ? WHERE email = ?", (item, sa["email"]))
        conn.commit()
    finally:
        conn.close()
    flash("Solution Architect specialization updated.", "success")
    return redirect(url_for("admin_dashboard"))


@app.route("/admin/project/add", methods=["POST"])
@login_required
@admin_required
def add_project():
    project_name = request.form["project_name"].strip()
    project_manager = request.form["project_manager"].strip()
    conn = get_db()
    try:
        conn.execute(
            "INSERT INTO projects (project_name, project_manager, status, requested_by) VALUES (?, ?, 'Approved', ?)",
            (project_name, project_manager, session["full_name"])
        )
        conn.commit()
        flash(f"Project '{project_name}' added.", "success")
    except UniqueConstraintError:
        flash(f"Error: Project '{project_name}' already exists.", "error")
    finally:
        conn.close()
    return redirect(url_for("admin_dashboard"))


@app.route("/admin/project/update/<int:proj_id>", methods=["POST"])
@login_required
@admin_required
def update_project(proj_id):
    project_name = request.form["project_name"].strip()
    project_manager = request.form["project_manager"].strip()
    conn = get_db()
    try:
        conn.execute(
            "UPDATE projects SET project_name = ?, project_manager = ? WHERE id = ?",
            (project_name, project_manager, proj_id)
        )
        conn.commit()
    finally:
        conn.close()
    flash("Project updated.", "success")
    return redirect(url_for("admin_dashboard"))


@app.route("/admin/project/delete/<int:proj_id>", methods=["POST"])
@login_required
@admin_required
def delete_project(proj_id):
    conn = get_db()
    try:
        conn.execute("DELETE FROM projects WHERE id = ?", (proj_id,))
        conn.commit()
    finally:
        conn.close()
    flash("Project removed.", "success")
    return redirect(url_for("admin_dashboard"))


@app.route("/admin/user/add", methods=["POST"])
@login_required
@admin_required
def add_user():
    email = request.form["email"].strip().lower()
    password = request.form["password"].strip()
    full_name = request.form["full_name"].strip()

    title_select = request.form.get("job_title_select", "")
    custom_title = request.form.get("job_title_custom", "").strip()
    job_title = custom_title if title_select == "Other" else title_select

    is_admin = 1 if request.form.get("is_admin") else 0
    is_sa = 1 if request.form.get("is_sa") else 0
    sa_specialization = request.form.get("sa_specialization", "").strip() if is_sa else ""

    conn = get_db()
    try:
        conn.execute(
            "INSERT INTO users (email, password, full_name, job_title, sa_specialization, is_admin, is_sa) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (email, password, full_name, job_title, sa_specialization, is_admin, is_sa)
        )
        sync_sa_record(conn, full_name, email, is_sa, sa_specialization, job_title)
        conn.commit()
        flash(f"Corporate user '{full_name}' ({job_title}) created.", "success")
    except UniqueConstraintError:
        flash(f"Error: Email '{email}' already exists.", "error")
    finally:
        conn.close()
    return redirect(url_for("admin_dashboard"))


@app.route("/admin/user/update/<int:user_id>", methods=["POST"])
@login_required
@admin_required
def update_user(user_id):
    full_name = request.form["full_name"].strip()
    email = request.form["email"].strip().lower()
    password = request.form.get("password", "").strip()

    title_select = request.form.get("job_title_select", "")
    custom_title = request.form.get("job_title_custom", "").strip()
    job_title = custom_title if title_select == "Other" else title_select

    is_admin = 1 if request.form.get("is_admin") else 0
    is_sa = 1 if request.form.get("is_sa") else 0
    sa_specialization = request.form.get("sa_specialization", "").strip() if is_sa else ""

    conn = get_db()
    try:
        if password:
            conn.execute("""
                UPDATE users
                SET full_name = ?, email = ?, password = ?, job_title = ?, sa_specialization = ?, is_admin = ?, is_sa = ?
                WHERE id = ?
            """, (full_name, email, password, job_title, sa_specialization, is_admin, is_sa, user_id))
        else:
            conn.execute("""
                UPDATE users
                SET full_name = ?, email = ?, job_title = ?, sa_specialization = ?, is_admin = ?, is_sa = ?
                WHERE id = ?
            """, (full_name, email, job_title, sa_specialization, is_admin, is_sa, user_id))

        sync_sa_record(conn, full_name, email, is_sa, sa_specialization, job_title)
        conn.commit()
        flash(f"User '{full_name}' updated successfully.", "success")
    except UniqueConstraintError:
        flash(f"Error: Email '{email}' is already used by another user.", "error")
    finally:
        conn.close()
    return redirect(url_for("admin_dashboard"))


@app.route("/admin/user/delete/<int:user_id>", methods=["POST"])
@login_required
@admin_required
def delete_user(user_id):
    if user_id == session.get("user_id"):
        flash("Error: You cannot delete your own currently signed-in account.", "error")
        return redirect(url_for("admin_dashboard"))

    conn = get_db()
    try:
        user = conn.execute("SELECT full_name, email FROM users WHERE id = ?", (user_id,)).fetchone()
        if user:
            conn.execute("DELETE FROM solution_architects WHERE email = ? OR name = ?", (user["email"], user["full_name"]))
            conn.execute("DELETE FROM users WHERE id = ?", (user_id,))
            conn.commit()
            flash(f"User '{user['full_name']}' removed.", "success")
    finally:
        conn.close()
    return redirect(url_for("admin_dashboard"))


init_db()

if __name__ == "__main__":
    app.run(debug=True)