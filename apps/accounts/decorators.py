from functools import wraps
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.http import JsonResponse


def role_required(*allowed_roles):
    """Strict RBAC decorator enforcing authentication and explicit role allow-list."""
    def decorator(view_func):
        @login_required
        @wraps(view_func)
        def wrapper(request, *args, **kwargs):
            user = request.user
            if not user.is_active:
                raise PermissionDenied("Your account is inactive.")
            if user.role in allowed_roles or user.is_superuser:
                return view_func(request, *args, **kwargs)
            if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
                return JsonResponse(
                    {'success': False, 'message': 'Permission denied for your role.'},
                    status=403,
                )
            raise PermissionDenied("You do not have permission to access this resource.")
        return wrapper
    return decorator
