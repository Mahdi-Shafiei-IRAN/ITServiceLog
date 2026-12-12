import os
import shutil
import sys
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import sessionmaker
from database import config
from database.models import Base, Technician, Task, DEPT_IT

DB_URL = config.database_url()
db_path = config.local_sqlite_path() if DB_URL.startswith("sqlite") else None

# برای SQL Server / PostgreSQL روی سرور، pool_pre_ping اتصال‌های قطع‌شده را ترمیم می‌کند
_engine_kwargs = {"echo": False, "future": True}
if not DB_URL.startswith("sqlite"):
    _engine_kwargs.update(pool_pre_ping=True, pool_recycle=900, pool_size=5, max_overflow=10)
    if DB_URL.startswith("postgresql"):
        _engine_kwargs["connect_args"] = {
            "connect_timeout": 5,
            "keepalives": 1,
            "keepalives_idle": 30,
            "keepalives_interval": 10,
            "keepalives_count": 3,
            "options": "-c statement_timeout=30000",
        }

engine = create_engine(DB_URL, **_engine_kwargs)
SessionLocal = sessionmaker(
    autocommit=False,
    autoflush=False,
    expire_on_commit=False,
    bind=engine,
)


def end_read_transaction(db):
    """تراکنشِ فقط‌خواندنی را می‌بندد تا اتصال در حالت idle in transaction نماند و به pool برگردد."""
    if db is None:
        return
    if not db.new and not db.dirty and not db.deleted and db.in_transaction():
        try:
            db.commit()
        except Exception:
            db.rollback()


def _seed_path():
    """مسیر فایل seed همراه برنامه (کاربران + عملیات پیش‌فرض)."""
    base = getattr(sys, "_MEIPASS", None)
    if base is None:
        base = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, "assets", "seed.sqlite")


def _install_seed_if_fresh():
    """روی نصب تازه‌ی تک‌کاربره (SQLite بدون دیتابیس)، seed همراه بسته را کپی می‌کند.

    دیتابیس موجود هرگز بازنویسی نمی‌شود؛ پس داده‌ی کاربر از بین نمی‌رود.
    در حالت سرور (SQL Server) اصلاً اجرا نمی‌شود.
    """
    if not db_path or os.path.exists(db_path):
        return
    seed = _seed_path()
    if os.path.exists(seed):
        try:
            shutil.copyfile(seed, db_path)
        except Exception:
            # اگر کپی seed شکست خورد، برنامه با دیتابیس خالی ادامه می‌دهد
            pass


# ستون‌هایی که در نسخه‌های جدید اضافه شده‌اند: (جدول, ستون, تعریف SQL)
_NEW_COLUMNS = [
    ("technicians", "department", "VARCHAR(10)"),
    ("tasks", "department", "VARCHAR(10)"),
    ("tasks", "requires_name", "BOOLEAN"),
    ("tasks", "position", "INTEGER"),
    ("service_records", "department", "VARCHAR(10)"),
    ("service_records", "report_date", "DATE"),
    ("service_record_tasks", "quantity", "INTEGER"),
    ("service_record_tasks", "person_name", "VARCHAR(100)"),
    ("service_record_tasks", "person_extension", "VARCHAR(20)"),
    ("service_record_tasks", "system_name", "VARCHAR(100)"),
    ("service_record_tasks", "note", "VARCHAR(300)"),
    ("technicians", "can_log_key_activities", "BOOLEAN"),
]


