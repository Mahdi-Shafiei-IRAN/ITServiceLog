"""ویجت‌های کمکی مشترک."""
from PySide6.QtWidgets import (QWidget, QHBoxLayout, QVBoxLayout, QLineEdit,
                               QToolButton, QHeaderView)
from PySide6.QtGui import QIntValidator
from PySide6.QtCore import Qt, Signal, QTimer


def fast_populate_table(table, fill_fn):
    """جدول QTableWidget را بدون افت سرعت O(N^2) پر می‌کند (ظاهر نهایی کاملاً یکسان).

    در Qt وقتی QHeaderView.ResizeToContents روی جدولِ نمایان فعال باشد و جدول از قبل
    سطر داشته باشد، هر فراخوانی setItem باعث اندازه‌گیری مجدد تمام سطرهای قبلی آن
    ستون می‌شود. این تابع موقتاً نقاشی، سیگنال‌ها و ResizeToContents را متوقف و جدول
    را خالی می‌کند، سطرها را می‌چیند و در پایان حالت ستون‌ها را یک‌بار بازمی‌گرداند.
    """
    header = table.horizontalHeader()
    col_count = table.columnCount()
    saved_modes = [header.sectionResizeMode(i) for i in range(col_count)]
    was_updates = table.updatesEnabled()
    was_blocked = table.signalsBlocked()
    was_sorting = table.isSortingEnabled()

    table.setUpdatesEnabled(False)
    table.blockSignals(True)
    if was_sorting:
        table.setSortingEnabled(False)
    try:
        for i, mode in enumerate(saved_modes):
            if mode == QHeaderView.ResizeToContents:
                header.setSectionResizeMode(i, QHeaderView.Fixed)
        table.clearSelection()
        table.setRowCount(0)
        fill_fn()
    finally:
        for i, mode in enumerate(saved_modes):
            if mode == QHeaderView.ResizeToContents:
                header.setSectionResizeMode(i, mode)
        if was_sorting:
            table.setSortingEnabled(True)
        table.blockSignals(was_blocked)
        table.setUpdatesEnabled(was_updates)


def bind_debounced_search(line_edit: QLineEdit, callback, delay_ms: int = 150) -> QTimer:
    """فراخوانی فیلتر جستجو با تأخیر کوتاه هنگام تایپ کاربر (برای جلوگیری از بازسازی جدول با هر کلید).

    تغییرات برنامه‌نویسی (مثل setText یا clear) بلافاصله و بدون تأخیر اعمال می‌شوند.
    """
    timer = QTimer(line_edit)
    timer.setSingleShot(True)
    timer.timeout.connect(callback)
    state = {"user_edited": False}

    def _on_edited(*_):
        state["user_edited"] = True
        timer.start(delay_ms)

    def _on_changed(*_):
        if state["user_edited"]:
            state["user_edited"] = False
            return
        timer.stop()
        callback()

    line_edit.textEdited.connect(_on_edited)
    line_edit.textChanged.connect(_on_changed)
    return timer


class CountStepper(QWidget):
    """شمارنده‌ی تعداد با دو دکمه‌ی فلش بالا/پایین و یک فیلد عددی.

    جایگزین QSpinBox است تا:
      • با اسکرول ماوس تغییر نکند (فقط کلیک روی فلش‌ها یا تایپ).
      • ظاهر تمیز و هماهنگ با تم داشته باشد.
    سازگار با API لازم: value() / setValue() / setRange().
    """

    valueChanged = Signal(int)

    def __init__(self, minimum=0, maximum=999, parent=None):
        super().__init__(parent)
        self._min, self._max = minimum, maximum

        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        self.edit = QLineEdit("0")
        self.edit.setObjectName("StepperEdit")
        self.edit.setValidator(QIntValidator(minimum, maximum, self))
        self.edit.setAlignment(Qt.AlignCenter)
        self.edit.textChanged.connect(lambda *_: self.valueChanged.emit(self.value()))

        buttons = QVBoxLayout()
        buttons.setContentsMargins(0, 0, 0, 0)
        buttons.setSpacing(0)
        self.btn_up = QToolButton()
        self.btn_up.setObjectName("StepUp")
        self.btn_up.setText("▲")
        self.btn_down = QToolButton()
        self.btn_down.setObjectName("StepDown")
        self.btn_down.setText("▼")
        for b in (self.btn_up, self.btn_down):
            b.setCursor(Qt.PointingHandCursor)
            b.setFocusPolicy(Qt.NoFocus)
            b.setAutoRepeat(True)  # نگه‌داشتن دکمه، شمارش را ادامه می‌دهد
        self.btn_up.clicked.connect(lambda: self.setValue(self.value() + 1))
        self.btn_down.clicked.connect(lambda: self.setValue(self.value() - 1))
        buttons.addWidget(self.btn_up)
        buttons.addWidget(self.btn_down)

        layout.addWidget(self.edit, 1)
        layout.addLayout(buttons)

    def value(self) -> int:
        try:
            v = int(self.edit.text() or 0)
        except ValueError:
            return self._min
        return max(self._min, min(self._max, v))

    def setValue(self, v):
        v = max(self._min, min(self._max, int(v)))
        if str(v) != self.edit.text():
            self.edit.setText(str(v))

    def setRange(self, lo, hi):
        self._min, self._max = lo, hi
        self.edit.setValidator(QIntValidator(lo, hi, self))
