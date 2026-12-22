from django.contrib import admin

from .models import SheetMusic, Song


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
