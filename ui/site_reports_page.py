"""گزارش‌های واحد سایت — جدا از واحد IT تا کارِ بخش‌ها قاطی نشود.

دو تبِ داخلی («گزارش روزانه» و «پایش شبکه‌ها») با انتخاب، ویرایش، حذف و خروجی
اکسل (همان دو شیتِ فایل مدیریت) — دقیقاً مثل امکاناتِ واحد IT.

  • حالت شخصی (admin=False): فقط ردیف‌های همان کارشناس.
  • حالت مدیر (admin=True): همه‌ی کارشناسان + فیلترِ کارشناس.
"""
from datetime import datetime, timedelta

from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QLabel, QLineEdit,
                               QPushButton, QTableWidget, QTableWidgetItem, QHeaderView,
                               QComboBox, QFileDialog, QMessageBox,
                               QAbstractItemView, QTabWidget, QCheckBox)
from PySide6.QtCore import Qt, QDate
from ui.date_edit import JalaliDateEdit
from utils import jalali
from utils.security import can_modify, is_admin, PERM_DENIED_MSG
from sqlalchemy.orm import Session

from database.connection import SessionLocal, end_read_transaction
from database.models import (SiteDailyActivity, SiteNetworkStat, Technician,
                             SITE_PLATFORMS)
from ui.async_worker import AsyncTaskRunner, is_network_session, run_excel_export
from ui.site_page import DAILY_COLUMNS, NETWORK_COLUMNS
from ui.site_row_edit_dialog import SiteRowEditDialog
from ui.widgets import fast_populate_table, bind_debounced_search

_PERIODS = [
    ("همه‌ی زمان‌ها", "all"), ("امروز", "today"), ("دیروز", "yesterday"),
    ("۷ روز اخیر", "last7"), ("این هفته", "this_week"), ("هفته‌ی گذشته", "last_week"),
    ("این ماه", "this_month"), ("ماه گذشته", "last_month"), ("۳۰ روز اخیر", "last30"),
    ("بازه‌ی دلخواه", "custom"),
]


def _week_start(d):
    return d - timedelta(days=(d.weekday() - 5) % 7)


