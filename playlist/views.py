from functools import wraps
import hmac
import ipaddress
import json
import os
import random
import re
import time

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import views as auth_views
from django.contrib.auth.decorators import login_required
from django.core.cache import cache
from django.db import connection, transaction
from django.db.models import Case, Count, F, IntegerField, Max, Q, Value, When
from django.db.models.functions import Coalesce
from django.db.utils import OperationalError, ProgrammingError
from django.http import FileResponse, Http404, JsonResponse
from django.middleware.csrf import CsrfViewMiddleware
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_POST

from .forms import SongForm, validate_uploaded_sheet
from .models import (
    ALLOWED_SHEET_EXTENSIONS,
    MAX_PG_INT32,
    OverlaySetting,
    SheetMusic,
    SiteSetting,
    Song,
    SongRequest,
)
from .services.chzzk import get_live_state, invalidate_chzzk_cache
from .services.sheet_scanner import SheetScanError, get_gemini_api_key, scan_song_sheet
from .utils import can_edit_playlist, can_manage_stream, can_view_sheets


_STREAM_KEY_PLACEHOLDERS = {
    '',
    '여기에_방송_API_키_입력',
    'replace-with-a-long-random-stream-api-key',
}


_SAFE_SHEET_MIME_MAP = {
    '.pdf': 'application/pdf',
    '.png': 'image/png',
    '.jpg': 'image/jpeg',
    '.jpeg': 'image/jpeg',
    '.webp': 'image/webp',
}


def _resolve_safe_media_path(field_file):
    """MEDIA_ROOT 내부의 실제 파일 경로만 반환하고 경로 탐색(Path Traversal)은 None을 반환합니다."""
    if not field_file:
        return None
    try:
        raw_path = field_file.path
    except NotImplementedError:
        return None
    if not raw_path:
        return None
    media_root = os.path.realpath(str(settings.MEDIA_ROOT))
    resolved = os.path.realpath(raw_path)
    try:
        if os.path.commonpath([media_root, resolved]) != media_root:
            return None
    except ValueError:
        return None
    if not os.path.isfile(resolved):
        return None
    return resolved


def _safe_next_url(request, fallback):
    """동일 호스트의 안전한 next 리다이렉트 URL만 허용합니다."""
    candidate = (request.POST.get('next') or request.GET.get('next') or '').strip()
    if candidate and url_has_allowed_host_and_scheme(
        url=candidate,
        allowed_hosts={request.get_host()},
        require_https=request.is_secure(),
    ):
        return candidate
    return fallback


def _is_valid_stream_api_key(request):
    configured_key = (
        getattr(settings, 'STREAM_API_KEY', '')
        or os.environ.get('STREAM_API_KEY')
        or ''
    ).strip()
    if configured_key in _STREAM_KEY_PLACEHOLDERS:
        return False
    provided_key = (request.headers.get('X-API-Key') or '').strip()
    if not provided_key:
        return False
    return hmac.compare_digest(provided_key, configured_key)


def _is_stream_api_authorized(request):
    if _is_valid_stream_api_key(request):
        return True
    if can_manage_stream(request.user):
        # @csrf_exempt 뷰에서도 세션 인증 호출 시 CSRF 토큰을 반드시 검증합니다.
        csrf_error = CsrfViewMiddleware(lambda r: None).process_view(request, lambda r: None, (), {})
        return csrf_error is None
    return False


def _is_ajax(request):
    return (
        request.headers.get('x-requested-with') == 'XMLHttpRequest'
        or 'application/json' in request.headers.get('accept', '')
    )


def stream_manager_required(view_func):
    """최고 관리자(is_superuser) 전용 페이지: 비로그인은 로그인 페이지로 이동, 권한 부족 시 403 반환."""
    @wraps(view_func)
    def _wrapped(request, *args, **kwargs):
        if not request.user.is_authenticated:
            if _is_ajax(request):
                return JsonResponse({'ok': False, 'error': '로그인이 필요합니다.'}, status=403)
            return login_required(view_func)(request, *args, **kwargs)
        if not can_manage_stream(request.user):
            return JsonResponse({'ok': False, 'error': '최고 관리자 권한이 필요합니다.'}, status=403) if _is_ajax(request) else render(
                request,
                'playlist/login.html',
                {'next': request.get_full_path(), 'permission_error': '최고 관리자 권한이 필요합니다.'},
                status=403,
            )
        return view_func(request, *args, **kwargs)

    return _wrapped


def stream_api_login_required(view_func):
    """최고 관리자(is_superuser) 전용 JSON API: 미인증/권한 부족 시 403 JSON 반환."""
    @wraps(view_func)
    def _wrapped(request, *args, **kwargs):
        if not request.user.is_authenticated:
            return JsonResponse({'ok': False, 'error': '로그인이 필요합니다.'}, status=403)
        if not can_manage_stream(request.user):
            return JsonResponse({'ok': False, 'error': '최고 관리자 권한이 필요합니다.'}, status=403)
        return view_func(request, *args, **kwargs)

    return _wrapped


def admin_login_required(view_func):
    """로그인하지 않았으면 로그인 페이지로 이동, 편집 권한이 없으면 403 반환."""
    @wraps(view_func)
    def _wrapped(request, *args, **kwargs):
        if not request.user.is_authenticated:
            return login_required(view_func)(request, *args, **kwargs)
        if not can_edit_playlist(request.user):
            return JsonResponse({'ok': False, 'error': '관리자 권한이 필요합니다.'}, status=403) if _is_ajax(request) else render(
                request,
                'playlist/login.html',
                {'next': request.get_full_path(), 'permission_error': '관리자 권한이 필요합니다.'},
                status=403,
            )
        return view_func(request, *args, **kwargs)

    return _wrapped


def ajax_or_login_required(view_func):
    """Return 403 JSON for unauthenticated/non-admin AJAX requests; redirect via @login_required otherwise."""
    @wraps(view_func)
    def _wrapped(request, *args, **kwargs):
        if not request.user.is_authenticated:
            if _is_ajax(request):
                return JsonResponse({'ok': False, 'error': '로그인이 필요합니다.'}, status=403)
            return login_required(view_func)(request, *args, **kwargs)
        if not can_edit_playlist(request.user):
            return JsonResponse({'ok': False, 'error': '관리자 권한이 필요합니다.'}, status=403)
        return view_func(request, *args, **kwargs)

    return _wrapped


def api_login_required(view_func):
    """Always return 403 JSON when unauthenticated or non-admin (for pure AJAX/Fetch endpoints)."""
    @wraps(view_func)
    def _wrapped(request, *args, **kwargs):
        if not request.user.is_authenticated:
            return JsonResponse({'ok': False, 'error': '로그인이 필요합니다.'}, status=403)
        if not can_edit_playlist(request.user):
            return JsonResponse({'ok': False, 'error': '관리자 권한이 필요합니다.'}, status=403)
        return view_func(request, *args, **kwargs)

    return _wrapped


def _save_uploaded_sheets(song, files, labels=None, fallback_label=''):
    """Save multiple uploaded sheet music files to a song and return (created, rejected)."""
    labels = labels or []
    max_order = song.sheets.aggregate(m=Max('order'))['m'] or 0
    created = []
    rejected = []

    for idx, uploaded_file in enumerate(files):
        is_valid, err_msg = validate_uploaded_sheet(uploaded_file)
        if not is_valid:
            rejected.append(f'{uploaded_file.name} ({err_msg})')
            continue

        raw_label = labels[idx].strip() if idx < len(labels) and labels[idx] else ''
        if not raw_label:
            if fallback_label and len(files) == 1:
                raw_label = fallback_label.strip()
            else:
                stem = os.path.splitext(os.path.basename(uploaded_file.name))[0].strip()
                raw_label = stem[:100] if stem else '기본 악보'

        max_order += 1
        sheet = SheetMusic.objects.create(
            song=song,
            label=raw_label[:100],
            file=uploaded_file,
            order=max_order,
        )
        created.append(sheet)

    if created:
        song.save(update_fields=['updated_at'])

    return created, rejected


