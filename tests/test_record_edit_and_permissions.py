from datetime import date, timedelta

from PySide6.QtCore import QDate, Qt
from PySide6.QtWidgets import QDialog, QMessageBox

from database.models import (
    DEPT_IT,
    KeyActivity,
    ServiceRecord,
    ServiceRecordTask,
    SiteDailyActivity,
    Task,
)
from ui.admin_reports_page import AdminReportsPage
from ui.key_activity_dialog import KeyActivityDialog
from ui.my_reports_page import MyReportsPage
from ui.named_services_page import NamedServicesPage
from ui.record_edit_dialog import EditServiceRecordDialog, delete_service_record
from ui.site_page import DAILY_COLUMNS
from ui.site_reports_page import SiteReportsPage
from ui.site_row_edit_dialog import SiteRowEditDialog


def _qdate(d: date) -> QDate:
    return QDate(d.year, d.month, d.day)


def _create_it_setup(db):
    counted_task = Task(title="رفع مشکل شبکه", department=DEPT_IT, requires_name=False, is_active=True)
    named_task = Task(title="نصب ویندوز", department=DEPT_IT, requires_name=True, is_active=True)
    db.add_all([counted_task, named_task])
    db.commit()
    return counted_task, named_task


def _create_record(db, tech, day: date, counted_task, named_task, qty=3, person="علی محمدی", note="یادداشت روز"):
    rec = ServiceRecord(
        technician_id=tech.id,
        technician_name_snapshot=tech.full_name,
        department=DEPT_IT,
        report_date=day,
        short_description=note,
    )
    db.add(rec)
    db.flush()
    if counted_task and qty:
        db.add(ServiceRecordTask(service_record_id=rec.id, task_id=counted_task.id, quantity=qty))
    if named_task and person:
        db.add(ServiceRecordTask(
            service_record_id=rec.id,
            task_id=named_task.id,
            quantity=1,
            person_name=person,
            person_extension="205",
        ))
    db.commit()
    return rec


def test_edit_dialog_date_is_enabled_and_changing_date_keeps_form_and_moves_record(
    qapp, db, owner, dialogs
):
    counted_task, named_task = _create_it_setup(db)
    wrong_day = date.today() - timedelta(days=3)
    correct_day = date.today() - timedelta(days=1)
    rec = _create_record(db, owner, wrong_day, counted_task, named_task, qty=4, person="سارا احمدی")

    dlg = EditServiceRecordDialog(db, rec, actor=owner)
    assert dlg.page.date_edit.isEnabled()
    assert dlg.page.selected_date() == wrong_day
    assert dlg.page.count_widgets[counted_task.id].value() == 4
    assert dlg.page.named_table.rowCount() == 1

    # تغییر تاریخ نباید مقادیر فرم را صفر/پاک کند
    dlg.page.date_edit.setDate(_qdate(correct_day))
    assert dlg.page.count_widgets[counted_task.id].value() == 4
    assert dlg.page.named_table.rowCount() == 1
    assert dlg.page.txt_notes.toPlainText() == "یادداشت روز"

    dlg.page.save_record()

    all_recs = db.query(ServiceRecord).filter_by(technician_id=owner.id).all()
    assert len(all_recs) == 1
    assert all_recs[0].id == rec.id
    assert all_recs[0].report_date == correct_day
    assert sum(t.quantity for t in all_recs[0].tasks) == 5


def test_edit_dialog_date_conflict_warns_and_replaces_only_on_confirm(
    qapp, db, owner, dialogs
):
    calls, answers = dialogs
    counted_task, named_task = _create_it_setup(db)
    day_a = date.today() - timedelta(days=2)
    day_b = date.today() - timedelta(days=1)

    rec_a = _create_record(db, owner, day_a, counted_task, named_task, qty=2, person="نفر اول")
    rec_b = _create_record(db, owner, day_b, counted_task, None, qty=7, person=None)

    # ابتدا کاربر جایگزینی را رد می‌کند (No) -> هیچ‌کدام نباید حذف یا بازنویسی شوند
    answers["question"] = QMessageBox.No
    dlg = EditServiceRecordDialog(db, rec_a, actor=owner)
    dlg.page.date_edit.setDate(_qdate(day_b))
    dlg.page.save_record()

    assert db.query(ServiceRecord).count() == 2
    assert db.get(ServiceRecord, rec_a.id).report_date == day_a
    assert db.get(ServiceRecord, rec_b.id).report_date == day_b

    # حالا کاربر جایگزینی را تأیید می‌کند (Yes) -> رکورد قبلیِ آن تاریخ حذف و این رکورد منتقل می‌شود
    answers["question"] = QMessageBox.Yes
    dlg.page.save_record()

    remaining = db.query(ServiceRecord).all()
    assert len(remaining) == 1
    assert remaining[0].id == rec_a.id
    assert remaining[0].report_date == day_b
    assert any(kind == "question" for kind, _ in calls)


