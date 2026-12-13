"""قواعد کنترل دسترسی و مالکیت گزارش‌ها.

قانون پایه:
  • مدیر سیستم (role == 'Administrator') مجاز به ویرایش و حذف گزارش‌های همه‌ی کاربران است.
  • سایر کاربران (کارشناسان) فقط و فقط مجاز به ویرایش و حذف گزارش‌های ثبت‌شده توسط خودشان هستند.
"""

PERM_DENIED_MSG = "شما فقط مجاز به ویرایش یا حذف گزارش‌های ثبت‌شده توسط خودتان هستید."


def is_admin(user) -> bool:
    """آیا کاربر دارای نقش مدیر سیستم (Administrator) است؟"""
    return bool(user is not None and getattr(user, "role", None) == "Administrator")


def extract_owner_id(target):
    """شناسه‌ی کارشناسِ صاحب رکورد را از انواع مدل‌های گزارش استخراج می‌کند."""
    if target is None:
        return None
    if isinstance(target, int):
        return target
    if hasattr(target, "technician_id"):
        return target.technician_id
    rec = getattr(target, "record", None)
    if rec is not None and hasattr(rec, "technician_id"):
        return rec.technician_id
    return None


def can_modify(actor, target, admin_context: bool = False) -> bool:
    """بررسی اجازه‌ی ویرایش/حذف یک گزارش یا ردیف توسط کاربر جاری (actor).

    • اگر actor مشخص باشد:
        - نقش Administrator -> همیشه مجاز (True)
        - سایر نقش‌ها -> فقط اگر owner_id با actor.id برابر باشد (حتی اگر admin_context=True باشد)
    • اگر actor مشخص نباشد (مثلاً فراخوانی مستقیم در تست‌های قدیمی بدون کاربر):
        - فقط در صورتی مجاز است که admin_context=True باشد.
    """
    if actor is not None:
        if is_admin(actor):
            return True
        owner_id = extract_owner_id(target)
        actor_id = getattr(actor, "id", None)
        return actor_id is not None and owner_id is not None and actor_id == owner_id
    return bool(admin_context)