def _serialize_sheet(sheet):
    return {
        'id': sheet.pk,
        'label': sheet.label,
        'order': sheet.order,
        'url': reverse('playlist:sheet_file', kwargs={'sheet_id': sheet.pk}),
        'filename': sheet.filename,
        'is_pdf': sheet.is_pdf(),
        'is_image': sheet.is_image(),
        'uploaded_at': sheet.uploaded_at.strftime('%Y-%m-%d %H:%M'),
    }


def _serialize_song_public(song):
    """외부 방송 검색 API용 곡 직렬화 (악보 관련 정보 절대 포함 금지)."""
    return {
        'id': song.pk,
        'title': song.title,
        'artist': song.artist,
        'key': song.song_key or '',
        'bpm': song.bpm,
        'genre': song.genre or '',
    }


def _serialize_song_request(req):
    return {
        'id': req.pk,
        'song_id': req.song_id,
        'queue_order': req.queue_order,
        'song_title': req.song.title if req.song else req.song_title,
        'artist': req.song.artist if req.song else '',
        'requester': req.requester,
        'message': req.message,
        'status': req.status,
        'status_display': req.get_status_display(),
        'created_at': timezone.localtime(req.created_at).strftime('%Y-%m-%d %H:%M:%S'),
    }


_SONG_NUMBER_QUERY_RE = re.compile(r'^#?\s*([0-9]+)\s*번?$')


def _parse_song_number_query(query):
    """순수 ASCII 숫자 또는 '#숫자' 검색어를 안전한 32비트 이하 정수로 파싱합니다."""
    text = (query or '').strip()
    match = _SONG_NUMBER_QUERY_RE.fullmatch(text)
    if not match:
        return None
    num = int(match.group(1))
    if 0 <= num <= MAX_PG_INT32:
        return num
    return None


def _build_song_search_q(query):
    """제목·아티스트 부분 일치에 곡 번호(Song.number) 정확 일치를 OR 결합합니다."""
    query_filter = Q(title__icontains=query) | Q(artist__icontains=query)
    parsed_number = _parse_song_number_query(query)
    if parsed_number is not None:
        query_filter |= Q(number=parsed_number)
    return query_filter, parsed_number


def _get_playlist_stats(include_sheets=False):
    stats = {
        'total': Song.objects.count(),
        'ready': Song.objects.filter(status=Song.Status.READY).count(),
        'setlist': Song.objects.filter(is_setlist=True).count(),
    }
    if include_sheets:
        stats['with_sheets'] = (
            Song.objects.annotate(sc=Count('sheets')).filter(sc__gt=0).count()
        )
    return stats


# ---------------------------------------------------------------------------
# Lightweight Healthcheck (DB connectivity only — no templates or external APIs)
# ---------------------------------------------------------------------------

@require_GET
def healthz(request):
    try:
        with connection.cursor() as cursor:
            cursor.execute('SELECT 1')
            cursor.fetchone()
    except (OperationalError, ProgrammingError):
        return JsonResponse({'status': 'error'}, status=503)
    return JsonResponse({'status': 'ok'}, status=200)


# ---------------------------------------------------------------------------
# Public Read-Only Views
# ---------------------------------------------------------------------------

def _filtered_songs(request, allow_sheets):
    songs = Song.objects.annotate(sheet_count=Count('sheets')) if allow_sheets else Song.objects.all()

    q = request.GET.get('q', '').strip()
    genre = request.GET.get('genre', '').strip().upper()
    if genre != 'UNSET' and genre not in Song.Genre.values:
        genre = 'ALL'
    parts = {part.strip() for part in request.GET.get('category', '').upper().split(',')}
    requested_parts = [part for part, _ in Song.PART_CHOICES if part in parts]
    category = ','.join(requested_parts) or 'ALL'
    status = request.GET.get('status', '').strip().upper()
    if status not in Song.Status.values:
        status = 'ALL'
    has_sheets = allow_sheets and (request.GET.get('has_sheets', '') == '1')
    setlist = request.GET.get('setlist', '') == '1'
    sort = request.GET.get('sort', '').strip().lower() or 'number'
    if sort not in ('number', 'title', 'artist', 'updated'):
        sort = 'number'

    has_active_filter = bool(
        q or genre != 'ALL' or category != 'ALL' or status != 'ALL' or has_sheets or setlist
    )

    parsed_number = None
    if q:
        search_q, parsed_number = _build_song_search_q(q)
        songs = songs.filter(search_q)
    if genre == 'UNSET':
        songs = songs.filter(genre='')
    elif genre != 'ALL':
        songs = songs.filter(genre=genre)
    if requested_parts:
        matching_codes = [
            code
            for code, category_parts in Song.CATEGORY_PARTS_MAP.items()
            if all(part in category_parts for part in requested_parts)
        ]
        songs = songs.filter(category__in=matching_codes)
    if status != 'ALL':
        songs = songs.filter(status=status)
    if has_sheets:
        songs = songs.filter(sheet_count__gt=0)
    if setlist:
        songs = songs.filter(is_setlist=True)

    filters = {
        'q': q, 'genre': genre, 'category': category, 'status': status,
        'has_sheets': has_sheets, 'setlist': setlist, 'sort': sort,
    }
    return songs, filters, requested_parts, has_active_filter, parsed_number


def song_list(request):
    allow_sheets = can_view_sheets(request.user)
    songs, filters, requested_parts, has_active_filter, parsed_number = _filtered_songs(request, allow_sheets)
    sort = filters['sort']
    if sort == 'title':
        order_fields = ['title', 'id']
    elif sort == 'artist':
        order_fields = ['artist', 'title', 'id']
    elif sort == 'updated':
        order_fields = ['-updated_at', 'id']
    else:
        order_fields = [F('number').asc(nulls_last=True), 'title', 'id']

    if parsed_number is not None:
        songs = songs.annotate(
            _exact_number_rank=Case(
                When(number=parsed_number, then=Value(0)),
                default=Value(1),
                output_field=IntegerField(),
            )
        )
        order_fields = ['_exact_number_rank', *order_fields]

    songs = songs.order_by(*order_fields)

    context = {
        'songs': songs,
        'stats': _get_playlist_stats(include_sheets=allow_sheets),
        'server_filtered': has_active_filter,
        'initial_category_parts': requested_parts,
        'initial_filters': filters,
        'categories': Song.Category.choices,
        'genres': Song.Genre.choices,
        'statuses': Song.Status.choices,
    }
    return render(request, 'playlist/song_list.html', context)


def song_detail(request, pk):
    allow_sheets = can_view_sheets(request.user)
    if allow_sheets:
        song = get_object_or_404(Song.objects.prefetch_related('sheets'), pk=pk)
        sheets = list(song.sheets.all())
    else:
        song = get_object_or_404(Song, pk=pk)
        sheets = []

    ordered_ids = list(
        Song.objects.order_by(F('number').asc(nulls_last=True), 'title', 'id')
        .values_list('pk', flat=True)
    )
    prev_song_id = None
    next_song_id = None
    if song.pk in ordered_ids:
        idx = ordered_ids.index(song.pk)
        if idx > 0:
            prev_song_id = ordered_ids[idx - 1]
        if idx < len(ordered_ids) - 1:
            next_song_id = ordered_ids[idx + 1]

    context = {
        'song': song,
        'sheets': sheets,
        'sheets_json_data': [_serialize_sheet(s) for s in sheets] if allow_sheets else [],
        'image_sheets': [s for s in sheets if s.is_image()] if allow_sheets else [],
        'pdf_sheets': [s for s in sheets if s.is_pdf()] if allow_sheets else [],
        'prev_song_id': prev_song_id,
        'next_song_id': next_song_id,
        'statuses': Song.Status.choices,
        'allowed_extensions': ', '.join(ext.upper() for ext in ALLOWED_SHEET_EXTENSIONS) if allow_sheets else '',
    }
    return render(request, 'playlist/song_detail.html', context)


