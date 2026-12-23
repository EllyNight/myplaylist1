from django.contrib import admin
from django.contrib.auth import get_user_model
from django.contrib.auth.admin import UserAdmin as BaseUserAdmin

from .models import OverlaySetting, SheetMusic, SiteSetting, Song, SongRequest, UserProfile

User = get_user_model()


class SheetMusicInline(admin.TabularInline):
    model = SheetMusic
    extra = 1
    fields = ('order', 'label', 'file', 'uploaded_at')
    readonly_fields = ('uploaded_at',)
    ordering = ('order', 'uploaded_at')


@admin.register(Song)
class SongAdmin(admin.ModelAdmin):
    list_display = (
        'number',
        'title',
        'artist',
        'category',
        'genre',
        'status',
        'song_key',
        'bpm',
        'is_setlist',
        'is_ai_scanned',
        'sheet_count',
        'updated_at',
    )
    list_display_links = ('title',)
    list_filter = ('category', 'genre', 'status', 'is_setlist', 'is_ai_scanned')
    search_fields = ('title', 'artist', 'song_key', 'memo')
    list_editable = ('category', 'genre', 'status', 'is_setlist', 'is_ai_scanned')
    ordering = ('number', 'title')
    inlines = [SheetMusicInline]

    @admin.display(description='악보 수')
    def sheet_count(self, obj):
        return obj.sheets.count()


@admin.register(SheetMusic)
class SheetMusicAdmin(admin.ModelAdmin):
    list_display = ('song', 'label', 'order', 'file', 'uploaded_at')
    list_filter = ('uploaded_at',)
    search_fields = ('song__title', 'song__artist', 'label')
    ordering = ('song__number', 'order', 'uploaded_at')


class UserProfileInline(admin.StackedInline):
    model = UserProfile
    can_delete = False
    verbose_name = '악보 열람 권한'
    verbose_name_plural = '악보 열람 권한'
    fields = ('is_sheet_approved',)


try:
    admin.site.unregister(User)
except admin.sites.NotRegistered:
    pass


@admin.register(User)
class CustomUserAdmin(BaseUserAdmin):
    inlines = [UserProfileInline]
    list_display = (*BaseUserAdmin.list_display, 'is_sheet_approved_display')

    @admin.display(boolean=True, description='악보 열람 승인')
    def is_sheet_approved_display(self, obj):
        if obj.is_superuser or obj.is_staff:
            return True
        profile = getattr(obj, 'profile', None)
        return bool(profile and profile.is_sheet_approved)


@admin.register(UserProfile)
class UserProfileAdmin(admin.ModelAdmin):
    list_display = ('user', 'is_sheet_approved')
    list_editable = ('is_sheet_approved',)
    list_filter = ('is_sheet_approved',)
    search_fields = ('user__username', 'user__email')


@admin.register(SongRequest)
class SongRequestAdmin(admin.ModelAdmin):
    list_display = ('song_title', 'song', 'requester', 'message', 'status', 'created_at')
    list_filter = ('status', 'created_at')
    search_fields = ('song_title', 'requester', 'message', 'song__title', 'song__artist')
    list_editable = ('status',)
    ordering = ('-created_at', '-id')


@admin.register(OverlaySetting)
class OverlaySettingAdmin(admin.ModelAdmin):
    list_display = (
        'position',
        'margin_x',
        'margin_y',
        'accent_color',
        'text_color',
        'bg_color',
        'bg_opacity',
        'font_size',
        'max_items',
    )


@admin.register(SiteSetting)
class SiteSettingAdmin(admin.ModelAdmin):
    list_display = (
        'site_name',
        'chzzk_channel_id',
        'auto_detect_live',
        'manual_live_override',
        'auto_approve_requests',
        'updated_at',
    )
