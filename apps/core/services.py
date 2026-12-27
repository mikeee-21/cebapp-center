from django.contrib.auth import get_user_model
from django.utils import timezone

from .models import Notification, SystemActionLog

User = get_user_model()


def log_action(
    *,
    module,
    action,
    description,
    user=None,
    record_id=None,
    record_ref='',
    previous_status='',
    new_status='',
):
    return SystemActionLog.objects.create(
        module=module,
        action=action,
        description=description,
        user=user,
        record_id=record_id,
        record_ref=record_ref or '',
        previous_status=previous_status or '',
        new_status=new_status or '',
    )


def notify_role(
    *,
    role,
    module,
    message,
    level=Notification.Level.INFO,
    record_ref='',
    link_url='',
):
    users = User.objects.filter(role=role, is_active=True)
    notifications = [
        Notification(
            module=module,
            record_ref=record_ref or '',
            link_url=link_url or '',
            message=message,
            level=level,
            recipient=u,
            recipient_role=role,
        )
        for u in users
    ]
    if notifications:
        Notification.objects.bulk_create(notifications)


def generate_code(prefix, model_cls, field_name='code'):
    today = timezone.localdate().strftime('%Y%m%d')
    full_prefix = f"{prefix}-{today}-"
    last = (
        model_cls.objects.filter(**{f"{field_name}__startswith": full_prefix})
        .order_by(f"-{field_name}")
        .values_list(field_name, flat=True)
        .first()
    )
    seq = 1
    if last:
        try:
            seq = int(last.split('-')[-1]) + 1
        except (ValueError, IndexError):
            seq = model_cls.objects.filter(**{f"{field_name}__startswith": full_prefix}).count() + 1
    return f"{full_prefix}{seq:04d}"