# ---------------------------------------------------------------------------
# Protected Sheet File Streaming (returns 404 when unauthorized)
# ---------------------------------------------------------------------------

def sheet_file(request, sheet_id):
    if not can_view_sheets(request.user):
        raise Http404()

    sheet = get_object_or_404(SheetMusic, pk=sheet_id)
    file_path = _resolve_safe_media_path(sheet.file)
    if not file_path:
        raise Http404()

    content_type = _SAFE_SHEET_MIME_MAP.get(sheet.extension, 'application/octet-stream')
    as_attachment = request.GET.get('download', '') == '1'
    response = FileResponse(
        open(file_path, 'rb'),
        as_attachment=as_attachment,
        filename=sheet.filename,
        content_type=content_type,
    )
    response['Cache-Control'] = 'private, no-store'
    response['X-Content-Type-Options'] = 'nosniff'
    return response


# ---------------------------------------------------------------------------
# Admin-Only Song CRUD Views (@login_required)
# ---------------------------------------------------------------------------

@admin_login_required
def song_create(request):
    max_num = Song.objects.aggregate(m=Max('number'))['m'] or 0
    if request.method == 'POST':
        form = SongForm(request.POST)
        if form.is_valid():
            song = form.save()
            files = request.FILES.getlist('sheet_files')
            labels = request.POST.getlist('sheet_labels')
            created, rejected = _save_uploaded_sheets(song, files, labels=labels)
            if created:
                messages.success(
                    request,
                    f'"{song.title}" 곡과 악보 {len(created)}개가 등록되었습니다.',
                )
            else:
                messages.success(request, f'"{song.title}" 곡이 등록되었습니다.')
            if rejected:
                messages.warning(
                    request,
                    f'업로드에서 제외된 파일이 있습니다: {", ".join(rejected)}',
                )
            return redirect('playlist:song_detail', pk=song.pk)
    else:
        form = SongForm(initial={'number': max_num + 1})

    return render(
        request,
        'playlist/song_form.html',
        {
            'form': form,
            'is_edit': False,
            'page_title': '새 곡 추가',
            'allowed_extensions': ', '.join(ext.upper() for ext in ALLOWED_SHEET_EXTENSIONS),
        },
    )


@admin_login_required
def song_edit(request, pk):
    song = get_object_or_404(Song.objects.prefetch_related('sheets'), pk=pk)
    if request.method == 'POST':
        form = SongForm(request.POST, instance=song)
        if form.is_valid():
            song = form.save()
            files = request.FILES.getlist('sheet_files')
            labels = request.POST.getlist('sheet_labels')
            created, rejected = _save_uploaded_sheets(song, files, labels=labels)
            if created:
                messages.success(
                    request,
                    f'"{song.title}" 정보 수정 및 악보 {len(created)}개 업로드가 완료되었습니다.',
                )
            else:
                messages.success(request, f'"{song.title}" 곡 정보가 수정되었습니다.')
            if rejected:
                messages.warning(
                    request,
                    f'업로드에서 제외된 파일이 있습니다: {", ".join(rejected)}',
                )
            return redirect('playlist:song_detail', pk=song.pk)
    else:
        form = SongForm(instance=song)

    return render(
        request,
        'playlist/song_form.html',
        {
            'form': form,
            'song': song,
            'sheets': song.sheets.all(),
            'is_edit': True,
            'page_title': f'곡 수정 — {song.title}',
            'allowed_extensions': ', '.join(ext.upper() for ext in ALLOWED_SHEET_EXTENSIONS),
        },
    )


@admin_login_required
def song_delete(request, pk):
    song = get_object_or_404(Song.objects.prefetch_related('sheets'), pk=pk)
    if request.method == 'POST':
        title = song.title
        for sheet in song.sheets.all():
            if sheet.file:
                sheet.file.delete(save=False)
        song.delete()
        messages.success(request, f'"{title}" 곡이 삭제되었습니다.')
        return redirect('playlist:song_list')

    return render(request, 'playlist/song_confirm_delete.html', {'song': song})


# ---------------------------------------------------------------------------
# Admin-Only Bulk Update Endpoint
# ---------------------------------------------------------------------------

@ajax_or_login_required
@require_POST
def bulk_update_songs(request):
    if request.content_type and 'application/json' in request.content_type:
        try:
            payload = json.loads(request.body.decode('utf-8'))
        except (ValueError, UnicodeDecodeError):
            return JsonResponse({'ok': False, 'error': '잘못된 요청 형식입니다.'}, status=400)
        raw_ids = payload.get('song_ids', [])
        status_val = payload.get('status') or ''
        category_val = payload.get('category') or ''
        genre_val = payload.get('genre') or ''
        setlist_val = payload.get('setlist') or ''
    else:
        raw_ids = request.POST.getlist('song_ids')
        status_val = request.POST.get('status', '')
        category_val = request.POST.get('category', '')
        genre_val = request.POST.get('genre', '')
        setlist_val = request.POST.get('setlist', '')

    song_ids = []
    for raw_id in raw_ids:
        try:
            song_ids.append(int(raw_id))
        except (TypeError, ValueError):
            continue

    if not song_ids:
        return JsonResponse({'ok': False, 'error': '선택된 곡이 없습니다.'}, status=400)

    update_fields = {}
    applied = {}
    changed_labels = []

    valid_statuses = dict(Song.Status.choices)
    if status_val:
        if status_val not in valid_statuses:
            return JsonResponse({'ok': False, 'error': '유효하지 않은 연습 상태입니다.'}, status=400)
        update_fields['status'] = status_val
        applied['status'] = status_val
        applied['status_display'] = valid_statuses[status_val]
        changed_labels.append('상태')

    valid_categories = dict(Song.Category.choices)
    if category_val:
        if category_val not in valid_categories:
            return JsonResponse({'ok': False, 'error': '유효하지 않은 카테고리입니다.'}, status=400)
        update_fields['category'] = category_val
        applied['category'] = category_val
        applied['category_display'] = valid_categories[category_val]
        applied['category_parts'] = ','.join(Song.CATEGORY_PARTS_MAP.get(category_val, ['PIANO', 'BAND']))
        applied['category_badges'] = [
            {'code': code, 'label': label}
            for code, label in Song.badges_for_category(category_val)
        ]
        changed_labels.append('카테고리')

    valid_genres = dict(Song.Genre.choices)
    if genre_val:
        if genre_val == 'UNSET':
            update_fields['genre'] = ''
            applied['genre'] = ''
            applied['genre_display'] = '미분류'
            changed_labels.append('장르')
        elif genre_val in valid_genres:
            update_fields['genre'] = genre_val
            applied['genre'] = genre_val
            applied['genre_display'] = valid_genres[genre_val]
            changed_labels.append('장르')
        else:
            return JsonResponse({'ok': False, 'error': '유효하지 않은 장르입니다.'}, status=400)

    if setlist_val in ('add', 'remove', 'true', 'false', True, False):
        is_setlist = setlist_val in ('add', 'true', True)
        update_fields['is_setlist'] = is_setlist
        applied['is_setlist'] = is_setlist
        changed_labels.append('셋리스트')

    if not update_fields:
        return JsonResponse({'ok': False, 'error': '변경할 항목을 하나 이상 선택해 주세요.'}, status=400)

    now = timezone.now()
    update_fields['updated_at'] = now
    applied['updated_ts'] = int(now.timestamp())

    target_qs = Song.objects.filter(id__in=song_ids)
    matched_ids = list(target_qs.values_list('id', flat=True))
    updated_count = target_qs.update(**update_fields)

    if len(changed_labels) == 1 and changed_labels[0] == '상태':
        toast_msg = f'{updated_count}곡의 상태가 "{applied["status_display"]}"(으)로 변경되었습니다.'
    elif len(changed_labels) == 1 and changed_labels[0] == '카테고리':
        toast_msg = f'{updated_count}곡의 카테고리가 "{applied["category_display"]}"(으)로 변경되었습니다.'
    elif len(changed_labels) == 1 and changed_labels[0] == '장르':
        toast_msg = (
            f'{updated_count}곡의 장르가 "{applied["genre_display"]}"(으)로 변경되었습니다.'
            if applied['genre']
            else f'{updated_count}곡의 장르가 미분류로 변경되었습니다.'
        )
    elif len(changed_labels) == 1 and changed_labels[0] == '셋리스트':
        toast_msg = (
            f'{updated_count}곡이 셋리스트에 추가되었습니다.'
            if applied['is_setlist']
            else f'{updated_count}곡이 셋리스트에서 해제되었습니다.'
        )
    else:
        toast_msg = f'{updated_count}곡의 {", ".join(changed_labels)} 정보가 일괄 변경되었습니다.'

    return JsonResponse(
        {
            'ok': True,
            'updated_count': updated_count,
            'song_ids': matched_ids,
            'applied': applied,
            'stats': _get_playlist_stats(include_sheets=can_view_sheets(request.user)),
            'message': toast_msg,
        }
    )


