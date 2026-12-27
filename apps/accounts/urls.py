from django.urls import path

from . import views

app_name = 'accounts'

urlpatterns = [
    path('login/', views.login_view, name='login'),
    path('logout/', views.logout_view, name='logout'),
    path('profile/', views.profile_view, name='profile'),
    path('users/', views.user_list_view, name='user_list'),
    path('users/create/', views.user_create_api, name='user_create'),
    path('users/<int:user_id>/update/', views.user_update_api, name='user_update'),
    path('users/<int:user_id>/toggle/', views.user_toggle_status_api, name='user_toggle'),
]