def test_non_admin_cannot_edit_or_delete_another_users_it_report(
    qapp, db, owner, other, dialogs
):
    calls, _ = dialogs
    counted_task, named_task = _create_it_setup(db)
    day = date.today() - timedelta(days=2)
    rec = _create_record(db, owner, day, counted_task, named_task, qty=3)

    # ۱) تلاش برای باز کردن دیالوگ ویرایش گزارشِ دیگری توسط کارشناس غیرمدیر
    dlg = EditServiceRecordDialog(db, rec, actor=other)
    assert dlg.exec() == QDialog.Rejected
    assert calls[-1][0] == "warning"

    # ۲) تلاش برای حذف مستقیم گزارشِ دیگری
    assert delete_service_record(db, rec, actor=other) is False
    assert db.get(ServiceRecord, rec.id) is not None

    # ۳) حتی اگر رکورد دیگری در لیست صفحه‌ی شخصی یا مدیریتی قرار گیرد، کارشناس غیرمدیر مسدود می‌شود
    my_page = MyReportsPage(db, other)
    my_page.displayed = [rec]
    my_page.table.setRowCount(1)
    from PySide6.QtWidgets import QTableWidgetItem
    chk = QTableWidgetItem()
    chk.setCheckState(Qt.Checked)
    my_page.table.setItem(0, 0, chk)
    my_page.delete_checked()
    assert db.get(ServiceRecord, rec.id) is not None

    admin_page = AdminReportsPage(db, current_technician=other)
    admin_page.load_data()
    admin_page.table.setCurrentCell(0, 1)
    admin_page.edit_selected()
    assert calls[-1][0] == "warning"


def test_admin_can_edit_date_and_delete_other_users_reports_preserving_owner(
    qapp, db, owner, admin, dialogs
):
    counted_task, named_task = _create_it_setup(db)
    wrong_day = date.today() - timedelta(days=5)
    fixed_day = date.today() - timedelta(days=4)
    rec = _create_record(db, owner, wrong_day, counted_task, named_task, qty=6)

    dlg = EditServiceRecordDialog(db, rec, actor=admin)
    assert dlg._authorized is True
    dlg.page.date_edit.setDate(_qdate(fixed_day))
    dlg.page.count_widgets[counted_task.id].setValue(8)
    dlg.page.save_record()

    db.expire_all()
    updated = db.get(ServiceRecord, rec.id)
    assert updated.report_date == fixed_day
    # صاحب گزارش همچنان باید کارشناس اصلی بماند نه ادمین ویرایش‌کننده
    assert updated.technician_id == owner.id
    assert updated.technician_name_snapshot == owner.full_name

    # ادمین مجاز به حذف گزارش سایر کاربران نیز هست
    admin_page = AdminReportsPage(db, current_technician=admin)
    admin_page.load_data()
    admin_page.table.item(0, 0).setCheckState(Qt.Checked)
    admin_page.delete_checked()
    assert db.query(ServiceRecord).count() == 0


def test_site_and_named_and_key_activity_permissions(qapp, db, owner, other, admin, dialogs):
    calls, _ = dialogs
    counted_task, named_task = _create_it_setup(db)
    rec = _create_record(db, owner, date.today(), counted_task, named_task, qty=1, person="کاربر تست")
    site_row = SiteDailyActivity(
        technician_id=owner.id,
        technician_name_snapshot=owner.full_name,
        report_date=date.today() - timedelta(days=2),
        platform="سایت",
        activity_type="بروزرسانی سایت",
        description="تست دسترسی واحد سایت",
        status="انجام شد",
    )
    key_act = KeyActivity(
        technician_id=owner.id,
        technician_name_snapshot=owner.full_name,
        title="پروژه اصلی",
        start_date=date.today(),
    )
    db.add_all([site_row, key_act])
    db.commit()

    # الف) واحد سایت: کارشناس دیگر نمی‌تواند ردیفِ owner را ویرایش کند، اما خودش و ادمین می‌توانند (شامل تاریخ)
    bad_site_dlg = SiteRowEditDialog(db, site_row, DAILY_COLUMNS, actor=other, admin_context=False)
    bad_site_dlg.date_edit.setDate(_qdate(date.today()))
    bad_site_dlg._save()
    db.refresh(site_row)
    assert site_row.report_date == date.today() - timedelta(days=2)
    assert calls[-1][0] == "warning"

    admin_site_dlg = SiteRowEditDialog(db, site_row, DAILY_COLUMNS, actor=admin, admin_context=True)
    admin_site_dlg.date_edit.setDate(_qdate(date.today()))
    admin_site_dlg._save()
    db.refresh(site_row)
    assert site_row.report_date == date.today()
    assert site_row.technician_id == owner.id

    # کارشناس غیرمدیر در SiteReportsPage فقط گزارش‌های خودش را می‌بیند
    other_site_page = SiteReportsPage(db, technician=other, admin=False)
    assert other_site_page.tbl_daily.rowCount() == 0

    # ب) خدمات نام‌دار: کارشناس غیرمدیر فقط رکوردهای خودش را می‌بیند و اجازه‌ی حذف رکورد دیگری را ندارد
    other_named_page = NamedServicesPage(db, technician=other, admin=False)
    assert other_named_page.table.rowCount() == 0
    other_named_page.shown = list(rec.tasks)
    other_named_page.table.setRowCount(len(other_named_page.shown))
    from PySide6.QtWidgets import QTableWidgetItem
    for idx in range(len(other_named_page.shown)):
        it = QTableWidgetItem()
        it.setCheckState(Qt.Checked)
        other_named_page.table.setItem(idx, 0, it)
    other_named_page.delete_checked()
    assert db.query(ServiceRecordTask).filter_by(service_record_id=rec.id).count() == 2

    # ج) کارهای شاخص: کارشناس دیگر نمی‌تواند کار شاخص owner را ذخیره کند
    bad_key_dlg = KeyActivityDialog(db, other, activity=key_act)
    bad_key_dlg.txt_title.setText("تغییر غیرمجاز")
    assert bad_key_dlg.save() is False
    db.refresh(key_act)
    assert key_act.title == "پروژه اصلی"
