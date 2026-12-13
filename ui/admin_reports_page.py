from datetime import datetime, timedelta, date

from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QLabel,
                               QLineEdit, QPushButton, QTableWidget, QTableWidgetItem,
                               QHeaderView, QComboBox, QFileDialog, QMessageBox,
                               QAbstractItemView, QCheckBox)
from PySide6.QtCore import Qt, QDate
from ui.date_edit import JalaliDateEdit
from utils import jalali
from utils.security import can_modify, PERM_DENIED_MSG
from sqlalchemy.orm import Session, selectinload, joinedload
from database.connection import SessionLocal, end_read_transaction
from database.models import ServiceRecord, ServiceRecordTask, Technician, DEPARTMENTS
# export_records_to_excel به‌صورت تنبل داخل متد خروجی import می‌شود (سرعت استارتاپ)
from reports import summary
from ui.async_worker import AsyncTaskRunner, is_network_session, run_excel_export
from ui.record_edit_dialog import EditServiceRecordDialog
from ui.my_reports_page import RecordDetailDialog
from ui.widgets import fast_populate_table, bind_debounced_search


def week_start(d):
    """شروع هفته (شنبه) برای یک تاریخ."""
    # weekday(): دوشنبه=0 ... یکشنبه=6 ؛ شنبه=5
    return d - timedelta(days=(d.weekday() - 5) % 7)


