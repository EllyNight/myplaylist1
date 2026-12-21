from django.urls import path

from . import views

app_name = 'playlist'

urlpatterns = [
    path('', views.song_list, name='song_list'),
    path('song/new/', views.song_create, name='song_create'),
    path('song/<int:pk>/', views.song_detail, name='song_detail'),
    path('song/<int:pk>/edit/', views.song_edit, name='song_edit'),
    path('song/<int:pk>/delete/', views.song_delete, name='song_delete'),
    path('song/<int:pk>/toggle-setlist/', views.toggle_setlist, name='toggle_setlist'),
    path('song/<int:pk>/quick-status/', views.quick_status, name='quick_status'),
    path('song/<int:pk>/sheets/upload/', views.sheet_upload, name='sheet_upload'),
    path('sheet/<int:sheet_id>/update/', views.sheet_update, name='sheet_update'),
    path('sheet/<int:sheet_id>/delete/', views.sheet_delete, name='sheet_delete'),
]