# ---------------------------------------------------------------------------
# Admin-Only AJAX & Sheet Management Endpoints
# ---------------------------------------------------------------------------

@api_login_required
@require_POST
def toggle_setlist(request, pk):
    song = get_object_or_404(Song, pk=pk)
    song.is_setlist = not song.is_setlist
    song.save(update_fields=['is_setlist', 'updated_at'])
    setlist_count = Song.objects.filter(is_setlist=True).count()
    return JsonResponse(
        {
            'ok': True,
            'song_id': song.pk,
            'is_setlist': song.is_setlist,
            'setlist_count': setlist_count,
        }
    )


@api_login_required
@require_POST
def quick_status(request, pk):
    song = get_object_or_404(Song, pk=pk)
    status_value = request.POST.get('status')
    if not status_value and request.body:
        try:
            payload = json.loads(request.body.decode('utf-8'))
            status_value = payload.get('status')
        except (ValueError, UnicodeDecodeError):
            status_value = None

    valid_statuses = {choice[0] for choice in Song.Status.choices}
    if status_value not in valid_statuses:
        return JsonResponse({'ok': False, 'error': '유효하지 않은 연습 상태입니다.'}, status=400)

    song.status = status_value
    song.save(update_fields=['status', 'updated_at'])
    ready_count = Song.objects.filter(status=Song.Status.READY).count()
    return JsonResponse(
        {
            'ok': True,
            'song_id': song.pk,
            'status': song.status,
            'status_display': song.get_status_display(),
            'ready_count': ready_count,
        }
    )


@ajax_or_login_required
@require_POST
def sheet_upload(request, pk):
    song = get_object_or_404(Song, pk=pk)
    files = request.FILES.getlist('files') or request.FILES.getlist('sheet_files')
    labels = request.POST.getlist('labels') or request.POST.getlist('sheet_labels')
    fallback_label = request.POST.get('label', '')

    if not files:
        if _is_ajax(request):
            return JsonResponse({'ok': False, 'error': '업로드할 파일을 선택해 주세요.'}, status=400)
        messages.error(request, '업로드할 악보 파일을 선택해 주세요.')
        return redirect(_safe_next_url(request, song.get_absolute_url()))

    created, rejected = _save_uploaded_sheets(
        song,
        files,
        labels=labels,
        fallback_label=fallback_label,
    )

    if _is_ajax(request):
        payload = {
            'ok': len(created) > 0,
            'created': [_serialize_sheet(s) for s in created],
            'rejected': rejected,
            'sheet_count': song.sheets.count(),
        }
        if not created and rejected:
            payload['error'] = f'업로드 실패: {", ".join(rejected)}'
        return JsonResponse(payload, status=200 if created else 400)

    if created:
        messages.success(request, f'악보 {len(created)}개가 업로드되었습니다.')
    if rejected:
        msg = f'업로드에서 제외된 파일이 있습니다: {", ".join(rejected)}'
        if created:
            messages.warning(request, msg)
        else:
            messages.error(request, msg)
    return redirect(_safe_next_url(request, song.get_absolute_url()))


@ajax_or_login_required
@require_POST
def sheet_update(request, sheet_id):
    sheet = get_object_or_404(SheetMusic, pk=sheet_id)
    song = sheet.song

    label = request.POST.get('label')
    order_raw = request.POST.get('order')

    if label is None and order_raw is None and request.body:
        try:
            payload = json.loads(request.body.decode('utf-8'))
            label = payload.get('label')
            order_raw = payload.get('order')
        except (ValueError, UnicodeDecodeError):
            pass

    if label is not None:
        cleaned_label = str(label).strip()
        if cleaned_label:
            sheet.label = cleaned_label[:100]

    if order_raw is not None and str(order_raw).strip() != '':
        err_msg = f'순서는 1 이상 {MAX_PG_INT32} 이하의 정수여야 합니다.'
        try:
            if isinstance(order_raw, bool):
                raise ValueError('boolean is not a valid order')
            order_val = int(order_raw)
            if not (1 <= order_val <= MAX_PG_INT32):
                raise ValueError('order out of 32-bit integer range')
            sheet.order = order_val
        except (TypeError, ValueError):
            if _is_ajax(request):
                return JsonResponse({'ok': False, 'error': err_msg}, status=400)
            messages.error(request, err_msg)
            return redirect(_safe_next_url(request, song.get_absolute_url()))

    sheet.save()
    song.save(update_fields=['updated_at'])

    if _is_ajax(request):
        return JsonResponse({'ok': True, 'sheet': _serialize_sheet(sheet)})

    messages.success(request, f'"{sheet.label}" 악보 정보가 수정되었습니다.')
    return redirect(_safe_next_url(request, song.get_absolute_url()))


@ajax_or_login_required
@require_POST
def sheet_delete(request, sheet_id):
    sheet = get_object_or_404(SheetMusic, pk=sheet_id)
    song = sheet.song
    label = sheet.label

    if sheet.file:
        sheet.file.delete(save=False)
    sheet.delete()
    song.save(update_fields=['updated_at'])

    if _is_ajax(request):
        return JsonResponse(
            {
                'ok': True,
                'deleted_id': sheet_id,
                'sheet_count': song.sheets.count(),
            }
        )

    messages.success(request, f'"{label}" 악보가 삭제되었습니다.')
    return redirect(_safe_next_url(request, song.get_absolute_url()))


@ajax_or_login_required
@require_POST
def sheet_bulk_delete(request, pk):
    song = get_object_or_404(Song, pk=pk)
    if request.content_type and 'application/json' in request.content_type:
        try:
            payload = json.loads(request.body.decode('utf-8'))
        except (ValueError, UnicodeDecodeError):
            return JsonResponse({'ok': False, 'error': '잘못된 요청 형식입니다.'}, status=400)
        raw_ids = payload.get('sheet_ids', [])
    else:
        raw_ids = request.POST.getlist('sheet_ids')

    sheet_ids = []
    for raw_id in raw_ids:
        try:
            sheet_ids.append(int(raw_id))
        except (TypeError, ValueError):
            continue

    if not sheet_ids:
        return JsonResponse({'ok': False, 'error': '삭제할 악보를 선택해 주세요.'}, status=400)

    sheets = list(song.sheets.filter(pk__in=sheet_ids))
    deleted_ids = []
    for sheet in sheets:
        deleted_ids.append(sheet.pk)
        if sheet.file:
            sheet.file.delete(save=False)
        sheet.delete()

    if deleted_ids:
        song.save(update_fields=['updated_at'])

    if _is_ajax(request):
        return JsonResponse(
            {
                'ok': True,
                'deleted_ids': deleted_ids,
                'deleted_count': len(deleted_ids),
                'sheet_count': song.sheets.count(),
                'message': f'선택한 악보 {len(deleted_ids)}개가 삭제되었습니다.',
            }
        )

    messages.success(request, f'선택한 악보 {len(deleted_ids)}개가 삭제되었습니다.')
    return redirect(_safe_next_url(request, song.get_absolute_url()))