class SiteReportsPage(QWidget):
    def __init__(self, db_session: Session, technician=None, admin=False, parent=None,
                 defer_initial_load: bool = False):
        super().__init__(parent)
        self.db = db_session
        self.technician = technician
        self.admin = admin
        self._runner = AsyncTaskRunner(self)
        self.daily_all = []
        self.net_all = []
        self.daily_shown = []
        self.net_shown = []
        self.setup_ui()
        if not defer_initial_load:
            self.load_data()

    # ------------------------------------------------------------------ UI
    def setup_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 20, 20, 20)
        layout.setSpacing(12)

        title = QLabel("گزارشات واحد سایت" if self.admin else "گزارش‌های سایتِ من")
        title.setObjectName("PageTitle")
        layout.addWidget(title)

        bar = QHBoxLayout()
        self.txt_search = QLineEdit()
        self.txt_search.setPlaceholderText("جستجو در بستر، شرح، وضعیت، توضیحات...")
        bind_debounced_search(self.txt_search, self.apply_filters)
        bar.addWidget(QLabel("جستجو:"))
        bar.addWidget(self.txt_search, 2)

        self.cmb_platform = QComboBox()
        self.cmb_platform.addItem("همه‌ی بسترها", None)
        for p in SITE_PLATFORMS:
            self.cmb_platform.addItem(p, p)
        self.cmb_platform.currentIndexChanged.connect(self.apply_filters)
        bar.addWidget(QLabel("بستر:"))
        bar.addWidget(self.cmb_platform, 1)

        self.cmb_tech = None
        if self.admin:
            self.cmb_tech = QComboBox()
            self.cmb_tech.addItem("همه کارشناسان", None)
            self.cmb_tech.currentIndexChanged.connect(self.apply_filters)
            bar.addWidget(QLabel("کارشناس:"))
            bar.addWidget(self.cmb_tech, 1)
        layout.addLayout(bar)

        bar2 = QHBoxLayout()
        self.cmb_period = QComboBox()
        for label, key in _PERIODS:
            self.cmb_period.addItem(label, key)
        self.cmb_period.currentIndexChanged.connect(self._period_changed)
        self.date_from = JalaliDateEdit(); self.date_from.setCalendarPopup(True)
        self.date_from.setDisplayFormat("yyyy/MM/dd")
        self.date_from.setDate(QDate.currentDate().addDays(-30))
        self.date_from.dateChanged.connect(self.apply_filters); self.date_from.setEnabled(False)
        self.date_to = JalaliDateEdit(); self.date_to.setCalendarPopup(True)
        self.date_to.setDisplayFormat("yyyy/MM/dd")
        self.date_to.setDate(QDate.currentDate())
        self.date_to.dateChanged.connect(self.apply_filters); self.date_to.setEnabled(False)
        bar2.addWidget(QLabel("بازه‌ی زمانی:")); bar2.addWidget(self.cmb_period)
        bar2.addWidget(QLabel("از:")); bar2.addWidget(self.date_from)
        bar2.addWidget(QLabel("تا:")); bar2.addWidget(self.date_to)
        bar2.addStretch()
        layout.addLayout(bar2)

        # نوار عملیات (روی تبِ فعال اثر می‌گذارد)
        action = QHBoxLayout()
        self.chk_all = QCheckBox("انتخاب همه")
        self.chk_all.stateChanged.connect(self._toggle_all)
        action.addWidget(self.chk_all)
        action.addStretch()
        btn_refresh = QPushButton("بروزرسانی"); btn_refresh.setProperty("variant", "ghost")
        btn_refresh.setCursor(Qt.PointingHandCursor); btn_refresh.clicked.connect(self.load_data)
        btn_edit = QPushButton("ویرایش"); btn_edit.setCursor(Qt.PointingHandCursor)
        btn_edit.clicked.connect(self.edit_selected)
        btn_del = QPushButton("حذف انتخاب‌شده‌ها"); btn_del.setProperty("variant", "danger")
        btn_del.setCursor(Qt.PointingHandCursor); btn_del.clicked.connect(self.delete_checked)
        btn_exp_sel = QPushButton("خروجی از انتخاب‌شده‌ها"); btn_exp_sel.setCursor(Qt.PointingHandCursor)
        btn_exp_sel.clicked.connect(self.export_checked)
        btn_exp_all = QPushButton("خروجی اکسل (همه‌ی نمایش)")
        btn_exp_all.setProperty("variant", "success"); btn_exp_all.setCursor(Qt.PointingHandCursor)
        btn_exp_all.clicked.connect(self.export_displayed)
        for b in (btn_refresh, btn_edit, btn_del, btn_exp_sel, btn_exp_all):
            action.addWidget(b)
        layout.addLayout(action)

        self.inner = QTabWidget()
        self.inner.currentChanged.connect(lambda *_: self.chk_all.setChecked(False))
        self.tbl_daily = self._make_table(self._daily_headers())
        self.tbl_daily.doubleClicked.connect(lambda *_: self.edit_selected())
        self.tbl_net = self._make_table(self._net_headers())
        self.tbl_net.doubleClicked.connect(lambda *_: self.edit_selected())
        self.inner.addTab(self._wrap(self.tbl_daily, "lbl_daily"), "گزارش روزانه")
        self.inner.addTab(self._wrap(self.tbl_net, "lbl_net"), "پایش شبکه‌ها")
        layout.addWidget(self.inner, 1)

    def _wrap(self, table, label_attr):
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(0, 8, 0, 0)
        lay.addWidget(table, 1)
        lbl = QLabel(""); lbl.setObjectName("Muted")
        setattr(self, label_attr, lbl)
        lay.addWidget(lbl)
        return w

    def _make_table(self, headers):
        t = QTableWidget()
        t.setColumnCount(len(headers))
        t.setHorizontalHeaderLabels(headers)
        t.setEditTriggers(QAbstractItemView.NoEditTriggers)
        t.setSelectionBehavior(QAbstractItemView.SelectRows)
        t.setAlternatingRowColors(True)
        t.verticalHeader().setVisible(False)
        header = t.horizontalHeader()
        for i in range(len(headers) - 1):
            header.setSectionResizeMode(i, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(len(headers) - 1, QHeaderView.Stretch)
        return t

    def _daily_headers(self):
        base = ["انتخاب", "ردیف", "تاریخ"]
        if self.admin:
            base.append("کارشناس")
        return base + ["نام بستر", "نوع فعالیت", "شرح کار انجام‌شده", "وضعیت", "توضیحات"]

    def _net_headers(self):
        base = ["انتخاب", "ردیف", "تاریخ"]
        if self.admin:
            base.append("کارشناس")
        return base + ["نام بستر", "دنبال‌کننده/عضو", "بازدید", "تعامل", "پست",
                       "استوری", "رشد", "وضعیت صفحه", "توضیحات"]

    # ------------------------------------------------------------ داده‌ها
    @staticmethod
    def _fetch_from_db(db: Session, admin: bool, tech_id):
        techs = []
        if admin:
            techs = [(t.full_name, t.id)
                     for t in db.query(Technician).populate_existing().filter_by(is_active=True).all()]
        dq = db.query(SiteDailyActivity).populate_existing()
        nq = db.query(SiteNetworkStat).populate_existing()
        if not admin:
            if tech_id is None:
                return [], [], []
            dq = dq.filter(SiteDailyActivity.technician_id == tech_id)
            nq = nq.filter(SiteNetworkStat.technician_id == tech_id)
        daily_rows = dq.order_by(SiteDailyActivity.report_date.desc(),
                                 SiteDailyActivity.id.desc()).all()
        net_rows = nq.order_by(SiteNetworkStat.report_date.desc(),
                               SiteNetworkStat.id.desc()).all()
        return techs, daily_rows, net_rows

    def _apply_loaded(self, payload):
        techs, daily_rows, net_rows = payload
        if self.admin and self.cmb_tech is not None:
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
        self.daily_all = daily_rows
        self.net_all = net_rows
        self.apply_filters()

    def load_data(self):
        tech_id = self.technician.id if self.technician is not None else None
        admin = self.admin
        if is_network_session(self.db):
            def _bg():
                with SessionLocal() as worker_db:
                    result = self._fetch_from_db(worker_db, admin, tech_id)
                    worker_db.expunge_all()
                    return result

            self._runner.run(
                _bg,
                self._apply_loaded,
                on_error=lambda msg: QMessageBox.warning(
                    self, "خطای اتصال", f"دریافت گزارش‌های سایت ممکن نشد:\n{msg}"),
            )
            return

        payload = self._fetch_from_db(self.db, admin, tech_id)
        end_read_transaction(self.db)
        self._apply_loaded(payload)

    def _period_changed(self):
        is_custom = self.cmb_period.currentData() == "custom"
        self.date_from.setEnabled(is_custom)
        self.date_to.setEnabled(is_custom)
        self.apply_filters()

    def _date_range(self):
        key = self.cmb_period.currentData()
        today = datetime.now().date()
        if key == "all":
            return None
        if key == "today":
            return today, today
        if key == "yesterday":
            y = today - timedelta(days=1); return y, y
        if key == "last7":
            return today - timedelta(days=6), today
        if key == "last30":
            return today - timedelta(days=29), today
        if key == "this_week":
            return _week_start(today), today
        if key == "last_week":
            ws = _week_start(today) - timedelta(days=7)
            return ws, ws + timedelta(days=6)
        if key == "this_month":
            return jalali.month_start(today), today
        if key == "last_month":
            return jalali.prev_month_range(today)
        if key == "custom":
            return self.date_from.date().toPython(), self.date_to.date().toPython()
        return None

    def _match(self, row, words, platform, tech_id, rng):
        if platform and (row.platform or "") != platform:
            return False
        if tech_id and row.technician_id != tech_id:
            return False
        if rng and row.report_date is not None and not (rng[0] <= row.report_date <= rng[1]):
            return False
        if words:
            text = self._searchable(row).lower()
            if not all(w in text for w in words):
                return False
        return True

    @staticmethod
    def _searchable(row):
        parts = [row.technician_name_snapshot or "", row.platform or "",
                 (jalali.fmt(row.report_date) if row.report_date else ""),
                 getattr(row, "activity_type", "") or "",
                 getattr(row, "description", "") or "",
                 getattr(row, "status", "") or "",
                 getattr(row, "growth", "") or "",
                 getattr(row, "page_status", "") or "",
                 row.note or ""]
        return " ".join(parts)

    def apply_filters(self, *_):
        query = self.txt_search.text().strip().lower()
        words = query.split() if query else []
        platform = self.cmb_platform.currentData()
        tech_id = self.cmb_tech.currentData() if (self.admin and self.cmb_tech) else None
        rng = self._date_range()
        self.daily_shown = [r for r in self.daily_all
                            if self._match(r, words, platform, tech_id, rng)]
        self.net_shown = [r for r in self.net_all
                          if self._match(r, words, platform, tech_id, rng)]
        self.chk_all.blockSignals(True); self.chk_all.setChecked(False); self.chk_all.blockSignals(False)
        self._fill_daily()
        self._fill_net()

    def _dt(self, d):
        return jalali.fmt(d)

    def _checkbox_item(self):
        it = QTableWidgetItem()
        it.setFlags(Qt.ItemIsUserCheckable | Qt.ItemIsEnabled | Qt.ItemIsSelectable)
        it.setCheckState(Qt.Unchecked)
        it.setTextAlignment(Qt.AlignCenter)
        return it

    def _set_row(self, table, row, values):
        table.setItem(row, 0, self._checkbox_item())
        for i, val in enumerate(values):
            col = i + 1
            item = QTableWidgetItem("-" if val in (None, "") else str(val))
            last = (col == len(values))
            item.setTextAlignment((Qt.AlignLeft if last else Qt.AlignCenter) | Qt.AlignVCenter)
            table.setItem(row, col, item)

    def _fill_daily(self):
        t = self.tbl_daily

        def _populate():
            t.setRowCount(len(self.daily_shown))
            for row, r in enumerate(self.daily_shown):
                vals = [row + 1, self._dt(r.report_date)]
                if self.admin:
                    vals.append(r.technician_name_snapshot or "-")
                vals += [r.platform, r.activity_type, r.description, r.status, r.note]
                self._set_row(t, row, vals)

        fast_populate_table(t, _populate)
        self.lbl_daily.setText(f"تعداد ردیف‌های گزارش روزانه: {len(self.daily_shown)}")

    def _fill_net(self):
        t = self.tbl_net

        def _populate():
            t.setRowCount(len(self.net_shown))
            for row, r in enumerate(self.net_shown):
                vals = [row + 1, self._dt(r.report_date)]
                if self.admin:
                    vals.append(r.technician_name_snapshot or "-")
                vals += [r.platform, r.followers, r.impressions, r.engagement,
                         r.posts, r.stories, r.growth, r.page_status, r.note]
                self._set_row(t, row, vals)

        fast_populate_table(t, _populate)
        self.lbl_net.setText(f"تعداد ردیف‌های پایش شبکه‌ها: {len(self.net_shown)}")

    # ------------------------------------------------------------ تبِ فعال
    def _active(self):
        """(جدول, لیستِ نمایش, ستون‌ها) برای تبِ فعال."""
        if self.inner.currentIndex() == 0:
            return self.tbl_daily, self.daily_shown, DAILY_COLUMNS
        return self.tbl_net, self.net_shown, NETWORK_COLUMNS

    def _toggle_all(self, state):
        table, _, _ = self._active()
        check = Qt.Checked if state == Qt.Checked.value else Qt.Unchecked
        for row in range(table.rowCount()):
            it = table.item(row, 0)
            if it:
                it.setCheckState(check)

    def _checked(self, table, shown):
        out = []
        for row in range(table.rowCount()):
            it = table.item(row, 0)
            if it and it.checkState() == Qt.Checked and row < len(shown):
                out.append(shown[row])
        return out

    # ------------------------------------------------------------ عملیات
    def edit_selected(self):
        table, shown, columns = self._active()
        row = table.currentRow()
        if row < 0 or row >= len(shown):
            QMessageBox.information(self, "توجه", "ابتدا یک ردیف را انتخاب کنید.")
            return
        target = shown[row]
        if not can_modify(self.technician, target, admin_context=self.admin):
            QMessageBox.warning(self, "عدم دسترسی", PERM_DENIED_MSG)
            return
        title = "ویرایش ردیف گزارش روزانه" if columns is DAILY_COLUMNS else "ویرایش ردیف پایش شبکه‌ها"
        dlg = SiteRowEditDialog(
            self.db, target, columns, title=title, parent=self,
            actor=self.technician, admin_context=self.admin,
        )
        if dlg.exec():
            self.load_data()

    def delete_checked(self):
        table, shown, _ = self._active()
        targets = self._checked(table, shown)
        if not targets:
            QMessageBox.information(self, "توجه", "هیچ ردیفی انتخاب نشده است.")
            return
        if any(not can_modify(self.technician, r, admin_context=self.admin) for r in targets):
            QMessageBox.warning(self, "عدم دسترسی", PERM_DENIED_MSG)
            return
        confirm = QMessageBox.question(
            self, "تأیید حذف",
            f"آیا {len(targets)} ردیفِ انتخاب‌شده حذف شود؟ این عملیات قابل بازگشت نیست.",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        if confirm != QMessageBox.Yes:
            return
        model = type(targets[0])
        ids = [r.id for r in targets if r.id is not None]
        if ids:
            del_q = self.db.query(model).filter(model.id.in_(ids))
            if not is_admin(self.technician) and not (self.technician is None and self.admin):
                del_q = del_q.filter(model.technician_id == self.technician.id)
            del_q.delete(synchronize_session=False)
        self.db.commit()
        QMessageBox.information(self, "موفق", f"{len(targets)} ردیف حذف شد.")
        self.load_data()

    def export_checked(self):
        daily = self._checked(self.tbl_daily, self.daily_shown)
        net = self._checked(self.tbl_net, self.net_shown)
        if not daily and not net:
            QMessageBox.information(
                self, "توجه",
                "هیچ ردیفی انتخاب نشده است. (در هر دو تب می‌توانید ردیف تیک بزنید.)")
            return
        self._export(daily, net, "Site_Reports_Selected.xlsx")

    def export_displayed(self):
        if not self.daily_shown and not self.net_shown:
            QMessageBox.warning(self, "خطا", "ردیفی برای خروجی گرفتن وجود ندارد.")
            return
        self._export(self.daily_shown, self.net_shown, "Site_Reports.xlsx")

    def _export(self, daily_rows, net_rows, default_name):
        filepath, _ = QFileDialog.getSaveFileName(
            self, "ذخیره فایل اکسل", default_name, "Excel Files (*.xlsx)")
        if not filepath:
            return
        from reports.site_excel_exporter import export_site_to_excel
        daily_snap = list(daily_rows)
        net_snap = list(net_rows)
        tech = self.technician if not self.admin else None
        run_excel_export(
            self,
            lambda: export_site_to_excel(filepath, daily_snap, net_snap, technician=tech),
            f"فایل اکسل ذخیره شد:\n{filepath}",
        )
