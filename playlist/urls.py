from django.contrib.auth import views as auth_views
from django.urls import path

from . import views

app_name = 'playlist'

urlpatterns = [
    # Auth (Login / POST Logout only — no public signup)
    path('login/', views.PlaylistLoginView.as_view(), name='login'),
    path('logout/', auth_views.LogoutView.as_view(), name='logout'),

    # Lightweight healthcheck (DB SELECT 1 only, for Docker/load balancer probes)
    path('healthz/', views.healthz, name='healthz'),

    # Public read-only pages
    path('', views.song_list, name='song_list'),
    path('song/<int:pk>/', views.song_detail, name='song_detail'),

    # Protected sheet file streaming (404 when unauthorized)
    path('sheets/<int:sheet_id>/file/', views.sheet_file, name='sheet_file'),

    # Stream song request JSON APIs
    path('api/songs/search/', views.api_songs_search, name='api_songs_search'),
    path('api/songs/random/', views.api_songs_random, name='api_songs_random'),
    path('api/requests/reorder/', views.api_requests_reorder, name='api_requests_reorder'),
    path('api/requests/poll/', views.api_requests_poll, name='api_requests_poll'),
    path('api/requests/recent/reset/', views.api_requests_recent_reset, name='api_requests_recent_reset'),
    path('api/requests/queue/', views.api_requests_queue, name='api_requests_queue'),
    path('api/requests/add/', views.api_requests_add, name='api_requests_add'),
    path('api/requests/public-add/', views.api_requests_public_add, name='api_requests_public_add'),
    path('api/requests/<int:req_id>/status/', views.api_request_status, name='api_request_status'),
    path('api/overlay/settings/', views.api_overlay_settings, name='api_overlay_settings'),
    path('api/stream-settings/', views.api_stream_settings, name='api_stream_settings'),
    path('api/site-settings/', views.api_site_settings, name='api_site_settings'),

    # Stream request queue dashboard & OBS transparent overlay
    path('requests/manage/', views.request_manage, name='request_manage'),
    path('overlay/requests/', views.request_overlay, name='request_overlay'),

    # Admin-only CRUD & bulk actions
    path('song/new/', views.song_create, name='song_create'),
    path('song/<int:pk>/edit/', views.song_edit, name='song_edit'),
    path('song/<int:pk>/delete/', views.song_delete, name='song_delete'),
    path('songs/bulk-update/', views.bulk_update_songs, name='bulk_update_songs'),

    # Admin-only AJAX, AI scan & sheet management endpoints
    path('song/<int:pk>/toggle-setlist/', views.toggle_setlist, name='toggle_setlist'),
    path('song/<int:pk>/quick-status/', views.quick_status, name='quick_status'),
    path('song/<int:pk>/scan-sheet/', views.scan_song_sheet_view, name='scan_song_sheet'),
    path('songs/bulk-scan/', views.bulk_scan_songs, name='bulk_scan_songs'),
    path('song/<int:pk>/sheets/upload/', views.sheet_upload, name='sheet_upload'),
    path('song/<int:pk>/sheets/bulk-delete/', views.sheet_bulk_delete, name='sheet_bulk_delete'),
    path('sheet/<int:sheet_id>/update/', views.sheet_update, name='sheet_update'),
    path('sheet/<int:sheet_id>/delete/', views.sheet_delete, name='sheet_delete'),
]