class AdminReportsPage(QWidget):
    def __init__(self, db_session: Session, current_technician=None):
        super().__init__()
        self.db = db_session
        self.technician = current_technician
        self._runner = AsyncTaskRunner(self)
        self.records = []
        self.all_records = []
        self.setup_ui()

    def setup_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 20, 20, 20)
        layout.setSpacing(12)

        # ---------------- ردیف اول: جستجو، کارشناس و بخش ----------------
        top_bar = QHBoxLayout()

        self.txt_search = QLineEdit()
        self.txt_search.setPlaceholderText("جستجوی سراسری (خدمت، نام فرد، سیستم، توضیح)...")
        bind_debounced_search(self.txt_search, self.filter_data)

        self.cmb_tech = QComboBox()
        self.cmb_tech.addItem("همه کارشناسان", None)
        self.cmb_tech.currentIndexChanged.connect(self.filter_data)

        self.cmb_dept = QComboBox()
        self.cmb_dept.addItem("همه‌ی بخش‌ها", None)
        for key, label in DEPARTMENTS:
            self.cmb_dept.addItem(label, key)
        self.cmb_dept.currentIndexChanged.connect(self.filter_data)

        top_bar.addWidget(QLabel("جستجو:"))
        top_bar.addWidget(self.txt_search, stretch=2)
        top_bar.addWidget(QLabel("کارشناس:"))
        top_bar.addWidget(self.cmb_tech, stretch=1)
        top_bar.addWidget(QLabel("بخش:"))
        top_bar.addWidget(self.cmb_dept, stretch=1)
        layout.addLayout(top_bar)

        # ---------------- ردیف دوم: بازه‌ی زمانی ----------------
        date_bar = QHBoxLayout()

        self.cmb_period = QComboBox()
        for label, key in [
            ("همه‌ی زمان‌ها", "all"),
            ("امروز", "today"),
            ("دیروز", "yesterday"),
            ("۷ روز اخیر", "last7"),
            ("این هفته", "this_week"),
            ("هفته‌ی گذشته", "last_week"),
            ("این ماه", "this_month"),
            ("ماه گذشته", "last_month"),
            ("۳۰ روز اخیر", "last30"),
            ("بازه‌ی دلخواه", "custom"),
        ]:
            self.cmb_period.addItem(label, key)
        self.cmb_period.currentIndexChanged.connect(self._period_changed)

        self.date_from = JalaliDateEdit()
        self.date_from.setCalendarPopup(True)
        self.date_from.setDisplayFormat("yyyy/MM/dd")
        self.date_from.setDate(QDate.currentDate().addDays(-7))
        self.date_from.dateChanged.connect(self.filter_data)

        self.date_to = JalaliDateEdit()
        self.date_to.setCalendarPopup(True)
        self.date_to.setDisplayFormat("yyyy/MM/dd")
        self.date_to.setDate(QDate.currentDate())
        self.date_to.dateChanged.connect(self.filter_data)

        # به‌صورت پیش‌فرض بازه‌ی دلخواه غیرفعال است
        self.date_from.setEnabled(False)
        self.date_to.setEnabled(False)

        date_bar.addWidget(QLabel("بازه‌ی زمانی:"))
        date_bar.addWidget(self.cmb_period)
        date_bar.addWidget(QLabel("از:"))
        date_bar.addWidget(self.date_from)
        date_bar.addWidget(QLabel("تا:"))
        date_bar.addWidget(self.date_to)
        date_bar.addStretch()
        layout.addLayout(date_bar)

        # ---------------- ردیف سوم: دکمه‌های عملیات ----------------
        action_bar = QHBoxLayout()

        self.chk_select_all = QCheckBox("انتخاب همه")
        self.chk_select_all.stateChanged.connect(self._toggle_select_all)

        btn_refresh = QPushButton("بروزرسانی")
        btn_refresh.setProperty("variant", "ghost")
        btn_refresh.setCursor(Qt.PointingHandCursor)
        btn_refresh.clicked.connect(self.load_data)

        btn_edit = QPushButton("ویرایش")
        btn_edit.setCursor(Qt.PointingHandCursor)
        btn_edit.clicked.connect(self.edit_selected)

        btn_delete_sel = QPushButton("حذف انتخاب‌شده‌ها")
        btn_delete_sel.setProperty("variant", "danger")
        btn_delete_sel.setCursor(Qt.PointingHandCursor)
        btn_delete_sel.clicked.connect(self.delete_checked)

        btn_export_sel = QPushButton("خروجی از انتخاب‌شده‌ها")
        btn_export_sel.setCursor(Qt.PointingHandCursor)
        btn_export_sel.clicked.connect(self.export_checked)

        btn_export_all = QPushButton("خروجی اکسل (همه‌ی نمایش)")
        btn_export_all.setProperty("variant", "success")
        btn_export_all.setCursor(Qt.PointingHandCursor)
        btn_export_all.clicked.connect(self.export_displayed)

        action_bar.addWidget(self.chk_select_all)
        action_bar.addStretch()
        action_bar.addWidget(btn_refresh)
        action_bar.addWidget(btn_edit)
        action_bar.addWidget(btn_delete_sel)
        action_bar.addWidget(btn_export_sel)
        action_bar.addWidget(btn_export_all)
        layout.addLayout(action_bar)

        # ---------------- جدول ----------------
        self.table = QTableWidget()
        self.table.setColumnCount(8)
        self.table.setHorizontalHeaderLabels([
            "انتخاب", "ردیف", "کد رهگیری", "تاریخ", "بخش",
            "کارشناس", "مجموع خدمات", "شرح خدمات روز"
        ])
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setAlternatingRowColors(True)
        self.table.verticalHeader().setVisible(False)
        self.table.doubleClicked.connect(self.show_record_details)

        header = self.table.horizontalHeader()
        for i in range(0, 7):
            header.setSectionResizeMode(i, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(7, QHeaderView.Stretch)

        layout.addWidget(self.table, stretch=1)

        self.lbl_status = QLabel("تعداد رکوردها: ۰")
        self.lbl_status.setObjectName("Muted")
        layout.addWidget(self.lbl_status)

    # ---------------- بارگذاری داده ----------------
    @staticmethod
    def _fetch_from_db(db: Session):
        techs = [(t.full_name, t.id)
                 for t in db.query(Technician).populate_existing().filter_by(is_active=True).all()]
        all_records = (
            db.query(ServiceRecord)
            .populate_existing()
            .options(
                selectinload(ServiceRecord.tasks).joinedload(ServiceRecordTask.task),
                joinedload(ServiceRecord.technician),
            )
            .order_by(ServiceRecord.created_at.desc())
            .all()
        )
        all_records.sort(key=lambda r: summary.record_date(r) or date.min, reverse=True)
        return techs, all_records

    def _apply_loaded(self, payload):
        techs, all_records = payload
        self.cmb_tech.blockSignals(True)
        current = self.cmb_tech.currentData()
        self.cmb_tech.clear()
        self.cmb_tech.addItem("همه کارشناسان", None)
        for full_name, tid in techs:
            self.cmb_tech.addItem(full_name, tid)
        idx = self.cmb_tech.findData(current)
        if idx >= 0:
            self.cmb_tech.setCurrentIndex(idx)
        self.cmb_tech.blockSignals(False)
        self.all_records = all_records
        self.filter_data()

    def load_data(self):
        if is_network_session(self.db):
            def _bg():
                with SessionLocal() as worker_db:
                    result = self._fetch_from_db(worker_db)
                    worker_db.expunge_all()
                    return result

            self._runner.run(
                _bg,
                self._apply_loaded,
                on_error=lambda msg: QMessageBox.warning(
                    self, "خطای اتصال", f"دریافت گزارشات کلی IT ممکن نشد:\n{msg}"),
            )
            return

        payload = self._fetch_from_db(self.db)
        end_read_transaction(self.db)
        self._apply_loaded(payload)

    def show_record_details(self, index):
        row = index.row()
        if 0 <= row < len(self.records):
            RecordDetailDialog(self.records[row], self).exec()

    # ---------------- منطق بازه‌ی زمانی ----------------
    def _period_changed(self):
        is_custom = self.cmb_period.currentData() == "custom"
        self.date_from.setEnabled(is_custom)
        self.date_to.setEnabled(is_custom)
        self.filter_data()

    def _date_range(self):
        """بازه‌ی (start, end) را بر اساس انتخاب کاربر برمی‌گرداند؛ None یعنی بدون محدودیت."""
        key = self.cmb_period.currentData()
        today = datetime.now().date()

        if key == "all":
            return None
        if key == "today":
            start = end = today
        elif key == "yesterday":
            start = end = today - timedelta(days=1)
        elif key == "last7":
            start, end = today - timedelta(days=6), today
        elif key == "last30":
            start, end = today - timedelta(days=29), today
        elif key == "this_week":
            start, end = week_start(today), today
        elif key == "last_week":
            ws = week_start(today) - timedelta(days=7)
            start, end = ws, ws + timedelta(days=6)
        elif key == "this_month":
            start, end = jalali.month_start(today), today
        elif key == "last_month":
            start, end = jalali.prev_month_range(today)
        elif key == "custom":
            start = self.date_from.date().toPython()
            end = self.date_to.date().toPython()
        else:
            return None

        return (start, end)

    # ---------------- فیلتر ----------------
    def filter_data(self):
        search_query = self.txt_search.text().strip().lower()
        search_words = search_query.split() if search_query else []
        selected_tech_id = self.cmb_tech.currentData()
        selected_dept = self.cmb_dept.currentData()
        rng = self._date_range()

        self.records = []
        for rec in self.all_records:
            if selected_tech_id and rec.technician_id != selected_tech_id:
                continue
            if selected_dept and (rec.department or "IT") != selected_dept:
                continue

            day = summary.record_date(rec)
            if rng and day is not None and not (rng[0] <= day <= rng[1]):
                continue

            if search_words:
                text = summary.searchable_text(rec)
                if not all(word in text for word in search_words):
                    continue

            self.records.append(rec)

        self.populate_table(self.records)

    def populate_table(self, records):
        self.chk_select_all.blockSignals(True)
        self.chk_select_all.setChecked(False)
        self.chk_select_all.blockSignals(False)

        def _populate():
            self.table.setRowCount(len(records))
            for row, rec in enumerate(records):
                chk = QTableWidgetItem()
                chk.setFlags(Qt.ItemIsUserCheckable | Qt.ItemIsEnabled | Qt.ItemIsSelectable)
                chk.setCheckState(Qt.Unchecked)
                chk.setTextAlignment(Qt.AlignCenter)
                self.table.setItem(row, 0, chk)

                values = [
                    str(row + 1),
                    f"#{rec.id}",
                    summary.date_text(rec),
                    summary.dept_label(rec),
                    rec.technician_name_snapshot or "-",
                    str(summary.total_count(rec)),
                    summary.summary_text(rec),
                ]
                for col, val in enumerate(values, start=1):
                    item = QTableWidgetItem(val)
                    item.setTextAlignment(Qt.AlignCenter if col < 7 else Qt.AlignLeft | Qt.AlignVCenter)
                    self.table.setItem(row, col, item)

        fast_populate_table(self.table, _populate)
        total = sum(summary.total_count(r) for r in records)
        self.lbl_status.setText(
            f"نمایش {len(records)} برگه‌ی روزانه | مجموع خدمات: {total} | "
            "دابل‌کلیک روی ردیف برای جزئیات.")

    # ---------------- انتخاب ----------------
    def _toggle_select_all(self, state):
        check = Qt.Checked if state == Qt.Checked.value else Qt.Unchecked
        for row in range(self.table.rowCount()):
            item = self.table.item(row, 0)
            if item:
                item.setCheckState(check)

    def _checked_records(self):
        result = []
        for row in range(self.table.rowCount()):
            item = self.table.item(row, 0)
            if item and item.checkState() == Qt.Checked and row < len(self.records):
                result.append(self.records[row])
        return result

    def _selected_record(self):
        row = self.table.currentRow()
        if row < 0 or row >= len(self.records):
            QMessageBox.information(self, "توجه", "لطفاً ابتدا یک رکورد را از جدول انتخاب کنید.")
            return None
        return self.records[row]

    # ---------------- عملیات ----------------
    def edit_selected(self):
        record = self._selected_record()
        if not record:
            return
        if not can_modify(self.technician, record, admin_context=True):
            QMessageBox.warning(self, "عدم دسترسی", PERM_DENIED_MSG)
            return
        EditServiceRecordDialog(self.db, record, self, actor=self.technician).exec()
        self.load_data()

    def delete_checked(self):
        targets = self._checked_records()
        if not targets:
            QMessageBox.information(self, "توجه", "هیچ رکوردی انتخاب نشده است.")
            return
        if any(not can_modify(self.technician, rec, admin_context=True) for rec in targets):
            QMessageBox.warning(self, "عدم دسترسی", PERM_DENIED_MSG)
            return
        confirm = QMessageBox.question(
            self, "تأیید حذف",
            f"آیا از حذف {len(targets)} رکورد انتخاب‌شده مطمئن هستید؟ این عملیات قابل بازگشت نیست.",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
        )
        if confirm != QMessageBox.Yes:
            return
        ids = [rec.id for rec in targets if rec.id is not None]
        if ids:
            self.db.query(ServiceRecordTask).filter(
                ServiceRecordTask.service_record_id.in_(ids)).delete(synchronize_session=False)
            self.db.query(ServiceRecord).filter(
                ServiceRecord.id.in_(ids)).delete(synchronize_session=False)
        self.db.commit()
        QMessageBox.information(self, "موفق", f"{len(targets)} رکورد حذف شد.")
        self.load_data()

    def export_checked(self):
        targets = self._checked_records()
        if not targets:
            QMessageBox.information(self, "توجه", "هیچ رکوردی انتخاب نشده است.")
            return
        self._export(targets, "IT_Reports_Selected.xlsx")

    def export_displayed(self):
        if not self.records:
            QMessageBox.warning(self, "خطا", "رکوردی برای خروجی گرفتن وجود ندارد.")
            return
        self._export(self.records, "IT_Reports.xlsx")

    def _export(self, records, default_name):
        filepath, _ = QFileDialog.getSaveFileName(
            self, "ذخیره فایل اکسل", default_name, "Excel Files (*.xlsx)"
        )
        if not filepath:
            return
        from reports.excel_exporter import export_records_to_excel
        selected_tech_id = self.cmb_tech.currentData()
        selected_tech = self.db.get(Technician, selected_tech_id) if selected_tech_id else None
        end_read_transaction(self.db)
        records_snap = list(records)
        run_excel_export(
            self,
            lambda: export_records_to_excel(filepath, records_snap, technician=selected_tech),
            f"فایل اکسل با موفقیت ذخیره شد:\n{filepath}",
        )
