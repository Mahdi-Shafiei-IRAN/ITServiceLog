"""ابزارهای اجرای پس‌زمینه (QThread) برای جلوگیری از قفل شدن رابط کاربری در عملیات شبکه‌ای و دیسک."""
from PySide6.QtCore import QObject, QThread, Qt, Signal, Slot
from PySide6.QtWidgets import QApplication, QMessageBox

try:
    import shiboken6

    def _is_valid(obj) -> bool:
        return obj is not None and shiboken6.isValid(obj)
except ImportError:  # pragma: no cover
    def _is_valid(obj) -> bool:
        return obj is not None


# نگه‌داشتن مرجع قوی به workerهای فعال تا قبل از پایان کامل ترد توسط GC حذف نشوند
_ACTIVE_WORKERS = set()


def is_network_session(db) -> bool:
    """آیا سشن به دیتابیس شبکه‌ای (PostgreSQL / SQL Server) متصل است؟"""
    if db is None:
        return False
    try:
        bind = db.get_bind()
        return bind is not None and bind.dialect.name != "sqlite"
    except Exception:
        return False


def wait_for_active_workers(timeout_ms: int = 3000):
    """در هنگام خروج کامل برنامه صبر می‌کند تا تردهای کوتاه‌عمرِ در حال اجرا تمیز بسته شوند."""
    for worker in list(_ACTIVE_WORKERS):
        try:
            if _is_valid(worker.thread) and worker.thread.isRunning():
                worker.thread.wait(timeout_ms)
        except Exception:
            pass
        _ACTIVE_WORKERS.discard(worker)


class _RunnerThread(QThread):
    """ترد اجرایی که فقط تابع پایتونی را در پس‌زمینه اجرا می‌کند و هیچ سیگنال داده‌ای از ترد فرعی نمی‌فرستد."""

    def __init__(self, function):
        super().__init__()
        self._function = function
        self.ok = False
        self.result = None
        self.error = ""

    def run(self):
        try:
            self.result = self._function()
            self.ok = True
        except Exception as exc:
            self.error = str(exc)
            self.ok = False


class FunctionWorker(QObject):
    """اجرای تابع در QThread پس‌زمینه و تحویل قطعی نتیجه روی ترد اصلی رابط کاربری (Main UI Thread).

    مهم: این QObject هرگز moveToThread نمی‌شود و روی ترد اصلی باقی می‌ماند؛ بنابراین با اتصال
    QueuedConnection به پایان QThread، سیگنال‌های finished و failed همیشه ۱۰۰٪ روی ترد اصلی UI
    منتشر می‌شوند و ویجت‌های ویندوز هرگز از ترد فرعی لمس نمی‌شوند.
    """

    finished = Signal(object)
    failed = Signal(str)

    def __init__(self, function, parent=None):
        app = QApplication.instance()
        super().__init__(parent)
        if app is not None and self.thread() is not app.thread():
            self.moveToThread(app.thread())
        self.function = function
        self.thread = _RunnerThread(function)
        self.thread.finished.connect(self._on_thread_finished, Qt.QueuedConnection)

    def start(self):
        _ACTIVE_WORKERS.add(self)
        self.thread.start()

    @Slot()
    def _on_thread_finished(self):
        _ACTIVE_WORKERS.discard(self)
        ok = self.thread.ok
        result = self.thread.result
        error = self.thread.error
        self.thread.result = None
        self.thread.deleteLater()
        self.deleteLater()
        if ok:
            self.finished.emit(result)
        else:
            self.failed.emit(error)


class AsyncTaskRunner(QObject):
    """مدیریت اجرای غیرهمزمان یک صفحه با حذف خودکار پاسخ‌های کهنه (Race-condition safe)."""

    def __init__(self, host_widget):
        super().__init__(host_widget)
        self._host = host_widget
        self._request_id = 0
        self._alive = True
        host_widget.destroyed.connect(self._on_host_destroyed)

    def _on_host_destroyed(self, *_):
        self._alive = False

    def cancel_pending(self):
        """پاسخِ درخواست‌های قبلیِ در حال اجرا را نادیده می‌گیرد."""
        self._request_id += 1

    def run(self, fn, on_success, on_error=None, busy_cursor: bool = False) -> int:
        self._request_id += 1
        req_id = self._request_id
        worker = FunctionWorker(fn)

        def _done(result):
            if not self._alive or req_id != self._request_id or not _is_valid(self._host):
                return
            on_success(result)

        def _err(message):
            if not self._alive or req_id != self._request_id or not _is_valid(self._host):
                return
            if on_error is not None:
                on_error(message)

        worker.finished.connect(_done)
        worker.failed.connect(_err)
        worker.start()
        return req_id


def run_excel_export(parent_widget, export_fn, success_message: str,
                     error_prefix: str = "خطا در ایجاد فایل اکسل"):
    """تولید فایل اکسل: در حالت پنجره‌ی نمایان در ترد پس‌زمینه (بدون قفل شدن UI)،
    و در محیط تست/بدون پنجره به‌صورت هم‌زمان."""
    if not _is_valid(parent_widget) or not parent_widget.isVisible():
        try:
            export_fn()
            QMessageBox.information(parent_widget, "موفق", success_message)
        except Exception as exc:
            QMessageBox.critical(parent_widget, "خطا", f"{error_prefix}:\n{exc}")
        return

    QApplication.setOverrideCursor(Qt.WaitCursor)
    worker = FunctionWorker(export_fn)

    def _ok(_):
        while QApplication.overrideCursor() is not None:
            QApplication.restoreOverrideCursor()
        if _is_valid(parent_widget):
            QMessageBox.information(parent_widget, "موفق", success_message)

    def _fail(msg):
        while QApplication.overrideCursor() is not None:
            QApplication.restoreOverrideCursor()
        if _is_valid(parent_widget):
            QMessageBox.critical(parent_widget, "خطا", f"{error_prefix}:\n{msg}")

    worker.finished.connect(_ok)
    worker.failed.connect(_fail)
    worker.start()
