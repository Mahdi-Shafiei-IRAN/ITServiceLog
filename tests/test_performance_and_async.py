import threading
import time
from datetime import date, timedelta

from PySide6.QtCore import QEventLoop, QTimer, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QHeaderView, QLineEdit, QWidget
from sqlalchemy import event

from database.connection import engine
from database.models import (
    DEPT_IT,
    ServiceRecord,
    ServiceRecordTask,
    SiteDailyActivity,
    SiteNetworkStat,
    Task,
)
from ui import admin_reports_page, dashboard_page, site_reports_page, updater
from ui.admin_reports_page import AdminReportsPage
from ui.async_worker import AsyncTaskRunner, FunctionWorker, wait_for_active_workers
from ui.daily_entry_page import DailyEntryPage
from ui.main_window import MainWindow
from ui.site_reports_page import SiteReportsPage
from ui.site_row_edit_dialog import SiteRowEditDialog
from ui.widgets import bind_debounced_search


def _wait_until(predicate, timeout_ms=4000):
    deadline = time.perf_counter() + (timeout_ms / 1000.0)
    loop = QEventLoop()
    while not predicate():
        if time.perf_counter() >= deadline:
            raise TimeoutError("Timed out waiting for async condition")
        QTimer.singleShot(15, loop.quit)
        loop.exec()


def test_debounced_search_batches_typing_but_settext_is_immediate(qapp):
    edit = QLineEdit()
    calls = []
    bind_debounced_search(edit, lambda: calls.append(edit.text()), delay_ms=60)

    # تایپ چند کاراکتر پشت‌سرهم فقط یک بار فیلتر را صدا بزند
    QTest.keyClicks(edit, "net")
    assert calls == []
    _wait_until(lambda: len(calls) == 1)
    assert calls == ["net"]

    # setText برنامه‌نویسی بلافاصله اعمال شود
    edit.setText("سرور")
    assert calls == ["net", "سرور"]


def test_async_task_runner_runs_off_ui_thread_and_drops_stale_results(qapp):
    host = QWidget()
    runner = AsyncTaskRunner(host)
    main_tid = threading.get_ident()
    seen_tids = []
    callback_tids = []
    results = []

    gate = threading.Event()

    def slow_old():
        seen_tids.append(threading.get_ident())
        gate.wait(1.0)
        return "stale"

    def fast_new():
        seen_tids.append(threading.get_ident())
        return "fresh"

    def _record(val):
        callback_tids.append(threading.get_ident())
        results.append(val)

    runner.run(slow_old, _record, busy_cursor=False)
    runner.run(fast_new, _record, busy_cursor=False)
    _wait_until(lambda: results == ["fresh"])
    gate.set()
    wait_for_active_workers()
    # فرصت کوتاه برای پردازش سیگنالِ احتمالیِ ترد قدیمی
    loop = QEventLoop()
    QTimer.singleShot(40, loop.quit)
    loop.exec()

    assert results == ["fresh"]
    assert all(tid != main_tid for tid in seen_tids)
    # حیاتی: کال‌بک‌های آپدیت UI باید ۱۰۰٪ روی ترد اصلی رابط کاربری اجرا شوند
    assert callback_tids == [main_tid]


def test_visible_site_reports_reload_is_fast_and_preserves_header_modes(qapp, db, admin, dialogs):
    for i in range(400):
        db.add(SiteDailyActivity(
            technician_id=admin.id,
            technician_name_snapshot=admin.full_name,
            report_date=date.today() - timedelta(days=i % 90),
            platform="اینستاگرام",
            activity_type="تولید محتوا",
            description="شرح فعالیت روزانه واحد سایت برای بررسی سرعت جدول " * 2,
            status="انجام شد",
            note="توضیح تست",
        ))
        if i < 150:
            db.add(SiteNetworkStat(
                technician_id=admin.id,
                technician_name_snapshot=admin.full_name,
                report_date=date.today() - timedelta(days=i % 90),
                platform="اینستاگرام",
                followers=1000 + i,
                impressions=5000 + i,
                engagement=300,
                posts=2,
                stories=4,
                growth="+2%",
                page_status="فعال",
                note="پایش",
            ))
    db.commit()

    page = SiteReportsPage(db, technician=None, admin=True)
    page.resize(1280, 800)
    page.show()
    qapp.processEvents()

    t0 = time.perf_counter()
    page.load_data()
    qapp.processEvents()
    elapsed = time.perf_counter() - t0
    page.close()

    assert page.tbl_daily.rowCount() == 400
    assert page.tbl_net.rowCount() == 150
    # قبلاً برای ۴۰۰ ردیف بالای ۲ دقیقه طول می‌کشید؛ اکنون باید زیر ۱.۵ ثانیه باشد
    assert elapsed < 1.5
    hdr = page.tbl_daily.horizontalHeader()
    assert hdr.sectionResizeMode(0) == QHeaderView.ResizeToContents
    assert hdr.sectionResizeMode(page.tbl_daily.columnCount() - 1) == QHeaderView.Stretch
    assert not db.in_transaction()