# ---------------------------------------------------------------------------
# Admin-Only Gemini AI Sheet Scanner Endpoints (1 scan per song limit)
# ---------------------------------------------------------------------------

@api_login_required
@require_POST
def scan_song_sheet_view(request, pk):
    song = get_object_or_404(Song.objects.prefetch_related('sheets'), pk=pk)

    if song.is_ai_scanned:
        return JsonResponse(
            {
                'ok': False,
                'error': '이미 AI 스캔이 완료된 곡입니다.',
                'is_ai_scanned': True,
            },
            status=400,
        )

    try:
        result = scan_song_sheet(song)
    except SheetScanError as exc:
        return JsonResponse(
            {'ok': False, 'error': exc.message, 'is_ai_scanned': False},
            status=exc.status_code,
        )

    extracted_bpm = result.get('bpm')
    extracted_key = result.get('key')
    updated = False
    update_fields = ['is_ai_scanned', 'updated_at']

    if extracted_bpm is not None:
        song.bpm = extracted_bpm
        update_fields.append('bpm')
        updated = True
    if extracted_key:
        song.song_key = extracted_key
        update_fields.append('song_key')
        updated = True

    song.is_ai_scanned = True
    song.save(update_fields=update_fields)

    return JsonResponse(
        {
            'ok': True,
            'bpm': song.bpm,
            'key': song.song_key or None,
            'extracted_bpm': extracted_bpm,
            'extracted_key': extracted_key,
            'updated': updated,
            'is_ai_scanned': True,
        }
    )


@api_login_required
@require_POST
def bulk_scan_songs(request):
    if request.content_type and 'application/json' in request.content_type:
        try:
            payload = json.loads(request.body.decode('utf-8'))
        except (ValueError, UnicodeDecodeError):
            return JsonResponse({'ok': False, 'error': '잘못된 요청 형식입니다.'}, status=400)
        raw_ids = payload.get('song_ids', [])
    else:
        raw_ids = request.POST.getlist('song_ids')

    song_ids = []
    for raw_id in raw_ids:
        try:
            song_ids.append(int(raw_id))
        except (TypeError, ValueError):
            continue

    if not song_ids:
        return JsonResponse({'ok': False, 'error': '스캔할 곡을 선택해 주세요.'}, status=400)

    songs = list(
        Song.objects.filter(id__in=song_ids)
        .prefetch_related('sheets')
        .order_by(F('number').asc(nulls_last=True), 'id')
    )

    skipped_scanned = 0
    skipped_no_sheet = 0
    targets = []

    for song in songs:
        if song.is_ai_scanned:
            skipped_scanned += 1
            continue
        if not any(s.is_pdf() or s.is_image() for s in song.sheets.all()):
            skipped_no_sheet += 1
            continue
        targets.append(song)

    if not targets:
        notes = []
        if skipped_scanned:
            notes.append(f'{skipped_scanned}곡은 이미 스캔되어 건너뜀')
        if skipped_no_sheet:
            notes.append(f'{skipped_no_sheet}곡은 악보 없음')
        msg = f'0곡 스캔 완료 ({", ".join(notes)})' if notes else '스캔 가능한 곡이 없습니다.'
        return JsonResponse(
            {
                'ok': True,
                'scanned_count': 0,
                'skipped_scanned_count': skipped_scanned,
                'skipped_no_sheet_count': skipped_no_sheet,
                'failed_count': 0,
                'updated_songs': [],
                'message': msg,
            }
        )

    # API 키 사전 검증 (미설정 시 불필요한 루프 없이 즉시 반환)
    try:
        get_gemini_api_key()
    except SheetScanError as exc:
        return JsonResponse({'ok': False, 'error': exc.message}, status=exc.status_code)

    scanned_count = 0
    failed_count = 0
    last_error = ''
    updated_songs = []

    for song in targets:
        try:
            result = scan_song_sheet(song)
        except SheetScanError as exc:
            failed_count += 1
            last_error = exc.message
            continue

        extracted_bpm = result.get('bpm')
        extracted_key = result.get('key')
        update_fields = ['is_ai_scanned', 'updated_at']
        changed = False

        # 일괄 스캔은 비어 있는 필드(bpm, song_key)만 채워 기존 입력값을 보호
        if not song.bpm and extracted_bpm is not None:
            song.bpm = extracted_bpm
            update_fields.append('bpm')
            changed = True
        if not song.song_key and extracted_key:
            song.song_key = extracted_key
            update_fields.append('song_key')
            changed = True

        song.is_ai_scanned = True
        song.save(update_fields=update_fields)
        scanned_count += 1
        updated_songs.append(
            {
                'id': song.pk,
                'bpm': song.bpm,
                'key': song.song_key or None,
                'updated': changed,
                'is_ai_scanned': True,
            }
        )

    notes = []
    if skipped_scanned:
        notes.append(f'{skipped_scanned}곡은 이미 스캔되어 건너뜀')
    if skipped_no_sheet:
        notes.append(f'{skipped_no_sheet}곡은 악보 없음')
    if failed_count:
        notes.append(f'{failed_count}곡 실패')
    suffix = f' ({", ".join(notes)})' if notes else ''
    message = f'{scanned_count}곡 스캔 완료{suffix}'

    if scanned_count == 0 and failed_count > 0:
        return JsonResponse(
            {
                'ok': False,
                'error': f'{message}: {last_error}',
                'scanned_count': 0,
                'skipped_scanned_count': skipped_scanned,
                'skipped_no_sheet_count': skipped_no_sheet,
                'failed_count': failed_count,
                'updated_songs': [],
            },
            status=502,
        )

    return JsonResponse(
        {
            'ok': True,
            'scanned_count': scanned_count,
            'skipped_scanned_count': skipped_scanned,
            'skipped_no_sheet_count': skipped_no_sheet,
            'failed_count': failed_count,
            'updated_songs': updated_songs,
            'message': message,
        }
    )


# ---------------------------------------------------------------------------
# Stream Song Request JSON APIs, Management Dashboard & OBS Overlay
# ---------------------------------------------------------------------------

def _match_song_by_query(query):
    text = (query or '').strip()
    if not text:
        return None
    parsed_number = _parse_song_number_query(text)
    if parsed_number is not None:
        song = Song.objects.filter(number=parsed_number).first() or Song.objects.filter(pk=parsed_number).first()
        if song:
            return song
    exact = Song.objects.filter(title__iexact=text).first()
    if exact:
        return exact
    return Song.objects.filter(Q(title__icontains=text) | Q(artist__icontains=text)).order_by(
        F('number').asc(nulls_last=True), 'title', 'id'
    ).first()


def api_songs_search(request):
    """공개 방송용 곡 검색 API (상위 10곡, 악보 정보 절대 미포함)."""
    q = (request.GET.get('q') or '').strip()
    qs = Song.objects.all()
    order_fields = [F('number').asc(nulls_last=True), 'title', 'id']
    if q:
        search_q, parsed_number = _build_song_search_q(q)
        qs = qs.filter(search_q)
        if parsed_number is not None:
            qs = qs.annotate(
                _exact_number_rank=Case(
                    When(number=parsed_number, then=Value(0)),
                    default=Value(1),
                    output_field=IntegerField(),
                )
            )
            order_fields = ['_exact_number_rank', *order_fields]
    qs = qs.order_by(*order_fields)[:10]
    return JsonResponse(
        {
            'ok': True,
            'count': qs.count(),
            'songs': [_serialize_song_public(song) for song in qs],
        }
    )


