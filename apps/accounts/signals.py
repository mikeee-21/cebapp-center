from django.contrib.auth.signals import user_logged_in, user_logged_out
from django.dispatch import receiver
from django.utils import timezone

from .models import UserSession


def _get_client_ip(request):
    if not request:
        return None
    xff = request.META.get('HTTP_X_FORWARDED_FOR')
    if xff:
        return xff.split(',')[0].strip()
    return request.META.get('REMOTE_ADDR')


@receiver(user_logged_in)
def log_user_login(sender, request, user, **kwargs):
    UserSession.objects.create(
        user=user,
        session_key=getattr(request.session, 'session_key', '') or '',
        ip_address=_get_client_ip(request),
        status=UserSession.Status.ACTIVE,
    )


@receiver(user_logged_out)
def log_user_logout(sender, request, user, **kwargs):
    if user and user.is_authenticated:
        UserSession.objects.filter(
            user=user,
            status=UserSession.Status.ACTIVE,
        ).update(
            logout_time=timezone.now(),
            status=UserSession.Status.ENDED,
        )
