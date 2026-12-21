import json
import os

from django.contrib import messages
from django.db.models import Count, F, Max
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from .forms import SongForm, is_allowed_sheet_file
from .models import ALLOWED_SHEET_EXTENSIONS, SheetMusic, Song


def _is_ajax(request):
    return (
        request.headers.get('x-requested-with') == 'XMLHttpRequest'
        or 'application/json' in request.headers.get('accept', '')
    )


def _save_uploaded_sheets(song, files, labels=None, fallback_label=''):
    """Save multiple uploaded sheet music files to a song and return (created, rejected)."""
    labels = labels or []
    max_order = song.sheets.aggregate(m=Max('order'))['m'] or 0
    created = []
    rejected = []

    for idx, uploaded_file in enumerate(files):
        if not is_allowed_sheet_file(uploaded_file):
            rejected.append(uploaded_file.name)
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
        # Touch Song.updated_at so "최근 수정순" reflects newly added sheets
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


def song_list(request):
    songs = (
        Song.objects.annotate(sheet_count=Count('sheets'))
        .order_by(F('number').asc(nulls_last=True), 'title', 'id')
    )

    total_count = Song.objects.count()
    with_sheets_count = (
        Song.objects.annotate(sc=Count('sheets')).filter(sc__gt=0).count()
    )
    ready_count = Song.objects.filter(status=Song.Status.READY).count()
    setlist_count = Song.objects.filter(is_setlist=True).count()

    context = {
        'songs': songs,
        'stats': {
            'total': total_count,
            'with_sheets': with_sheets_count,
            'ready': ready_count,
            'setlist': setlist_count,
        },
        'initial_filters': {
            'q': request.GET.get('q', '').strip(),
            'category': request.GET.get('category', 'ALL').upper(),
            'status': request.GET.get('status', 'ALL').upper(),
            'has_sheets': request.GET.get('has_sheets', '') == '1',
            'setlist': request.GET.get('setlist', '') == '1',
            'sort': request.GET.get('sort', 'number'),
        },
        'categories': Song.Category.choices,
        'statuses': Song.Status.choices,
    }
    return render(request, 'playlist/song_list.html', context)


def song_detail(request, pk):
    song = get_object_or_404(Song.objects.prefetch_related('sheets'), pk=pk)
    sheets = list(song.sheets.all())

    # Previous / Next song navigation based on default ordering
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
                    f'지원하지 않는 파일 형식은 제외되었습니다: {", ".join(rejected)}',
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
                    f'지원하지 않는 파일 형식은 제외되었습니다: {", ".join(rejected)}',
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
        return JsonResponse(
            {
                'ok': len(created) > 0,
                'created': [_serialize_sheet(s) for s in created],
                'rejected': rejected,
                'sheet_count': song.sheets.count(),
            },
            status=200 if created else 400,
        )

    if created:
        messages.success(request, f'악보 {len(created)}개가 업로드되었습니다.')
    if rejected:
        messages.warning(
            request,
            f'지원하지 않는 파일 형식(PDF/PNG/JPG/JPEG/WEBP만 가능): {", ".join(rejected)}',
        )
    return redirect(request.POST.get('next') or song.get_absolute_url())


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