def _done_today(today):
    return SongRequest.objects.filter(
        Q(completed_at__date=today) | Q(completed_at__isnull=True, created_at__date=today),
        status=SongRequest.Status.DONE,
    )


def _is_song_played_today(song):
    return song is not None and (
        song.is_played_today or _done_today(timezone.localdate()).filter(song=song).exists()
    )


@require_GET
def api_songs_random(request):
    songs, *_ = _filtered_songs(request, can_view_sheets(request.user))
    ids = set(songs.order_by().values_list('pk', flat=True))
    if not ids:
        return JsonResponse({'ok': False, 'error': '현재 조건에 해당하는 곡이 없습니다.'}, status=404)

    today = timezone.localdate()
    played_today_ids = set(Song.objects.filter(
        Q(last_played_at__date=today) | Q(pk__in=_done_today(today).values('song_id'))
    ).order_by().values_list('pk', flat=True))
    active_queue_ids = set(SongRequest.objects.filter(
        status__in=(SongRequest.Status.PENDING, SongRequest.Status.WAITING, SongRequest.Status.PLAYING)
    ).order_by().values_list('song_id', flat=True))
    unplayed = ids - played_today_ids
    candidates = (unplayed - active_queue_ids) or unplayed or ids
    try:
        exclude_id = int(request.GET.get('exclude_id', '0'))
    except ValueError:
        exclude_id = 0
    if len(candidates) > 1 and 0 < exclude_id <= MAX_PG_INT32:
        candidates.discard(exclude_id)
    song = get_object_or_404(Song, pk=random.choice(list(candidates)))
    return JsonResponse({
        'ok': True,
        'song': {**_serialize_song_public(song), 'number': song.number},
        'already_played_today': song.pk in played_today_ids,
    })


def _waiting_requests_queryset():
    return SongRequest.objects.filter(status=SongRequest.Status.WAITING).order_by(
        Case(When(queue_order__gt=0, then=Value(0)), default=Value(1), output_field=IntegerField()),
        'queue_order', 'created_at', 'id',
    )


def _next_waiting_queue_order():
    last = _waiting_requests_queryset().aggregate(last=Max('queue_order'))['last'] or 0
    return min(last + 1, MAX_PG_INT32)


def api_requests_queue(request):
    """현재 PLAYING / WAITING 신청곡 목록을 순서대로 반환."""
    playing_qs = SongRequest.objects.select_related('song').filter(
        status=SongRequest.Status.PLAYING
    ).order_by('created_at', 'id')
    waiting_qs = _waiting_requests_queryset().select_related('song')

    playing = [_serialize_song_request(r) for r in playing_qs]
    waiting = [_serialize_song_request(r) for r in waiting_qs]
    return JsonResponse(
        {
            'ok': True,
            'playing': playing,
            'waiting': waiting,
            'queue': [*playing, *waiting],
            'settings': OverlaySetting.get_solo_dict(),
        }
    )


_HEX_COLOR_RE = re.compile(r'^#[0-9a-fA-F]{6}$')


@stream_api_login_required
@require_POST
def api_overlay_settings(request):
    """OBS 오버레이 커스텀 설정 저장 API (최고 관리자 로그인 필수, POST JSON)."""
    if request.content_type and 'application/json' in request.content_type:
        try:
            payload = json.loads(request.body.decode('utf-8'))
        except (ValueError, UnicodeDecodeError):
            return JsonResponse({'ok': False, 'error': '잘못된 JSON 형식입니다.'}, status=400)
        if not isinstance(payload, dict):
            return JsonResponse({'ok': False, 'error': 'JSON 객체 형식이어야 합니다.'}, status=400)
    else:
        payload = request.POST

    setting = OverlaySetting.get_solo()
    valid_positions = dict(OverlaySetting.Position.choices)

    if 'position' in payload:
        pos = str(payload.get('position') or '').strip()
        if pos not in valid_positions:
            return JsonResponse({'ok': False, 'error': '유효하지 않은 오버레이 위치입니다.'}, status=400)
        setting.position = pos

    def _parse_int(field_name, min_val, max_val, label):
        if field_name not in payload:
            return getattr(setting, field_name), None
        raw = payload.get(field_name)
        if isinstance(raw, bool) or raw is None or str(raw).strip() == '':
            return None, f'{label} 값이 올바르지 않습니다.'
        try:
            val = int(raw)
        except (TypeError, ValueError):
            return None, f'{label} 값은 정수여야 합니다.'
        if val < min_val or val > max_val:
            return None, f'{label} 값은 {min_val}~{max_val} 범위여야 합니다.'
        return val, None

    int_specs = [
        ('margin_x', 0, 300, '좌우 여백'),
        ('margin_y', 0, 300, '상하 여백'),
        ('bg_opacity', 0, 100, '배경 불투명도'),
        ('font_size', 12, 28, '글자 크기'),
        ('max_items', 1, 10, '대기열 최대 표시 곡 수'),
    ]
    for field_name, min_val, max_val, label in int_specs:
        parsed, err = _parse_int(field_name, min_val, max_val, label)
        if err:
            return JsonResponse({'ok': False, 'error': err}, status=400)
        setattr(setting, field_name, parsed)

    color_specs = [
        ('accent_color', '강조색'),
        ('text_color', '글자색'),
        ('bg_color', '배경색'),
    ]
    for field_name, label in color_specs:
        if field_name in payload:
            color = str(payload.get(field_name) or '').strip()
            if not _HEX_COLOR_RE.match(color):
                return JsonResponse(
                    {'ok': False, 'error': f'{label}은(는) #RRGGBB 형식이어야 합니다.'},
                    status=400,
                )
            setattr(setting, field_name, color.lower())

    setting.save()
    return JsonResponse(
        {
            'ok': True,
            'settings': setting.to_dict(),
            'message': 'OBS 오버레이 설정이 저장되었습니다.',
        }
    )


@stream_api_login_required
@require_POST
def api_site_settings(request):
    """최상위 관리자(is_superuser) 전용 사이트 이름 변경 API."""
    if request.content_type and 'application/json' in request.content_type:
        try:
            payload = json.loads(request.body.decode('utf-8'))
        except (ValueError, UnicodeDecodeError):
            return JsonResponse({'ok': False, 'error': '잘못된 JSON 형식입니다.'}, status=400)
        if not isinstance(payload, dict):
            return JsonResponse({'ok': False, 'error': 'JSON 객체 형식이어야 합니다.'}, status=400)
    else:
        payload = request.POST

    raw_name = payload.get('site_name')
    if not isinstance(raw_name, str):
        return JsonResponse({'ok': False, 'error': '사이트 이름을 입력해 주세요.'}, status=400)
    site_name = raw_name.strip()
    if not site_name:
        return JsonResponse({'ok': False, 'error': '사이트 이름은 비워둘 수 없습니다.'}, status=400)
    if len(site_name) > 100:
        return JsonResponse({'ok': False, 'error': '사이트 이름은 100자 이하로 입력해 주세요.'}, status=400)

    setting = SiteSetting.get_solo()
    setting.site_name = site_name
    setting.save(update_fields=['site_name', 'updated_at'])
    return JsonResponse(
        {
            'ok': True,
            'site_name': setting.site_name,
            'message': '사이트 이름이 변경되었습니다.',
        }
    )


