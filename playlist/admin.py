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


class SuperuserOnlyAdminMixin:
    """최고 관리자(is_superuser=True)만 Django Admin에서 조회/편집할 수 있도록 제한합니다."""

    def _is_super(self, request):
        return bool(request.user and request.user.is_active and request.user.is_superuser)

    def has_module_permission(self, request):
        return self._is_super(request)

    def has_view_permission(self, request, obj=None):
        return self._is_super(request)

    def has_add_permission(self, request):
        return self._is_super(request)

    def has_change_permission(self, request, obj=None):
        return self._is_super(request)

    def has_delete_permission(self, request, obj=None):
        return self._is_super(request)


class UserProfileInline(admin.StackedInline):
    model = UserProfile
    can_delete = False
    max_num = 1
    extra = 1
    verbose_name = '악보 열람 권한'
    verbose_name_plural = '악보 열람 권한'
    fields = ('is_sheet_approved',)


try:
    admin.site.unregister(User)
except admin.sites.NotRegistered:
    pass


@admin.register(User)
class CustomUserAdmin(SuperuserOnlyAdminMixin, BaseUserAdmin):
    inlines = [UserProfileInline]
    list_display = ('username', 'email', 'is_superuser', 'is_staff', 'is_sheet_approved_display', 'is_active')
    list_filter = ('is_superuser', 'is_staff', 'is_active', 'profile__is_sheet_approved')
    list_editable = ('is_staff',)
    actions = ('approve_sheet_access', 'revoke_sheet_access')

    def get_queryset(self, request):
        return super().get_queryset(request).select_related('profile')

    def get_inline_instances(self, request, obj=None):
        # 사용자 생성(Add) 화면에서는 시그널(ensure_user_profile)과의 UNIQUE 충돌 방지를 위해 인라인을 숨김
        if not obj:
            return []
        return super().get_inline_instances(request, obj)

    def save_formset(self, request, form, formset, change):
        if formset.model is UserProfile:
            instances = formset.save(commit=False)
            for instance in instances:
                UserProfile.objects.update_or_create(
                    user=instance.user,
                    defaults={'is_sheet_approved': instance.is_sheet_approved},
                )
            formset.save_m2m()
            return
        super().save_formset(request, form, formset, change)

    @admin.display(boolean=True, ordering='profile__is_sheet_approved', description='악보 열람 승인')
    def is_sheet_approved_display(self, obj):
        if obj.is_superuser or obj.is_staff:
            return True
        profile = getattr(obj, 'profile', None)
        return bool(getattr(profile, 'is_sheet_approved', False))

    @admin.action(description='선택한 사용자의 악보 열람 승인')
    def approve_sheet_access(self, request, queryset):
        for user in queryset:
            UserProfile.objects.update_or_create(
                user=user,
                defaults={'is_sheet_approved': True},
            )
        self.message_user(request, f'{queryset.count()}명의 악보 열람 권한을 승인했습니다.')

    @admin.action(description='선택한 사용자의 악보 열람 승인 해제')
    def revoke_sheet_access(self, request, queryset):
        for user in queryset:
            UserProfile.objects.update_or_create(
                user=user,
                defaults={'is_sheet_approved': False},
            )
        self.message_user(request, f'{queryset.count()}명의 악보 열람 권한을 해제했습니다.')


@admin.register(UserProfile)
class UserProfileAdmin(SuperuserOnlyAdminMixin, admin.ModelAdmin):
    list_display = ('user', 'is_sheet_approved')
    list_editable = ('is_sheet_approved',)
    list_filter = ('is_sheet_approved',)
    search_fields = ('user__username', 'user__email')


@admin.register(SongRequest)
class SongRequestAdmin(SuperuserOnlyAdminMixin, admin.ModelAdmin):
    list_display = ('song_title', 'song', 'requester', 'message', 'status', 'created_at')
    list_filter = ('status', 'created_at')
    search_fields = ('song_title', 'requester', 'message', 'song__title', 'song__artist')
    list_editable = ('status',)
    ordering = ('-created_at', '-id')


@admin.register(OverlaySetting)
class OverlaySettingAdmin(SuperuserOnlyAdminMixin, admin.ModelAdmin):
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

    def has_add_permission(self, request):
        return super().has_add_permission(request) and not self.model.objects.exists()


@admin.register(SiteSetting)
class SiteSettingAdmin(SuperuserOnlyAdminMixin, admin.ModelAdmin):
    list_display = (
        'site_name',
        'chzzk_channel_id',
        'auto_detect_live',
        'manual_live_override',
        'auto_approve_requests',
        'updated_at',
    )

    def has_add_permission(self, request):
        return super().has_add_permission(request) and not self.model.objects.exists()
