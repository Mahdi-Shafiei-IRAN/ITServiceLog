from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QLabel, QLineEdit,
                               QPushButton, QTableWidget, QTableWidgetItem, QHeaderView,
                               QComboBox, QMessageBox, QAbstractItemView, QCheckBox)
from PySide6.QtCore import Qt
from sqlalchemy.orm import Session
from database.connection import end_read_transaction
from database.models import Technician, ServiceRecord, DEPARTMENTS

class TechniciansPage(QWidget):
    def __init__(self, db_session: Session, current_technician=None, defer_initial_load: bool = False):
        super().__init__()
        self.db = db_session
        self.current_technician = current_technician
        self.techs = []          # لیست کارشناسان متناظر با ردیف‌های جدول
        self.editing_id = None   # شناسه کارشناسی که در حال ویرایش است (None = افزودن جدید)
        self.setup_ui()
        if not defer_initial_load:
            self.load_technicians()

    def setup_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 20, 20, 20)
        layout.setSpacing(14)

        title = QLabel("مدیریت کاربران IT")
        title.setObjectName("PageTitle")
        layout.addWidget(title)

        self.lbl_mode = QLabel("حالت: افزودن کارشناس جدید")
        self.lbl_mode.setObjectName("Muted")
        layout.addWidget(self.lbl_mode)

        # فرم ثبت / ویرایش کارشناس IT
        form_layout = QHBoxLayout()
        form_layout.setSpacing(8)
        self.txt_name = QLineEdit()
        self.txt_name.setPlaceholderText("نام و نام خانوادگی کارشناس...")

        self.txt_ext = QLineEdit()
        self.txt_ext.setPlaceholderText("داخلی...")

        self.txt_user = QLineEdit()
        self.txt_user.setPlaceholderText("نام کاربری (برای لاگین)...")

        self.txt_pass = QLineEdit()
        self.txt_pass.setPlaceholderText("رمز عبور...")

        self.cmb_role = QComboBox()
        self.cmb_role.addItems(["Technician", "Administrator"])

        # بخش کاری: تعیین می‌کند کاربر کدام صفحه‌ی ثبت روزانه را ببیند
        self.cmb_dept = QComboBox()
        for key, label in DEPARTMENTS:
            self.cmb_dept.addItem(label, key)
        self.cmb_dept.addItem("هر دو بخش", "BOTH")

        # اجازه‌ی ثبت در تبِ «کارهای شاخص من». مدیرها همیشه دارند (تیک قفل می‌شود)؛
        # _key_flag مقدارِ واقعیِ تیک را نگه می‌دارد تا با عوض کردن نقش گم نشود.
        self._key_flag = False
        self.chk_key_activities = QCheckBox("ثبت کارهای شاخص")
        self.chk_key_activities.toggled.connect(self._on_key_toggled)
        self.cmb_role.currentTextChanged.connect(self._sync_key_checkbox)
        self._sync_key_checkbox()

        btn_add = QPushButton("ثبت / ذخیره")
        btn_add.setCursor(Qt.PointingHandCursor)
        btn_add.clicked.connect(self.save_technician)

        btn_new = QPushButton("جدید")
        btn_new.setProperty("variant", "ghost")
        btn_new.setCursor(Qt.PointingHandCursor)
        btn_new.clicked.connect(self.clear_form)

        btn_delete = QPushButton("حذف")
        btn_delete.setProperty("variant", "danger")
        btn_delete.setCursor(Qt.PointingHandCursor)
        btn_delete.clicked.connect(self.delete_technician)

        form_layout.addWidget(self.txt_name)
        form_layout.addWidget(self.txt_ext)
        form_layout.addWidget(self.txt_user)
        form_layout.addWidget(self.txt_pass)
        form_layout.addWidget(self.cmb_role)
        form_layout.addWidget(self.cmb_dept)
        form_layout.addWidget(self.chk_key_activities)
        form_layout.addWidget(btn_add)
        form_layout.addWidget(btn_new)
        form_layout.addWidget(btn_delete)
        layout.addLayout(form_layout)

        # جدول نمایش کارشناسان
        self.table = QTableWidget()
        self.table.setColumnCount(7)
        self.table.setHorizontalHeaderLabels(
            ["شناسه", "نام", "داخلی", "نام کاربری", "نقش (Role)", "بخش", "کارهای شاخص"])
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setAlternatingRowColors(True)
        self.table.verticalHeader().setVisible(False)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.table.itemSelectionChanged.connect(self.on_row_selected)
        layout.addWidget(self.table)

    def load_technicians(self):
        self.techs = self.db.query(Technician).populate_existing().filter_by(is_active=True).all()
        end_read_transaction(self.db)
        self.table.setUpdatesEnabled(False)
        try:
            self.table.setRowCount(0)
            self.table.setRowCount(len(self.techs))

            for row, t in enumerate(self.techs):
                self.table.setItem(row, 0, QTableWidgetItem(str(t.id)))
                self.table.setItem(row, 1, QTableWidgetItem(t.full_name))
                self.table.setItem(row, 2, QTableWidgetItem(t.internal_extension or "-"))
                self.table.setItem(row, 3, QTableWidgetItem(t.username))
                self.table.setItem(row, 4, QTableWidgetItem("مدیر" if t.role == "Administrator" else "کارشناس"))
                dept_label = {"BOTH": "هر دو بخش"}.get(t.department) or dict(DEPARTMENTS).get(t.department, "واحد IT")
                self.table.setItem(row, 5, QTableWidgetItem(dept_label))
                if t.role == "Administrator":
                    key_label = "✓ (مدیر)"
                else:
                    key_label = "✓" if t.can_log_key_activities else "–"
                self.table.setItem(row, 6, QTableWidgetItem(key_label))
        finally:
            self.table.setUpdatesEnabled(True)

    def _on_key_toggled(self, checked):
        # تیکِ قفل‌شده‌ی مدیر، تیکِ واقعیِ کاربر را عوض نمی‌کند
        if self.chk_key_activities.isEnabled():
            self._key_flag = checked

    def _sync_key_checkbox(self, *_):
        """برای نقش مدیر تیک زده و قفل می‌شود؛ برای بقیه همان مقدار واقعی برمی‌گردد."""
        is_admin = self.cmb_role.currentText() == "Administrator"
        self.chk_key_activities.setEnabled(not is_admin)
        self.chk_key_activities.blockSignals(True)
        self.chk_key_activities.setChecked(True if is_admin else self._key_flag)
        self.chk_key_activities.blockSignals(False)
        self.chk_key_activities.setToolTip(
            "مدیرها همیشه به تبِ «کارهای شاخص من» دسترسی دارند." if is_admin else
            "این کاربر تبِ «کارهای شاخص من» را می‌بیند و در آن ثبت می‌کند "
            "(از ورود بعدی‌اش فعال می‌شود).")

    def _selected_row(self):
        sel = self.table.selectionModel().selectedRows()
        if sel:
            return sel[0].row()
        return self.table.currentRow()

    def on_row_selected(self):
        """با انتخاب یک ردیف، اطلاعات آن کارشناس در فرم برای ویرایش بارگذاری می‌شود."""
        row = self._selected_row()
        if row < 0 or row >= len(self.techs):
            return
        t = self.techs[row]
        self.editing_id = t.id
        self.txt_name.setText(t.full_name)
        self.txt_ext.setText(t.internal_extension or "")
        self.txt_user.setText(t.username)
        self.txt_pass.clear()
        self.txt_pass.setPlaceholderText("برای حفظ رمز فعلی خالی بگذارید...")
        self._key_flag = bool(t.can_log_key_activities)
        self.cmb_role.setCurrentText(t.role)
        idx = self.cmb_dept.findData(t.department or "IT")
        self.cmb_dept.setCurrentIndex(idx if idx >= 0 else 0)
        self._sync_key_checkbox()
        self.lbl_mode.setText(f"حالت: ویرایش کارشناس «{t.full_name}» (#{t.id})")

    def clear_form(self):
        """بازگشت به حالت افزودن کارشناس جدید."""
        self.editing_id = None
        self.txt_name.clear(); self.txt_ext.clear()
        self.txt_user.clear(); self.txt_pass.clear()
        self.txt_pass.setPlaceholderText("رمز عبور...")
        self._key_flag = False
        self.cmb_role.setCurrentIndex(0)
        self.cmb_dept.setCurrentIndex(0)
        self._sync_key_checkbox()
        # بدون سیگنال، تا on_row_selected فرم را دوباره از ردیفِ فعلی پر نکند
        self.table.blockSignals(True)
        self.table.clearSelection()
        self.table.setCurrentCell(-1, -1)
        self.table.blockSignals(False)
        self.lbl_mode.setText("حالت: افزودن کارشناس جدید")

    def save_technician(self):
        name = self.txt_name.text().strip()
        user = self.txt_user.text().strip()
        pwd = self.txt_pass.text().strip()
        role = self.cmb_role.currentText()
        dept = self.cmb_dept.currentData()
        ext = self.txt_ext.text().strip()
        key_access = self.chk_key_activities.isChecked()

        if not name or not user:
            return QMessageBox.warning(self, "خطا", "نام و نام کاربری الزامی است.")

        # جلوگیری از نام کاربری تکراری (به‌جز خودِ کارشناس در حال ویرایش)
        existing = self.db.query(Technician).filter_by(username=user).first()
        if existing and existing.id != self.editing_id:
            return QMessageBox.warning(self, "خطا", "این نام کاربری از قبل وجود دارد.")

        if self.editing_id:
            # --- ویرایش ---
            tech = self.db.get(Technician, self.editing_id, populate_existing=True)
            if not tech:
                return QMessageBox.warning(self, "خطا", "کارشناس یافت نشد.")
            name_changed = tech.full_name != name
            tech.full_name = name
            tech.internal_extension = ext
            tech.username = user
            tech.role = role
            tech.department = dept
            tech.can_log_key_activities = key_access
            if pwd:  # فقط اگر رمز جدید وارد شده باشد
                tech.password_hash = pwd

            # با تغییر نام، همه‌ی گزارش‌های قبلی همین شخص هم به نام جدید به‌روز می‌شوند
            # تا در جدول‌ها و نمودارها به‌عنوان فرد جدید نشان داده نشوند.
            if name_changed:
                self.db.query(ServiceRecord).filter_by(technician_id=tech.id).update(
                    {ServiceRecord.technician_name_snapshot: name},
                    synchronize_session=False)
            self.db.commit()
            QMessageBox.information(self, "موفق", "اطلاعات کارشناس با موفقیت به‌روزرسانی شد.")
        else:
            # --- افزودن جدید ---
            if not pwd:
                return QMessageBox.warning(self, "خطا", "برای کارشناس جدید، رمز عبور الزامی است.")
            new_tech = Technician(
                full_name=name,
                internal_extension=ext,
                username=user,
                password_hash=pwd,  # در سیستم‌های بزرگ‌تر باید هش شود
                role=role,
                department=dept,
                can_log_key_activities=key_access,
            )
            self.db.add(new_tech)
            self.db.commit()
            QMessageBox.information(self, "موفق", "کارشناس جدید با موفقیت ثبت شد.")

        self.clear_form()
        self.load_technicians()

    def delete_technician(self):
        row = self._selected_row()
        if row < 0 or row >= len(self.techs):
            return QMessageBox.information(self, "توجه", "لطفاً ابتدا یک کارشناس را از جدول انتخاب کنید.")
        tech = self.techs[row]

        # جلوگیری از حذف حساب خودِ کاربر جاری
        if self.current_technician and tech.id == self.current_technician.id:
            return QMessageBox.warning(self, "خطا", "نمی‌توانید حساب کاربری خودتان را حذف کنید.")

        # جلوگیری از حذف آخرین مدیر فعال
        if tech.role == "Administrator":
            admin_count = self.db.query(Technician).filter_by(role="Administrator", is_active=True).count()
            if admin_count <= 1:
                return QMessageBox.warning(self, "خطا", "حذف تنها مدیر سیستم مجاز نیست.")

        confirm = QMessageBox.question(
            self, "تأیید حذف",
            f"آیا از حذف کارشناس «{tech.full_name}» مطمئن هستید؟",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No
        )
        if confirm != QMessageBox.Yes:
            return

        # حذف نرم (غیرفعال‌سازی) تا گزارش‌های قبلی این کارشناس حفظ شوند
        tech.is_active = False
        self.db.commit()
        QMessageBox.information(self, "موفق", "کارشناس با موفقیت حذف شد.")
        self.clear_form()
        self.load_technicians()