@csrf_exempt
@require_POST
def api_requests_add(request):
    """방송 신청곡 등록 API (X-API-Key 헤더 또는 관리자 세션 로그인 필요)."""
    if not _is_stream_api_authorized(request):
        return JsonResponse({'ok': False, 'error': '인증되지 않은 요청입니다.'}, status=403)

    if request.content_type and 'application/json' in request.content_type:
        try:
            payload = json.loads(request.body.decode('utf-8'))
        except (ValueError, UnicodeDecodeError):
            return JsonResponse({'ok': False, 'error': '잘못된 JSON 형식입니다.'}, status=400)
        if not isinstance(payload, dict):
            return JsonResponse({'ok': False, 'error': 'JSON 객체 형식이어야 합니다.'}, status=400)
    else:
        payload = request.POST

    requester = str(payload.get('requester') or '').strip()[:100]
    query = str(payload.get('query') or payload.get('song_title') or '').strip()
    message = str(payload.get('message') or '').strip()[:200]

    if not requester:
        return JsonResponse({'ok': False, 'error': '신청자 닉네임(requester)을 입력해 주세요.'}, status=400)
    if not query:
        return JsonResponse({'ok': False, 'error': '신청곡 제목 또는 ID(query)를 입력해 주세요.'}, status=400)

    matched_song = _match_song_by_query(query)
    song_title = matched_song.title if matched_song else query[:200]

    req = SongRequest.objects.create(
        song=matched_song,
        song_title=song_title,
        requester=requester,
        message=message,
        status=SongRequest.Status.WAITING,
        queue_order=_next_waiting_queue_order(),
    )
    return JsonResponse({'ok': True, 'request': _serialize_song_request(req)}, status=201)


PUBLIC_REQUEST_COOLDOWN_SECONDS = 30


def _normalize_ip(raw):
    text = (raw or '').strip()
    if not text:
        return None
    try:
        return str(ipaddress.ip_address(text))
    except ValueError:
        return None


def _get_client_ip(request):
    """리버스 프록시 신뢰 설정 시 가장 오른쪽의 유효한 XFF IP(프록시가 추가한 IP)를 사용합니다."""
    if getattr(settings, 'TRUST_X_FORWARDED_FOR', not settings.DEBUG):
        real_ip = _normalize_ip(request.META.get('HTTP_X_REAL_IP'))
        if real_ip:
            return real_ip
        xff = (request.META.get('HTTP_X_FORWARDED_FOR') or '').strip()
        if xff:
            for part in reversed(xff.split(',')):
                normalized = _normalize_ip(part)
                if normalized:
                    return normalized
    return _normalize_ip(request.META.get('REMOTE_ADDR')) or 'unknown'


@require_POST
def api_requests_public_add(request):
    """비로그인 방문자 포함 공개 곡 신청 API (방송 중일 때만 허용, 30초 쿨타임, 자동/수동 승인 분기)."""
    live_state = get_live_state()
    if not live_state['is_live']:
        return JsonResponse(
            {'ok': False, 'error': '현재 방송 중이 아니어서 곡을 신청할 수 없습니다.'},
            status=403,
        )

    now = time.time()
    ip_key = f'pub_req_cd_ip:{_get_client_ip(request)}'
    last_ip_ts = cache.get(ip_key)
    last_sess_ts = request.session.get('last_public_request_ts')
    last_ts = max(
        float(last_ip_ts) if last_ip_ts else 0.0,
        float(last_sess_ts) if last_sess_ts else 0.0,
    )
    elapsed = now - last_ts
    if last_ts and elapsed < PUBLIC_REQUEST_COOLDOWN_SECONDS:
        remaining = max(1, int(PUBLIC_REQUEST_COOLDOWN_SECONDS - elapsed + 0.999))
        return JsonResponse(
            {
                'ok': False,
                'error': f'도배 방지를 위해 {remaining}초 후에 다시 신청할 수 있습니다.',
                'cooldown_remaining': remaining,
            },
            status=429,
        )

    if request.content_type and 'application/json' in request.content_type:
        try:
            payload = json.loads(request.body.decode('utf-8'))
        except (ValueError, UnicodeDecodeError):
            return JsonResponse({'ok': False, 'error': '잘못된 JSON 형식입니다.'}, status=400)
        if not isinstance(payload, dict):
            return JsonResponse({'ok': False, 'error': 'JSON 객체 형식이어야 합니다.'}, status=400)
    else:
        payload = request.POST

    requester = str(payload.get('requester') or '').strip()[:100]
    message = str(payload.get('message') or '').strip()[:200]
    raw_song_id = payload.get('song_id')
    query = str(payload.get('query') or payload.get('song_title') or '').strip()

    if not requester:
        return JsonResponse({'ok': False, 'error': '시청자 닉네임을 입력해 주세요.'}, status=400)

    matched_song = None
    if raw_song_id not in (None, ''):
        try:
            matched_song = Song.objects.filter(pk=int(raw_song_id)).first()
        except (TypeError, ValueError):
            matched_song = None
        if not matched_song and not query:
            return JsonResponse({'ok': False, 'error': '선택한 곡을 찾을 수 없습니다.'}, status=404)

    if not matched_song:
        if not query:
            return JsonResponse({'ok': False, 'error': '신청할 곡을 선택하거나 제목을 입력해 주세요.'}, status=400)
        matched_song = _match_song_by_query(query)

    if _is_song_played_today(matched_song):
        return JsonResponse({
            'ok': False, 'error': '오늘 이미 연주 완료된 곡입니다.', 'already_played_today': True,
        }, status=409)

    song_title = matched_song.title if matched_song else query[:200]
    auto_approve = bool(live_state['auto_approve_requests'])
    initial_status = SongRequest.Status.WAITING if auto_approve else SongRequest.Status.PENDING
    msg = (
        '신청이 완료되었습니다! (오버레이에 바로 반영됩니다)'
        if auto_approve
        else '신청이 접수되었습니다! (스트리머 승인 후 반영됩니다)'
    )

    req = SongRequest.objects.create(
        song=matched_song,
        song_title=song_title,
        requester=requester,
        message=message,
        status=initial_status,
        queue_order=_next_waiting_queue_order() if auto_approve else 0,
    )

    cache.set(ip_key, now, PUBLIC_REQUEST_COOLDOWN_SECONDS)
    request.session['last_public_request_ts'] = now

    return JsonResponse(
        {
            'ok': True,
            'request': _serialize_song_request(req),
            'auto_approved': auto_approve,
            'message': msg,
        },
        status=201,
    )


@stream_api_login_required
@require_POST
def api_stream_settings(request):
    """최고 관리자 전용 치지직 방송 감지 및 신청곡 승인 모드 설정 API."""
    if request.content_type and 'application/json' in request.content_type:
        try:
            payload = json.loads(request.body.decode('utf-8'))
        except (ValueError, UnicodeDecodeError):
            return JsonResponse({'ok': False, 'error': '잘못된 JSON 형식입니다.'}, status=400)
        if not isinstance(payload, dict):
            return JsonResponse({'ok': False, 'error': 'JSON 객체 형식이어야 합니다.'}, status=400)
    else:
        payload = request.POST

    setting = SiteSetting.get_solo()
    old_channel_id = (setting.chzzk_channel_id or '').strip()
    update_fields = ['updated_at']
    force_refresh = bool(payload.get('refresh_chzzk'))

    def _parse_bool(val):
        if isinstance(val, bool):
            return val
        return str(val).strip().lower() in {'1', 'true', 'yes', 'on'}

    if 'chzzk_channel_id' in payload:
        new_cid = str(payload.get('chzzk_channel_id') or '').strip()[:100]
        setting.chzzk_channel_id = new_cid
        update_fields.append('chzzk_channel_id')
        if new_cid != old_channel_id:
            invalidate_chzzk_cache(old_channel_id)
            invalidate_chzzk_cache(new_cid)
            force_refresh = True

    for field in ('auto_detect_live', 'manual_live_override', 'auto_approve_requests'):
        if field in payload:
            setattr(setting, field, _parse_bool(payload.get(field)))
            update_fields.append(field)

    if len(update_fields) > 1:
        setting.save(update_fields=update_fields)

    if force_refresh:
        invalidate_chzzk_cache(setting.chzzk_channel_id)

    state = get_live_state(force_refresh=force_refresh)
    return JsonResponse(
        {
            'ok': True,
            'state': state,
            'message': '방송 감지 및 승인 모드 설정이 반영되었습니다.',
        }
    )


