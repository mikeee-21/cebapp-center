from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from django.urls import include, path

urlpatterns = [
    path('django-admin/', admin.site.urls),
    path('', include('apps.core.urls')),
    path('auth/', include('apps.accounts.urls')),
    path('inventory/', include('apps.inventory.urls')),
    path('requisitions/', include('apps.requisitions.urls')),
    path('purchasing/', include('apps.purchasing.urls')),
    path('receiving/', include('apps.receiving.urls')),
]

handler403 = 'apps.core.views.permission_denied_view'

if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
