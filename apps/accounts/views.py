import json

from django.contrib import messages
from django.contrib.auth import authenticate, login, logout, update_session_auth_hash
from django.contrib.auth.decorators import login_required
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from apps.core.models import SystemActionLog
from apps.core.services import log_action

from .decorators import role_required
from .models import Department, User


def login_view(request):
    if request.user.is_authenticated:
        return redirect('core:dashboard')

    if request.method == 'POST':
        username = request.POST.get('username', '').strip()
        password = request.POST.get('password', '')
        user = authenticate(request, username=username, password=password)
        if user is not None:
            if not user.is_active:
                messages.error(request, 'Your account has been deactivated. Contact Super Admin.')
            else:
                login(request, user)
                log_action(
                    module=SystemActionLog.Module.AUTH,
                    action='login',
                    description=f'{user.full_name} ({user.get_role_display()}) signed in.',
                    user=user,
                    record_id=user.id,
                    record_ref=user.username,
                )
                return redirect(request.POST.get('next') or 'core:dashboard')
        else:
            messages.error(request, 'Invalid username or password.')

    return render(request, 'accounts/login.html', {'next': request.GET.get('next', '')})


@require_POST
@login_required
def logout_view(request):
    user = request.user
    log_action(
        module=SystemActionLog.Module.AUTH,
        action='logout',
        description=f'{user.full_name} signed out.',
        user=user,
        record_id=user.id,
        record_ref=user.username,
    )
    logout(request)
    messages.success(request, 'You have been signed out.')
    return redirect('accounts:login')


@login_required
def profile_view(request):
    user = request.user
    if request.method == 'POST':
        action = request.POST.get('action', 'update_profile')
        if action == 'update_profile':
            user.first_name = request.POST.get('first_name', '').strip()
            user.middle_name = request.POST.get('middle_name', '').strip()
            user.last_name = request.POST.get('last_name', '').strip()
            user.email = request.POST.get('email', '').strip()
            user.phone = request.POST.get('phone', '').strip()
            user.save(update_fields=['first_name', 'middle_name', 'last_name', 'email', 'phone', 'updated_at'])
            messages.success(request, 'Profile updated successfully.')
            return redirect('accounts:profile')

        if action == 'change_password':
            current_pw = request.POST.get('current_password', '')
            new_pw = request.POST.get('new_password', '')
            confirm_pw = request.POST.get('confirm_password', '')
            if not user.check_password(current_pw):
                messages.error(request, 'Current password is incorrect.')
            elif new_pw != confirm_pw:
                messages.error(request, 'New passwords do not match.')
            else:
                try:
                    validate_password(new_pw, user=user)
                    user.set_password(new_pw)
                    user.save(update_fields=['password', 'updated_at'])
                    update_session_auth_hash(request, user)
                    log_action(
                        module=SystemActionLog.Module.USER,
                        action='password_change',
                        description=f'{user.username} changed their password.',
                        user=user,
                        record_id=user.id,
                        record_ref=user.username,
                    )
                    messages.success(request, 'Password updated successfully.')
                except ValidationError as exc:
                    messages.error(request, ' '.join(exc.messages))
            return redirect('accounts:profile')

    return render(request, 'accounts/profile.html', {'profile_user': user})


@role_required(User.Role.SUPER_ADMIN)
def user_list_view(request):
    users = User.objects.select_related('department').all()
    departments = Department.objects.filter(is_active=True)
    return render(
        request,
        'accounts/user_list.html',
        {
            'users': users,
            'departments': departments,
            'roles': User.Role.choices,
            'active_count': users.filter(is_active=True).count(),
            'inactive_count': users.filter(is_active=False).count(),
        },
    )


