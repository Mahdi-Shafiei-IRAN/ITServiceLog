"""دیالوگ ویرایش یک برگه‌ی گزارش روزانه (استفاده مشترک مدیر و کارشناس)."""
from types import SimpleNamespace

from PySide6.QtWidgets import QDialog, QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QMessageBox
from PySide6.QtCore import Qt
from sqlalchemy import inspect as sa_inspect
from sqlalchemy.orm import Session

from database.models import ServiceRecord, Technician, DEPT_LABELS
from ui.daily_entry_page import DailyEntryPage
from utils.security import can_modify, PERM_DENIED_MSG


class EditServiceRecordDialog(QDialog):
    """همان صفحه‌ی ثبت روزانه را در حالت ویرایش یک گزارش مشخص باز می‌کند (با امکان اصلاح تاریخ)."""

    def __init__(self, db: Session, record: ServiceRecord, parent=None, actor=None):
        super().__init__(parent)
        self.db = db
        self.actor = actor
        self._authorized = True

        if record is not None and sa_inspect(record).detached and record.id is not None:
            record = db.get(ServiceRecord, record.id, populate_existing=True) or db.merge(record)
        self.record = record

        if actor is not None and not can_modify(actor, record):
            self._authorized = False
            return

        technician = record.technician or db.get(Technician, record.technician_id)
        if technician is None:
            technician = SimpleNamespace(
                id=record.technician_id,
                full_name=record.technician_name_snapshot or "-",
            )

        dept_label = DEPT_LABELS.get(record.department, record.department or "")
        self.setWindowTitle(f"ویرایش گزارش روزانه #{record.id} — {dept_label}")
        self.setLayoutDirection(Qt.RightToLeft)
        self.setMinimumSize(1000, 680)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)

        header = QLabel(
            f"کارشناس: {record.technician_name_snapshot or '-'} | "
            f"بخش: {dept_label} | کد گزارش: #{record.id}")
        header.setObjectName("Muted")
        header.setContentsMargins(20, 12, 20, 0)
        layout.addWidget(header)

        self.page = DailyEntryPage(
            db, technician, record.department, self,
            editing_record=record, actor=actor,
        )
        self.page.edit_finished.connect(self.accept)
        layout.addWidget(self.page, 1)

        btns = QHBoxLayout()
        btns.setContentsMargins(20, 0, 20, 16)
        btn_close = QPushButton("بستن و بازگشت")
        btn_close.setProperty("variant", "ghost")
        btn_close.setCursor(Qt.PointingHandCursor)
        btn_close.clicked.connect(self.accept)
        btns.addStretch()
        btns.addWidget(btn_close)
        layout.addLayout(btns)

    def exec(self):
        if not self._authorized:
            QMessageBox.warning(self.parentWidget(), "عدم دسترسی", PERM_DENIED_MSG)
            return QDialog.Rejected
        return super().exec()


def delete_service_record(db: Session, record: ServiceRecord, parent=None, actor=None) -> bool:
    """حذف یک برگه‌ی گزارش پس از بررسی دسترسی و تأیید کاربر. در صورت حذف True برمی‌گرداند."""
    if actor is not None and not can_modify(actor, record):
        QMessageBox.warning(parent, "عدم دسترسی", PERM_DENIED_MSG)
        return False
    confirm = QMessageBox.question(
        parent, "تأیید حذف",
        f"آیا از حذف گزارش #{record.id} مطمئن هستید؟ این عملیات قابل بازگشت نیست.",
        QMessageBox.Yes | QMessageBox.No, QMessageBox.No
    )
    if confirm != QMessageBox.Yes:
        return False
    for line in list(record.tasks):
        db.delete(line)
    db.delete(record)
    db.commit()
    return True