def test_admin_reports_eager_loading_eliminates_n_plus_1_queries(qapp, db, admin, dialogs):
    root_task = Task(title="سخت‌افزار", department=DEPT_IT, is_active=True)
    db.add(root_task)
    db.flush()
    sub_task = Task(title="تعمیر پرینتر", parent_task_id=root_task.id, department=DEPT_IT, is_active=True)
    db.add(sub_task)
    db.flush()

    for i in range(60):
        rec = ServiceRecord(
            technician_id=admin.id,
            technician_name_snapshot=admin.full_name,
            department=DEPT_IT,
            report_date=date.today() - timedelta(days=i),
        )
        db.add(rec)
        db.flush()
        db.add(ServiceRecordTask(service_record_id=rec.id, task_id=sub_task.id, quantity=2))
    db.commit()

    page = AdminReportsPage(db)
    queries = []

    def _before_cursor_execute(conn, cursor, statement, parameters, context, executemany):
        if statement.lstrip().upper().startswith("SELECT"):
            queries.append(statement)

    event.listen(engine, "before_cursor_execute", _before_cursor_execute)
    try:
        page.load_data()
    finally:
        event.remove(engine, "before_cursor_execute", _before_cursor_execute)

    assert page.table.rowCount() == 60
    # با eager loading کل بارگذاری (کارشناسان + برگه‌ها + خطوط خدمت) باید حداکثر ۴ کوئری باشد نه ۶۰+ کوئری
    assert len(queries) <= 4
    assert not db.in_transaction()


def test_network_mode_async_load_and_detached_edit_delete(qapp, db, admin, dialogs, monkeypatch):
    monkeypatch.setattr(site_reports_page, "is_network_session", lambda _db: True)
    monkeypatch.setattr(admin_reports_page, "is_network_session", lambda _db: True)
    monkeypatch.setattr(dashboard_page, "is_network_session", lambda _db: True)

    row = SiteDailyActivity(
        technician_id=admin.id,
        technician_name_snapshot=admin.full_name,
        report_date=date.today(),
        platform="سایت",
        activity_type="بروزرسانی سایت",
        description="بارگذاری غیرهمزمان",
        status="انجام شد",
    )
    db.add(row)
    db.commit()

    page = SiteReportsPage(db, technician=None, admin=True, defer_initial_load=True)
    page.load_data()
    _wait_until(lambda: page.tbl_daily.rowCount() == 1)

    # ویرایش رکوردِ detached برگشتی از ترد پس‌زمینه باید بدون خطا ذخیره شود
    loaded_row = page.daily_shown[0]
    dlg = SiteRowEditDialog(db, loaded_row, site_reports_page.DAILY_COLUMNS, parent=page)
    dlg._widgets["description"].setText("ویرایش‌شده در حالت ترد")
    dlg._save()

    db.expire_all()
    refreshed = db.get(SiteDailyActivity, row.id)
    assert refreshed.description == "ویرایش‌شده در حالت ترد"

    # حذف گروهی رکوردهای انتخاب‌شده
    page.tbl_daily.item(0, 0).setCheckState(Qt.Checked)
    page.delete_checked()
    _wait_until(lambda: page.tbl_daily.rowCount() == 0)
    assert db.query(SiteDailyActivity).count() == 0


def test_dashboard_tab_loads_once_and_does_not_reload_neighbor(qapp, db, admin, dialogs, monkeypatch):
    win = MainWindow(admin)
    neighbor_loads = []
    monkeypatch.setattr(win.tab_admin_key, "load_data", lambda *a, **k: neighbor_loads.append(1))

    dash_refreshes = []
    orig_refresh = dashboard_page.DashboardPage.refresh_dashboard

    def _counted_refresh(self, *a, **k):
        dash_refreshes.append(1)
        return orig_refresh(self, *a, **k)

    monkeypatch.setattr(dashboard_page.DashboardPage, "refresh_dashboard", _counted_refresh)

    win.tabs.setCurrentIndex(win._dash_index)
    assert win.tab_dashboard is not None
    assert len(dash_refreshes) == 1
    assert neighbor_loads == []
    win.close()


def test_daily_entry_unsaved_counts_reset_on_tab_return(qapp, db, admin, dialogs):
    task = Task(title="نصب آنتی‌ویروس", department=DEPT_IT, is_active=True)
    db.add(task)
    db.commit()

    page = DailyEntryPage(db, admin, DEPT_IT)
    page.count_widgets[task.id].setValue(5)
    assert page.count_widgets[task.id].value() == 5

    # بدون زدن ذخیره، بارگذاری مجدد تب مقدار ذخیره‌نشده را به وضعیت دیتابیس برمی‌گرداند
    page.load_data()
    assert page.count_widgets[task.id].value() == 0


def test_updater_check_async_handles_release_in_background(qapp, monkeypatch):
    rel = {"version": "9.9.9", "notes": "fast", "file_name": "u.exe", "size": 1, "sha256": "", "id": 1}
    monkeypatch.setattr(updater.update_service, "newer_release", lambda _eng: rel)
    asked = []
    monkeypatch.setattr(updater.UpdateChecker, "_ask", lambda self, r: asked.append(r) or False)

    checker = updater.UpdateChecker(QWidget())
    checker.check_async()
    _wait_until(lambda: len(asked) == 1 and not checker._checking)
    wait_for_active_workers()