@require_POST
@role_required(User.Role.SUPER_ADMIN)
def user_create_api(request):
    try:
        data = json.loads(request.body)
        username = data.get('username', '').strip()
        email = data.get('email', '').strip()
        password = data.get('password', '')
        role = data.get('role', User.Role.INVENTORY)
        dept_id = data.get('department_id') or None

        if not username or not password:
            return JsonResponse({'success': False, 'message': 'Username and password are required.'}, status=400)
        if User.objects.filter(username__iexact=username).exists():
            return JsonResponse({'success': False, 'message': 'Username already exists.'}, status=400)
        if email and User.objects.filter(email__iexact=email).exists():
            return JsonResponse({'success': False, 'message': 'Email already exists.'}, status=400)
        if role not in dict(User.Role.choices):
            return JsonResponse({'success': False, 'message': 'Invalid role selected.'}, status=400)

        validate_password(password)
        department = Department.objects.filter(id=dept_id).first() if dept_id else None

        new_user = User.objects.create_user(
            username=username,
            email=email,
            password=password,
            first_name=data.get('first_name', '').strip(),
            middle_name=data.get('middle_name', '').strip(),
            last_name=data.get('last_name', '').strip(),
            phone=data.get('phone', '').strip(),
            role=role,
            department=department,
        )
        log_action(
            module=SystemActionLog.Module.USER,
            action='create_user',
            description=f'Created user {new_user.username} with role {new_user.get_role_display()}.',
            user=request.user,
            record_id=new_user.id,
            record_ref=new_user.username,
            new_status='active',
        )
        return JsonResponse({'success': True, 'message': f'User {new_user.username} created.'})
    except ValidationError as exc:
        return JsonResponse({'success': False, 'message': ' '.join(exc.messages)}, status=400)
    except Exception as exc:
        return JsonResponse({'success': False, 'message': str(exc)}, status=400)


@require_POST
@role_required(User.Role.SUPER_ADMIN)
def user_update_api(request, user_id):
    target = get_object_or_404(User, id=user_id)
    try:
        data = json.loads(request.body)
        role = data.get('role', target.role)
        if role not in dict(User.Role.choices):
            return JsonResponse({'success': False, 'message': 'Invalid role.'}, status=400)

        dept_id = data.get('department_id') or None
        target.first_name = data.get('first_name', target.first_name).strip()
        target.middle_name = data.get('middle_name', target.middle_name).strip()
        target.last_name = data.get('last_name', target.last_name).strip()
        target.email = data.get('email', target.email).strip()
        target.phone = data.get('phone', target.phone).strip()
        target.role = role
        target.department = Department.objects.filter(id=dept_id).first() if dept_id else None

        new_password = data.get('new_password', '').strip()
        if new_password:
            validate_password(new_password, user=target)
            target.set_password(new_password)

        target.save()
        log_action(
            module=SystemActionLog.Module.USER,
            action='update_user',
            description=f'Updated user {target.username} (Role: {target.get_role_display()}).',
            user=request.user,
            record_id=target.id,
            record_ref=target.username,
        )
        return JsonResponse({'success': True, 'message': f'Updated {target.username}.'})
    except ValidationError as exc:
        return JsonResponse({'success': False, 'message': ' '.join(exc.messages)}, status=400)
    except Exception as exc:
        return JsonResponse({'success': False, 'message': str(exc)}, status=400)


@require_POST
@role_required(User.Role.SUPER_ADMIN)
def user_toggle_status_api(request, user_id):
    target = get_object_or_404(User, id=user_id)
    if target.id == request.user.id:
        return JsonResponse({'success': False, 'message': 'You cannot deactivate your own account.'}, status=400)

    prev = 'active' if target.is_active else 'inactive'
    target.is_active = not target.is_active
    target.save(update_fields=['is_active', 'updated_at'])
    curr = 'active' if target.is_active else 'inactive'

    log_action(
        module=SystemActionLog.Module.USER,
        action='toggle_user_status',
        description=f'Changed user {target.username} status from {prev} to {curr}.',
        user=request.user,
        record_id=target.id,
        record_ref=target.username,
        previous_status=prev,
        new_status=curr,
    )
    return JsonResponse({
        'success': True,
        'is_active': target.is_active,
        'message': f'User {target.username} is now {curr}.',
    })
