from functools import wraps
import json
import os

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db.models import Count, F, Max, Q
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from .forms import SongForm, validate_uploaded_sheet
from .models import ALLOWED_SHEET_EXTENSIONS, SheetMusic, Song
from .services.sheet_scanner import SheetScanError, get_gemini_api_key, scan_song_sheet


def _is_ajax(request):
    return (
        request.headers.get('x-requested-with') == 'XMLHttpRequest'
        or 'application/json' in request.headers.get('accept', '')
    )


def ajax_or_login_required(view_func):
    """Return 403 JSON for unauthenticated AJAX requests; redirect via @login_required otherwise."""
    @wraps(view_func)
    def _wrapped(request, *args, **kwargs):
        if not request.user.is_authenticated and _is_ajax(request):
            return JsonResponse({'ok': False, 'error': '로그인이 필요합니다.'}, status=403)
        return login_required(view_func)(request, *args, **kwargs)

    return _wrapped


def api_login_required(view_func):
    """Always return 403 JSON when unauthenticated (for pure AJAX/Fetch endpoints)."""
    @wraps(view_func)
    def _wrapped(request, *args, **kwargs):
        if not request.user.is_authenticated:
            return JsonResponse({'ok': False, 'error': '로그인이 필요합니다.'}, status=403)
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
        'url': sheet.file.url if sheet.file else '',
        'filename': sheet.filename,
        'is_pdf': sheet.is_pdf(),
        'is_image': sheet.is_image(),
        'uploaded_at': sheet.uploaded_at.strftime('%Y-%m-%d %H:%M'),
    }


def _get_playlist_stats():
    return {
        'total': Song.objects.count(),
        'with_sheets': Song.objects.annotate(sc=Count('sheets')).filter(sc__gt=0).count(),
        'ready': Song.objects.filter(status=Song.Status.READY).count(),
        'setlist': Song.objects.filter(is_setlist=True).count(),
    }


# ---------------------------------------------------------------------------
# Public Read-Only Views
# ---------------------------------------------------------------------------

def song_list(request):
    songs = Song.objects.annotate(sheet_count=Count('sheets'))

    q = request.GET.get('q', '').strip()
    genre = request.GET.get('genre', 'ALL').strip().upper() or 'ALL'
    category = request.GET.get('category', 'ALL').strip().upper() or 'ALL'
    status = request.GET.get('status', 'ALL').strip().upper() or 'ALL'
    has_sheets = request.GET.get('has_sheets', '') == '1'
    setlist = request.GET.get('setlist', '') == '1'
    sort = request.GET.get('sort', 'number').strip() or 'number'

    valid_genres = set(dict(Song.Genre.choices).keys())
    if genre != 'ALL' and genre != 'UNSET' and genre not in valid_genres:
        genre = 'ALL'

    has_active_filter = bool(
        q or genre != 'ALL' or category != 'ALL' or status != 'ALL' or has_sheets or setlist
    )

    if q:
        songs = songs.filter(Q(title__icontains=q) | Q(artist__icontains=q))
    if genre == 'UNSET':
        songs = songs.filter(genre='')
    elif genre in valid_genres:
        songs = songs.filter(genre=genre)
    if category != 'ALL':
        requested_parts = [p.strip() for p in category.split(',') if p.strip() in ('PIANO', 'BAND', 'VOCAL')]
        if requested_parts:
            matching_codes = [
                code
                for code, parts in Song.CATEGORY_PARTS_MAP.items()
                if all(part in parts for part in requested_parts)
            ]
            songs = songs.filter(category__in=matching_codes)
    valid_statuses = set(dict(Song.Status.choices).keys())
    if status in valid_statuses:
        songs = songs.filter(status=status)
    if has_sheets:
        songs = songs.filter(sheet_count__gt=0)
    if setlist:
        songs = songs.filter(is_setlist=True)

    if sort == 'title':
        songs = songs.order_by('title', 'id')
    elif sort == 'artist':
        songs = songs.order_by('artist', 'title', 'id')
    elif sort == 'updated':
        songs = songs.order_by('-updated_at', 'id')
    else:
        sort = 'number'
        songs = songs.order_by(F('number').asc(nulls_last=True), 'title', 'id')

    context = {
        'songs': songs,
        'stats': _get_playlist_stats(),
        'server_filtered': has_active_filter,
        'initial_filters': {
            'q': q,
            'genre': genre,
            'category': category,
            'status': status,
            'has_sheets': has_sheets,
            'setlist': setlist,
            'sort': sort,
        },
        'categories': Song.Category.choices,
        'genres': Song.Genre.choices,
        'statuses': Song.Status.choices,
    }
    return render(request, 'playlist/song_list.html', context)


def song_detail(request, pk):
    song = get_object_or_404(Song.objects.prefetch_related('sheets'), pk=pk)
    sheets = list(song.sheets.all())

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
        'sheets_json_data': [_serialize_sheet(s) for s in sheets],
        'image_sheets': [s for s in sheets if s.is_image()],
        'pdf_sheets': [s for s in sheets if s.is_pdf()],
        'prev_song_id': prev_song_id,
        'next_song_id': next_song_id,
        'statuses': Song.Status.choices,
        'allowed_extensions': ', '.join(ext.upper() for ext in ALLOWED_SHEET_EXTENSIONS),
    }
    return render(request, 'playlist/song_detail.html', context)


# ---------------------------------------------------------------------------
# Admin-Only Song CRUD Views (@login_required)
# ---------------------------------------------------------------------------

@login_required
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


@login_required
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


@login_required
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
            'stats': _get_playlist_stats(),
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
        return redirect(request.POST.get('next') or song.get_absolute_url())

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
    return redirect(request.POST.get('next') or song.get_absolute_url())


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
        try:
            order_val = int(order_raw)
            if order_val >= 1:
                sheet.order = order_val
        except (TypeError, ValueError):
            if _is_ajax(request):
                return JsonResponse({'ok': False, 'error': '순서는 1 이상의 숫자여야 합니다.'}, status=400)
            messages.error(request, '표시 순서는 1 이상의 숫자로 입력해 주세요.')
            return redirect(request.POST.get('next') or song.get_absolute_url())

    sheet.save()
    song.save(update_fields=['updated_at'])

    if _is_ajax(request):
        return JsonResponse({'ok': True, 'sheet': _serialize_sheet(sheet)})

    messages.success(request, f'"{sheet.label}" 악보 정보가 수정되었습니다.')
    return redirect(request.POST.get('next') or song.get_absolute_url())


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
    return redirect(request.POST.get('next') or song.get_absolute_url())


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
    return redirect(request.POST.get('next') or song.get_absolute_url())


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
