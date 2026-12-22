from django.contrib.auth import views as auth_views
from django.urls import path

from . import views

app_name = 'playlist'

urlpatterns = [
    # Auth (Login / POST Logout only — no public signup)
    path(
        'login/',
        auth_views.LoginView.as_view(
            template_name='playlist/login.html',
            redirect_authenticated_user=True,
        ),
        name='login',
    ),
    path('logout/', auth_views.LogoutView.as_view(), name='logout'),

    # Public read-only pages
    path('', views.song_list, name='song_list'),
    path('song/<int:pk>/', views.song_detail, name='song_detail'),

    # Admin-only CRUD & bulk actions
    path('song/new/', views.song_create, name='song_create'),
    path('song/<int:pk>/edit/', views.song_edit, name='song_edit'),
    path('song/<int:pk>/delete/', views.song_delete, name='song_delete'),
    path('songs/bulk-update/', views.bulk_update_songs, name='bulk_update_songs'),

    # Admin-only AJAX & sheet management endpoints
    path('song/<int:pk>/toggle-setlist/', views.toggle_setlist, name='toggle_setlist'),
    path('song/<int:pk>/quick-status/', views.quick_status, name='quick_status'),
    path('song/<int:pk>/scan-sheet/', views.scan_song_sheet_view, name='scan_song_sheet'),
    path('songs/bulk-scan/', views.bulk_scan_songs, name='bulk_scan_songs'),
    path('song/<int:pk>/sheets/upload/', views.sheet_upload, name='sheet_upload'),
    path('song/<int:pk>/sheets/bulk-delete/', views.sheet_bulk_delete, name='sheet_bulk_delete'),
    path('sheet/<int:sheet_id>/update/', views.sheet_update, name='sheet_update'),
    path('sheet/<int:sheet_id>/delete/', views.sheet_delete, name='sheet_delete'),
]