@csrf_exempt
@require_POST
@transaction.atomic
def api_request_status(request, req_id):
    """방송 신청곡 상태 변경 API (X-API-Key 헤더 또는 관리자 세션 로그인 필요)."""
    if not _is_stream_api_authorized(request):
        return JsonResponse({'ok': False, 'error': '인증되지 않은 요청입니다.'}, status=403)

    req = get_object_or_404(SongRequest.objects.select_for_update(), pk=req_id)

    if request.content_type and 'application/json' in request.content_type:
        try:
            payload = json.loads(request.body.decode('utf-8'))
        except (ValueError, UnicodeDecodeError):
            return JsonResponse({'ok': False, 'error': '잘못된 JSON 형식입니다.'}, status=400)
        if not isinstance(payload, dict):
            return JsonResponse({'ok': False, 'error': 'JSON 객체 형식이어야 합니다.'}, status=400)
        new_status = str(payload.get('status') or '').strip().upper()
    else:
        new_status = str(request.POST.get('status') or '').strip().upper()

    valid_statuses = dict(SongRequest.Status.choices)
    if new_status not in valid_statuses:
        return JsonResponse({'ok': False, 'error': '유효하지 않은 신청곡 상태입니다.'}, status=400)

    req.status = new_status
    fields = ['status']
    if new_status in (SongRequest.Status.DONE, SongRequest.Status.SKIPPED):
        now = timezone.now()
        req.completed_at = now
        fields.append('completed_at')
        if new_status == SongRequest.Status.DONE and req.song_id and not req.play_counted:
            Song.objects.filter(pk=req.song_id).update(play_count=F('play_count') + 1, last_played_at=now)
            req.play_counted = True
            fields.append('play_counted')
    elif new_status == SongRequest.Status.WAITING and not req.queue_order:
        req.queue_order = _next_waiting_queue_order()
        fields.append('queue_order')
    req.save(update_fields=fields)
    return JsonResponse({'ok': True, 'request': _serialize_song_request(req)})


@stream_api_login_required
@require_POST
def api_requests_reorder(request):
    try:
        payload = json.loads(request.body)
    except ValueError:
        payload = None
    order = payload.get('order') if isinstance(payload, dict) else None
    if (not isinstance(order, list) or not order
            or any(type(pk) is not int or not 0 < pk <= MAX_PG_INT32 for pk in order)
            or len(set(order)) != len(order)):
        return JsonResponse({'ok': False, 'error': '유효하지 않은 대기열 순서입니다.'}, status=400)

    with transaction.atomic():
        # Lock only requests, not the nullable song side of the outer join.
        rows = _waiting_requests_queryset().select_related('song').select_for_update(of=('self',))
        waiting = {row.pk: row for row in rows}
        if not waiting.keys() >= set(order):
            return JsonResponse({'ok': False, 'error': '대기열이 변경되었습니다.'}, status=400)
        ordered = [waiting.pop(pk) for pk in order]
        ordered.extend(waiting.values())
        for position, row in enumerate(ordered, 1):
            row.queue_order = position
        SongRequest.objects.bulk_update(ordered, ['queue_order'])
    return JsonResponse({'ok': True, 'waiting': [_serialize_song_request(row) for row in ordered]})


@stream_api_login_required
@require_POST
@transaction.atomic
def api_requests_recent_reset(request):
    setting = SiteSetting.get_solo()
    setting.recent_requests_reset_at = timezone.now()
    setting.save(update_fields=['recent_requests_reset_at', 'updated_at'])
    return JsonResponse({
        'ok': True,
        'recent_requests_reset_at': setting.recent_requests_reset_at.isoformat(),
        'message': '최근 처리된 곡 내역이 리셋되었습니다.',
    })


def _recent_requests(reset_at):
    recent = SongRequest.objects.filter(status__in=(SongRequest.Status.DONE, SongRequest.Status.SKIPPED))
    if reset_at:
        recent = recent.filter(
            Q(completed_at__gt=reset_at) | Q(completed_at__isnull=True, created_at__gt=reset_at)
        )
    return recent


def _request_counts(pending, playing, waiting, recent):
    return {
        'pending': len(pending), 'playing': len(playing), 'waiting': len(waiting),
        **recent.aggregate(
            done=Count('pk', filter=Q(status=SongRequest.Status.DONE)),
            skipped=Count('pk', filter=Q(status=SongRequest.Status.SKIPPED)),
        ),
    }


@stream_api_login_required
@require_GET
def api_requests_poll(request):
    stream_state = get_live_state()
    reset_at_iso = stream_state.get('recent_requests_reset_at')
    reset_at = parse_datetime(reset_at_iso or '')
    pending = list(SongRequest.objects.filter(status=SongRequest.Status.PENDING).values_list('pk', flat=True))
    playing = list(SongRequest.objects.filter(status=SongRequest.Status.PLAYING).values_list('pk', flat=True))
    waiting = list(_waiting_requests_queryset().values_list('pk', flat=True))
    return JsonResponse({
        'ok': True, 'pending_ids': pending, 'waiting_ids': waiting,
        'active_request_ids': [*pending, *playing, *waiting],
        'counts': _request_counts(pending, playing, waiting, _recent_requests(reset_at)),
        'stream_state': stream_state, 'recent_requests_reset_at': reset_at_iso,
    })


@stream_manager_required
def request_manage(request):
    """방송용 신청곡 큐 관리 대시보드 (최고 관리자 로그인 필수)."""
    stream_state = get_live_state()
    reset_at = parse_datetime(stream_state.get('recent_requests_reset_at') or '')
    try:
        with transaction.atomic():
            pending_requests = list(
                SongRequest.objects.select_related('song')
                .filter(status=SongRequest.Status.PENDING)
                .order_by('created_at', 'id')
            )
            playing_requests = list(
                SongRequest.objects.select_related('song')
                .filter(status=SongRequest.Status.PLAYING)
                .order_by('created_at', 'id')
            )
            waiting_requests = list(_waiting_requests_queryset().select_related('song'))
            recent = _recent_requests(reset_at)
            recent_requests = list(
                recent.select_related('song').order_by(Coalesce('completed_at', 'created_at').desc(), '-id')[:20]
            )
            counts = _request_counts(pending_requests, playing_requests, waiting_requests, recent)
    except (OperationalError, ProgrammingError):
        pending_requests = []
        playing_requests = []
        waiting_requests = []
        recent_requests = []
        counts = {'pending': 0, 'playing': 0, 'waiting': 0, 'done': 0, 'skipped': 0}
        messages.warning(
            request,
            '신청곡 데이터베이스 테이블이 아직 준비되지 않았습니다. 서버에서 python manage.py migrate를 실행해 주세요.',
        )

    context = {
        'pending_requests': pending_requests,
        'playing_requests': playing_requests,
        'waiting_requests': waiting_requests,
        'recent_requests': recent_requests,
        'counts': counts,
        'stream_state': stream_state,
        'recent_requests_reset_at': reset_at,
        'overlay_settings': OverlaySetting.get_solo_dict(),
        'overlay_url': request.build_absolute_uri(reverse('playlist:request_overlay')),
    }
    return render(request, 'playlist/request_manage.html', context)


class PlaylistLoginView(auth_views.LoginView):
    """Django 기본 LoginView가 site_name을 host명으로 덮어쓰지 않도록 유지합니다."""

    template_name = 'playlist/login.html'
    redirect_authenticated_user = True

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['site_name'] = SiteSetting.get_site_name()
        return context


def request_overlay(request):
    """OBS 브라우저 소스용 투명 신청곡 대기열 오버레이."""
    return render(
        request,
        'playlist/request_overlay.html',
        {'overlay_settings': OverlaySetting.get_solo_dict()},
    )
