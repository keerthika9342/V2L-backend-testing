import mimetypes
from pathlib import Path, PurePosixPath

from django.contrib import admin
from django.urls import path, include
from django.conf import settings
from django.http import FileResponse, Http404
from django.urls import re_path


PUBLIC_MEDIA_PREFIXES = (
    'event_banners/',
    'tournament_banners/',
    'tournament_series_banners/',
    'team_players/',
    'team_logos/',
    'org_logos/',
    'org_post_images/',
    'esevai/service_images/',
    'esevai/payment_qr/',
    'esevai/application_steps/',
)


def serve_public_media(request, path):
    parts = PurePosixPath(path).parts
    if (
        not parts
        or '\\' in path
        or any(part in ('.', '..') for part in parts)
        or not path.startswith(PUBLIC_MEDIA_PREFIXES)
    ):
        raise Http404

    media_root = Path(settings.MEDIA_ROOT).resolve()
    file_path = media_root.joinpath(*parts).resolve()
    try:
        file_path.relative_to(media_root)
    except ValueError:
        raise Http404
    if not file_path.is_file():
        raise Http404

    content_type = mimetypes.guess_type(file_path.name)[0] or 'application/octet-stream'
    return FileResponse(file_path.open('rb'), content_type=content_type)

urlpatterns = [
    path('admin/', admin.site.urls),
    path('api/auth/', include('accounts.urls')),
    path('api/geo/', include('geo.urls')),
    path('api/referrals/', include('referrals.urls')),
    path('api/services/', include('services.urls')),
    path('api/tickets/', include('tickets.urls')),
    path('api/notifications/', include('notifications.urls')),
    path('api/hierarchy/', include('hierarchy.urls')),
    path('api/work/', include('work_org.urls')),
    path('api/chat/', include('skill_chat.urls')),
    path('api/events/', include('events.urls')),
    path('api/esevai/', include('esevai.urls')),
]

if settings.MEDIA_URL.startswith('/') and settings.MEDIA_URL.endswith('/'):
    media_route = settings.MEDIA_URL.lstrip('/')
    urlpatterns.append(
        re_path(rf'^{media_route}(?P<path>.*)$', serve_public_media)
    )