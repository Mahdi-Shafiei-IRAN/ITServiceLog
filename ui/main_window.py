from PySide6.QtWidgets import (QApplication, QMainWindow, QTabWidget, QVBoxLayout, QHBoxLayout,
                               QWidget, QPushButton)
from PySide6.QtCore import Qt
from database.connection import SessionLocal, end_read_transaction
from ui.daily_entry_page import DailyEntryPage
from ui.site_page import SitePage
from ui.site_reports_page import SiteReportsPage
from ui.named_services_page import NamedServicesPage
from ui.my_reports_page import MyReportsPage
from ui.report_tabs import ReportTabs
# DashboardPage به‌صورت تنبل (فقط هنگام باز شدن تبِ داشبورد) import می‌شود تا
# کتابخانه‌ی سنگین matplotlib در زمان اجرای برنامه بارگذاری نشود و باز شدن سریع‌تر باشد.
from ui.tasks_page import TasksPage
from ui.technicians_page import TechniciansPage
from ui.admin_reports_page import AdminReportsPage
from ui.key_activities_page import KeyActivitiesPage
from ui.theme import set_variant, make_theme_toggle
from ui.updater import UpdateChecker
from database.models import DEPT_LABELS, DEPT_SITE, DEPT_IT

class MainWindow(QMainWindow):
    def __init__(self, current_technician):
        super().__init__()
        self.technician = current_technician
        self.db_session = SessionLocal()
        self.wants_logout = False # فلگ برای خروج از حساب
        self._dash_index = None   # ایندکس تب داشبورد (برای ساخت تنبل)
        self._dash_host = None
        self.tab_dashboard = None
        
        self.setWindowTitle(f"IT Service Log - کاربر: {self.technician.full_name} ({self.technician.role})")
        self.setMinimumSize(1100, 768)
        self.setup_ui()
        end_read_transaction(self.db_session)
        self.updater = UpdateChecker(self)  # اعلان نسخه‌ی جدید (فقط نسخه‌ی نصب‌شده)

    def setup_ui(self):
        central_widget = QWidget()
        self.setCentralWidget(central_widget)
        layout = QVBoxLayout(central_widget)
        layout.setContentsMargins(0, 0, 0, 0)

        self.tabs = QTabWidget()
        self.tabs.currentChanged.connect(self.on_tab_changed)

        # ----- گوشه تب‌ها: تغییر تم + خروج از حساب -----
        corner = QWidget()
        corner_layout = QHBoxLayout(corner)
        corner_layout.setContentsMargins(6, 4, 6, 4)
        corner_layout.setSpacing(8)

        self.btn_theme = make_theme_toggle()
        corner_layout.addWidget(self.btn_theme)

        btn_logout = QPushButton("خروج از حساب")
        set_variant(btn_logout, "danger")
        btn_logout.setCursor(Qt.PointingHandCursor)
        btn_logout.clicked.connect(self.logout)
        corner_layout.addWidget(btn_logout)

        self.tabs.setCornerWidget(corner, Qt.TopLeftCorner)  # گوشه چپ (چون راست‌چین است)
        
        # --- یک تب ثبت برای هر بخشی که کاربر به آن دسترسی دارد ---
        # واحد IT: برگه‌ی تیکی/تعدادی. واحد سایت: دو تبِ جدولی مطابق فایل مدیریت.
        self.entry_tabs = {}
        for dept in self.technician.departments():
            if dept == DEPT_SITE:
                page = SitePage(self.db_session, self.technician)
                self.tabs.addTab(page, "واحد سایت")
            else:
                page = DailyEntryPage(self.db_session, self.technician, dept)
                self.tabs.addTab(page, f"ثبت روزانه — {DEPT_LABELS.get(dept, dept)}")
            self.entry_tabs[dept] = page

        # --- کارهای شاخص من: مدیرها همیشه؛ بقیه با تیکِ «ثبت کارهای شاخص» ---
        if self.technician.can_use_key_activities():
            self.tab_key_activities = KeyActivitiesPage(
                self.db_session, self.technician, defer_initial_load=True)
            self.tabs.addTab(self.tab_key_activities, "کارهای شاخص من")

        # --- «گزارش‌های من»: یک تب با تب‌های داخلی (IT / سایت / نام‌دار) ---
        depts = self.technician.departments()
        has_it = DEPT_IT in depts
        has_site = DEPT_SITE in depts

        my_children = []
        if has_it:
            self.tab_my_reports = MyReportsPage(
                self.db_session, self.technician, defer_initial_load=True)
            my_children.append(("IT", self.tab_my_reports))
        if has_site:
            self.tab_my_site = SiteReportsPage(
                self.db_session, technician=self.technician, admin=False, defer_initial_load=True)
            my_children.append(("سایت", self.tab_my_site))
        if has_it:
            self.tab_my_named = NamedServicesPage(
                self.db_session, technician=self.technician, admin=False, defer_initial_load=True)
            my_children.append(("نام‌دار", self.tab_my_named))
        if my_children:
            self.tab_my = ReportTabs(my_children)
            self.tabs.addTab(self.tab_my, "گزارش‌های من")

        # --- تب‌های مدیر ---
        if self.technician.role == "Administrator":
            # گزارشات کلی IT با دو تب داخلی: تعدادی و نام‌دار
            self.tab_admin_reports = AdminReportsPage(
                self.db_session, current_technician=self.technician)
            self.tab_admin_named = NamedServicesPage(
                self.db_session, technician=self.technician, admin=True, defer_initial_load=True)
            self.tab_admin_it = ReportTabs([
                ("تعدادی", self.tab_admin_reports),
                ("نام‌دار", self.tab_admin_named),
            ])
            self.tabs.addTab(self.tab_admin_it, "گزارشات کلی IT")

            # گزارشات کلی واحد سایت (خودش دو تب داخلی روزانه/پایش دارد)
            self.tab_admin_site = SiteReportsPage(
                self.db_session, technician=self.technician, admin=True, defer_initial_load=True)
            self.tabs.addTab(self.tab_admin_site, "گزارشات کلی واحد سایت")

            # گزارش کلی کارهای شاخص: همه‌ی کاربران، فقط‌خواندنی
            self.tab_admin_key = KeyActivitiesPage(
                self.db_session, self.technician, admin=True, defer_initial_load=True)
            self.tabs.addTab(self.tab_admin_key, "گزارش کلی کارهای شاخص")

            # داشبورد تنبل: یک ظرف ثابت می‌گذاریم و نمودارها را فقط در اولین باز شدن می‌سازیم
            self.tab_dashboard = None
            self._dash_host = QWidget()
            dash_layout = QVBoxLayout(self._dash_host)
            dash_layout.setContentsMargins(0, 0, 0, 0)
            self._dash_index = self.tabs.addTab(self._dash_host, "داشبورد مدیریت")
            self.tab_tasks = TasksPage(self.db_session, defer_initial_load=True)
            self.tabs.addTab(self.tab_tasks, "مدیریت خدمات")
            self.tab_technicians = TechniciansPage(
                self.db_session, self.technician, defer_initial_load=True)
            self.tabs.addTab(self.tab_technicians, "مدیریت کاربران IT")

        layout.addWidget(self.tabs)

    def logout(self):
        self.wants_logout = True
        self.close() # پنجره را می‌بندد تا فایل main.py لاگین را دوباره باز کند

    def closeEvent(self, event):
        try:
            self.db_session.close()
        except Exception:
            pass
        super().closeEvent(event)

    def on_tab_changed(self, index):
        # ساخت تنبل داشبورد در اولین باز شدن بدون removeTab/insertTab (جلوگیری از دوبار اجرا شدن)
        if index == self._dash_index:
            if self.tab_dashboard is None:
                QApplication.setOverrideCursor(Qt.WaitCursor)
                try:
                    from ui.dashboard_page import DashboardPage
                    self.tab_dashboard = DashboardPage(self.db_session)
                    self._dash_host.layout().addWidget(self.tab_dashboard)
                finally:
                    QApplication.restoreOverrideCursor()
            else:
                self.tab_dashboard.refresh_dashboard()
            return

        current_widget = self.tabs.widget(index)
        if hasattr(current_widget, 'load_data'): current_widget.load_data()
        elif hasattr(current_widget, 'load_tasks'): current_widget.load_tasks()
        elif hasattr(current_widget, 'load_technicians'): current_widget.load_technicians()
        elif hasattr(current_widget, 'load_records'): current_widget.load_records()
        elif hasattr(current_widget, 'refresh_dashboard'): current_widget.refresh_dashboard()