def _migrate():
    """ستون‌های جدید را به دیتابیس‌های قدیمی اضافه می‌کند (بدون از دست رفتن داده).

    مقداردهی پیش‌فرض فقط برای ستون‌هایی اجرا می‌شود که همین حالا اضافه شده‌اند؛
    بنابراین روی دیتابیسِ به‌روز هیچ نوشتنی انجام نمی‌شود و استارتاپ سریع می‌ماند
    (به‌ویژه روی PostgreSQL شبکه‌ای).

    روی PostgreSQL، ALTER TABLE یک قفل ACCESS EXCLUSIVE می‌گیرد؛ اگر نسخه‌های
    دیگرِ برنامه تراکنشِ نیمه‌باز روی همان جدول داشته باشند (idle in transaction)،
    این قفل صف می‌کشد و کل شرکت پشت آن می‌ماند. برای همین یک lock_timeout کوتاه
    می‌گذاریم تا به‌جای فریز کردن همه، فقط همین ALTER با خطای روشن شکست بخورد.
    """
    inspector = inspect(engine)
    existing_tables = set(inspector.get_table_names())
    # ستون‌های موجود هر جدول را یک‌بار می‌خوانیم (به‌جای هر ستون یک‌بار)
    table_cols = {t: {c["name"] for c in inspector.get_columns(t)} for t in existing_tables}

    # از قبل مشخص می‌کنیم چه ستون‌هایی اضافه خواهند شد تا بدانیم قفلِ lock_timeout لازم است یا نه
    to_add = [(table, column, ddl) for table, column, ddl in _NEW_COLUMNS
             if table in existing_tables and column not in table_cols.get(table, ())]
    if not to_add:
        return  # اسکیمای دیتابیس به‌روز است؛ نیازی به backfill نیست

    is_postgres = engine.dialect.name == "postgresql"
    added = set()  # (table, column) هایی که تازه اضافه شدند
    try:
        with engine.begin() as conn:
            if is_postgres:
                conn.execute(text("SET LOCAL lock_timeout = '5s'"))
            for table, column, ddl in to_add:
                conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {column} {ddl}"))
                added.add((table, column))
    except Exception as exc:
        # فقط قفلِ lock_timeout (SQLSTATE 55P03) پیام روشن می‌گیرد؛ بقیه‌ی خطاهای
        # PostgreSQL (یا هر خطای دیگر) دست‌نخورده propagate می‌شوند.
        pgcode = getattr(getattr(exc, "orig", None), "pgcode", None)
        if is_postgres and pgcode == "55P03":
            raise RuntimeError(
                "به‌روزرسانی ساختار دیتابیس انجام نشد چون برنامه روی سیستم‌های دیگر باز است. "
                "همه‌ی نسخه‌های باز برنامه را ببندید و دوباره اجرا کنید.") from exc
        raise

    with engine.begin() as conn:
        if ("tasks", "department") in added:
            conn.execute(text(
                "UPDATE tasks SET department = :d WHERE department IS NULL"), {"d": DEPT_IT})
        if ("tasks", "requires_name") in added:
            conn.execute(text(
                "UPDATE tasks SET requires_name = 0 WHERE requires_name IS NULL"))
        if ("tasks", "position") in added:
            conn.execute(text(
                "UPDATE tasks SET position = id WHERE position IS NULL OR position = 0"))
        if ("technicians", "department") in added:
            conn.execute(text(
                "UPDATE technicians SET department = :d WHERE department IS NULL"), {"d": DEPT_IT})
        if ("technicians", "can_log_key_activities") in added:
            # پارامتر بولی (نه عدد ۰) تا روی PostgreSQL هم درست کار کند
            conn.execute(text(
                "UPDATE technicians SET can_log_key_activities = :f "
                "WHERE can_log_key_activities IS NULL"), {"f": False})
        if ("service_records", "department") in added:
            conn.execute(text(
                "UPDATE service_records SET department = :d WHERE department IS NULL"), {"d": DEPT_IT})
        if ("service_records", "report_date") in added:
            conn.execute(text(
                "UPDATE service_records SET report_date = DATE(created_at) "
                "WHERE report_date IS NULL" if DB_URL.startswith("sqlite") else
                "UPDATE service_records SET report_date = CAST(created_at AS DATE) "
                "WHERE report_date IS NULL"))
        if ("service_record_tasks", "quantity") in added:
            conn.execute(text(
                "UPDATE service_record_tasks SET quantity = 1 WHERE quantity IS NULL"))


def _ensure_indexes():
    """ایندکس‌های کمکی روی ستون‌های پرکاربرد فیلتر و join برای سرعت بالا روی سرور."""
    statements = [
        "CREATE INDEX IF NOT EXISTS ix_service_records_report_date ON service_records (report_date)",
        "CREATE INDEX IF NOT EXISTS ix_service_records_tech_dept_date ON service_records (technician_id, department, report_date)",
        "CREATE INDEX IF NOT EXISTS ix_service_record_tasks_record_id ON service_record_tasks (service_record_id)",
        "CREATE INDEX IF NOT EXISTS ix_service_record_tasks_task_id ON service_record_tasks (task_id)",
    ]
    if engine.dialect.name not in ("sqlite", "postgresql"):
        return
    try:
        with engine.begin() as conn:
            if engine.dialect.name == "postgresql":
                conn.execute(text("SET LOCAL lock_timeout = '3s'"))
            for sql in statements:
                conn.execute(text(sql))
    except Exception:
        # اگر جدول قفل بود، ایندکس‌گذاری جلوی بالا آمدن برنامه را نگیرد
        pass


def _propagate_department(db):
    """بخشِ دسته‌های اصلی را روی همه‌ی زیرمجموعه‌هایشان اعمال می‌کند (با یک کوئری واحد)."""
    changed = False
    all_tasks = db.query(Task).all()
    children_map = {}
    roots = []
    for t in all_tasks:
        if t.parent_task_id is None:
            roots.append(t)
        else:
            children_map.setdefault(t.parent_task_id, []).append(t)

    def walk(task, dept):
        nonlocal changed
        for sub in children_map.get(task.id, ()):
            if sub.department != dept:
                sub.department = dept
                changed = True
            walk(sub, dept)

    for root in roots:
        walk(root, root.department or DEPT_IT)
    if changed:
        db.commit()


def init_db():
    _install_seed_if_fresh()
    Base.metadata.create_all(bind=engine)
    _migrate()
    _ensure_indexes()

    with SessionLocal() as db:
        # ساخت کاربر ادمین پیش‌فرض اگر وجود نداشت
        if not db.query(Technician).first():
            admin = Technician(
                full_name="مدیر سیستم",
                internal_extension="100",
                username="admin",
                password_hash="admin",  # رمز عبور: admin
                role="Administrator",
                department="BOTH",
                is_active=True,
            )
            db.add(admin)
            db.commit()
        _propagate_department(db)
        end_read_transaction(db)
