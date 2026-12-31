import io
import json
import shutil
import subprocess
import tempfile
import urllib.error
from datetime import timedelta
from html.parser import HTMLParser
from pathlib import Path
from unittest import skipUnless
from unittest.mock import MagicMock, patch

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.db.utils import OperationalError
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from playlist.models import MAX_SHEET_FILE_SIZE, OverlaySetting, SheetMusic, SiteSetting, Song, SongRequest, validate_sheet_file
from playlist.services.chzzk import check_chzzk_live, get_live_state, invalidate_chzzk_cache
from playlist.services.sheet_scanner import (
    SheetScanError,
    extract_first_sheet_bytes,
    get_gemini_model,
    scan_sheet_with_gemini,
)
from playlist.templatetags.playlist_extras import linkify_memo

User = get_user_model()


@override_settings(MEDIA_ROOT=tempfile.mkdtemp())
class PlaylistAppTests(TestCase):
    def _close_stream(self, response):
        """Close FileResponse OS handles without triggering close_old_connections mid-TestCase on PostgreSQL."""
        from django.core import signals
        from django.db import close_old_connections

        signals.request_finished.disconnect(close_old_connections)
        try:
            response.close()
        finally:
            signals.request_finished.connect(close_old_connections)

    def setUp(self):
        self.admin_user = User.objects.create_superuser(
            username='admin',
            email='admin@example.com',
            password='strong-test-password-123',
        )

    def test_seed_songs_command_idempotent(self):
        call_command('seed_songs')
        self.assertEqual(Song.objects.count(), 2)

        # Running twice should not create duplicates
        call_command('seed_songs')
        self.assertEqual(Song.objects.count(), 2)

        first = Song.objects.get(number=1)
        second = Song.objects.get(number=2)
        self.assertEqual(first.title, 'Canon in D (Sample)')
        self.assertEqual(first.artist, 'Johann Pachelbel')
        self.assertEqual(second.title, 'Autumn Leaves (Sample)')
        self.assertEqual(second.artist, 'Jazz Standard')

    def test_anonymous_read_only_and_permission_blocks(self):
        song = Song.objects.create(
            number=1,
            title='Lemon',
            artist='Yonezu Kenshi',
            is_setlist=True,
        )
        png_file = SimpleUploadedFile('score.png', b'\x89PNG\r\n\x1a\n', content_type='image/png')
        sheet = SheetMusic.objects.create(song=song, label='피아노 솔로', file=png_file, order=1)

        # Public read-only pages accessible
        list_resp = self.client.get(reverse('playlist:song_list'))
        self.assertEqual(list_resp.status_code, 200)
        self.assertContains(list_resp, '관리자 로그인')
        self.assertNotContains(list_resp, '새 곡 추가')
        self.assertNotContains(list_resp, 'bulk-action-bar')
        self.assertNotContains(list_resp, 'bulk-select-all-top-btn')
        self.assertNotContains(list_resp, 'bulk-select-all-floating-btn')
        self.assertNotContains(list_resp, 'bulk-invert-btn')
        self.assertNotContains(list_resp, 'song-select-cb')
        self.assertNotContains(list_resp, 'data-toggle-setlist')

        detail_resp = self.client.get(reverse('playlist:song_detail', args=[song.pk]))
        self.assertEqual(detail_resp.status_code, 200)
        self.assertContains(detail_resp, '셋리스트 선정됨')
        # Anonymous users must NOT see any sheet traces in DOM / HTML source
        self.assertNotContains(detail_resp, '악보')
        self.assertNotContains(detail_resp, 'sheet-viewer-section')
        self.assertNotContains(detail_resp, 'sheet-upload-section')
        self.assertNotContains(detail_resp, 'song-sheets-data')
        self.assertNotContains(detail_resp, '/sheets/')
        self.assertNotContains(detail_resp, 'score.png')
        self.assertNotContains(detail_resp, '연주 모드')
        self.assertNotContains(detail_resp, 'open-delete-song-modal')
        self.assertNotContains(detail_resp, 'data-toggle-setlist')

        # Main list also hides all sheet traces from anonymous users
        self.assertNotContains(list_resp, '악보 보유 곡')
        self.assertNotContains(list_resp, '악보 있음')
        self.assertNotContains(list_resp, 'data-sheets=')
        self.assertNotContains(list_resp, 'badge-sheet')

        # Direct protected sheet file URL returns 404 (stealth) for anonymous users
        self.assertEqual(
            self.client.get(reverse('playlist:sheet_file', args=[sheet.pk])).status_code,
            404,
        )

        # Direct edit URLs redirect to /login/
        for url in [
            reverse('playlist:song_create'),
            reverse('playlist:song_edit', args=[song.pk]),
            reverse('playlist:song_delete', args=[song.pk]),
        ]:
            resp = self.client.get(url)
            self.assertEqual(resp.status_code, 302)
            self.assertTrue(resp.url.startswith('/login/'))

        # Non-AJAX POST to sheet upload / bulk update redirects to /login/
        for url in [
            reverse('playlist:sheet_upload', args=[song.pk]),
            reverse('playlist:sheet_update', args=[sheet.pk]),
            reverse('playlist:sheet_delete', args=[sheet.pk]),
            reverse('playlist:sheet_bulk_delete', args=[song.pk]),
            reverse('playlist:bulk_update_songs'),
        ]:
            resp = self.client.post(url)
            self.assertEqual(resp.status_code, 302)
            self.assertTrue(resp.url.startswith('/login/'))

        # AJAX / Fetch API requests return 403 JSON instead of login HTML redirect
        for url in [
            reverse('playlist:toggle_setlist', args=[song.pk]),
            reverse('playlist:quick_status', args=[song.pk]),
            reverse('playlist:bulk_update_songs'),
            reverse('playlist:sheet_update', args=[sheet.pk]),
            reverse('playlist:sheet_delete', args=[sheet.pk]),
            reverse('playlist:sheet_bulk_delete', args=[song.pk]),
        ]:
            resp = self.client.post(url, HTTP_X_REQUESTED_WITH='XMLHttpRequest')
            self.assertEqual(resp.status_code, 403)
            self.assertEqual(resp.json()['error'], '로그인이 필요합니다.')

        # Toggle setlist even without AJAX header returns 403 JSON
        plain_toggle = self.client.post(reverse('playlist:toggle_setlist', args=[song.pk]))
        self.assertEqual(plain_toggle.status_code, 403)
        self.assertEqual(plain_toggle.json()['error'], '로그인이 필요합니다.')

    def test_login_logout_and_authenticated_crud(self):
        # Login page renders
        login_get = self.client.get(reverse('playlist:login'))
        self.assertEqual(login_get.status_code, 200)
        self.assertContains(login_get, '관리자 로그인')

        # Log in via POST
        login_post = self.client.post(
            reverse('playlist:login'),
            {'username': 'admin', 'password': 'strong-test-password-123'},
        )
        self.assertRedirects(login_post, '/')

        # Navbar shows admin controls after login
        list_resp = self.client.get(reverse('playlist:song_list'))
        self.assertContains(list_resp, '새 곡 추가')
        self.assertContains(list_resp, '로그아웃')
        self.assertContains(list_resp, 'bulk-action-bar')
        self.assertNotContains(list_resp, '관리자 로그인')

        # Create song
        create_resp = self.client.post(
            reverse('playlist:song_create'),
            {
                'number': 200,
                'title': '테스트 곡',
                'artist': '테스트 아티스트',
                'category': Song.Category.PIANO,
                'status': Song.Status.READY,
                'song_key': 'Cm',
                'bpm': 124,
                'reference_url': 'https://www.youtube.com/watch?v=dQw4w9WgXcQ',
                'memo': '브릿지 전조 주의',
                'is_setlist': True,
            },
        )
        self.assertEqual(create_resp.status_code, 302)
        song = Song.objects.get(title='테스트 곡')
        self.assertEqual(song.bpm, 124)
        self.assertTrue(song.is_setlist)

        # Detail view shows admin upload section
        detail_resp = self.client.get(reverse('playlist:song_detail', args=[song.pk]))
        self.assertEqual(detail_resp.status_code, 200)
        self.assertContains(detail_resp, 'sheet-upload-section')

        # AJAX toggle setlist
        toggle_resp = self.client.post(
            reverse('playlist:toggle_setlist', args=[song.pk]),
            HTTP_X_REQUESTED_WITH='XMLHttpRequest',
        )
        self.assertEqual(toggle_resp.status_code, 200)
        self.assertFalse(toggle_resp.json()['is_setlist'])
        song.refresh_from_db()
        self.assertFalse(song.is_setlist)

        # Edit song
        edit_resp = self.client.post(
            reverse('playlist:song_edit', args=[song.pk]),
            {
                'number': 200,
                'title': '수정된 곡',
                'artist': '테스트 아티스트',
                'category': Song.Category.BAND,
                'status': Song.Status.PRACTICING,
                'song_key': '+2키',
                'bpm': 130,
                'reference_url': '',
                'memo': '수정 메모',
            },
        )
        self.assertEqual(edit_resp.status_code, 302)
        song.refresh_from_db()
        self.assertEqual(song.title, '수정된 곡')
        self.assertEqual(song.category, Song.Category.BAND)

        # Delete song
        del_resp = self.client.post(reverse('playlist:song_delete', args=[song.pk]))
        self.assertEqual(del_resp.status_code, 302)
        self.assertFalse(Song.objects.filter(pk=song.pk).exists())

        # Django 5.x POST logout works
        logout_resp = self.client.post(reverse('playlist:logout'))
        self.assertRedirects(logout_resp, '/')

        # After logout, edit route redirects to login again
        self.assertEqual(self.client.get(reverse('playlist:song_create')).status_code, 302)

    def test_sheet_music_upload_update_delete_and_type_helpers(self):
        self.client.force_login(self.admin_user)
        song = Song.objects.create(title='Lemon', artist='Yonezu Kenshi', number=54)
        pdf_file = SimpleUploadedFile('lemon_score.pdf', b'%PDF-1.4 test', content_type='application/pdf')
        png_file = SimpleUploadedFile('lemon_chords.png', b'\x89PNG\r\n\x1a\n', content_type='image/png')

        upload_resp = self.client.post(
            reverse('playlist:sheet_upload', args=[song.pk]),
            {
                'files': [pdf_file, png_file],
                'labels': ['밴드 스코어', '피아노 코드표'],
            },
        )
        self.assertEqual(upload_resp.status_code, 302)
        sheets = list(song.sheets.all())
        self.assertEqual(len(sheets), 2)
        self.assertTrue(sheets[0].is_pdf())
        self.assertFalse(sheets[0].is_image())
        self.assertTrue(sheets[1].is_image())
        self.assertFalse(sheets[1].is_pdf())

        # Update sheet label & order via AJAX
        update_resp = self.client.post(
            reverse('playlist:sheet_update', args=[sheets[0].pk]),
            {'label': '메인 풀스코어', 'order': 3},
            HTTP_X_REQUESTED_WITH='XMLHttpRequest',
        )
        self.assertEqual(update_resp.status_code, 200)
        sheets[0].refresh_from_db()
        self.assertEqual(sheets[0].label, '메인 풀스코어')
        self.assertEqual(sheets[0].order, 3)

        # Delete sheet via AJAX
        delete_resp = self.client.post(
            reverse('playlist:sheet_delete', args=[sheets[1].pk]),
            HTTP_X_REQUESTED_WITH='XMLHttpRequest',
        )
        self.assertEqual(delete_resp.status_code, 200)
        self.assertEqual(song.sheets.count(), 1)

    def test_bulk_update_songs_updates_db_and_stats(self):
        self.client.force_login(self.admin_user)
        s1 = Song.objects.create(number=1, title='곡1', artist='A', status=Song.Status.PRACTICING, category=Song.Category.BOTH, is_setlist=False)
        s2 = Song.objects.create(number=2, title='곡2', artist='B', status=Song.Status.PLANNED, category=Song.Category.BOTH, is_setlist=False)
        s3 = Song.objects.create(number=3, title='곡3', artist='C', status=Song.Status.PRACTICING, category=Song.Category.BAND, is_setlist=False)

        # Bulk update s1 & s2 status -> READY, category -> PIANO, setlist -> add
        resp = self.client.post(
            reverse('playlist:bulk_update_songs'),
            data=json.dumps({
                'song_ids': [s1.pk, s2.pk],
                'status': Song.Status.READY,
                'category': Song.Category.PIANO,
                'setlist': 'add',
            }),
            content_type='application/json',
            HTTP_X_REQUESTED_WITH='XMLHttpRequest',
        )
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertTrue(data['ok'])
        self.assertEqual(data['updated_count'], 2)
        self.assertEqual(data['stats']['ready'], 2)
        self.assertEqual(data['stats']['setlist'], 2)

        s1.refresh_from_db()
        s2.refresh_from_db()
        s3.refresh_from_db()
        self.assertEqual(s1.status, Song.Status.READY)
        self.assertEqual(s1.category, Song.Category.PIANO)
        self.assertTrue(s1.is_setlist)
        self.assertEqual(s2.status, Song.Status.READY)
        self.assertEqual(s2.category, Song.Category.PIANO)
        self.assertTrue(s2.is_setlist)
        # Unselected song s3 remains unchanged
        self.assertEqual(s3.status, Song.Status.PRACTICING)
        self.assertEqual(s3.category, Song.Category.BAND)
        self.assertFalse(s3.is_setlist)

        # Bulk remove setlist on s1 only
        resp2 = self.client.post(
            reverse('playlist:bulk_update_songs'),
            data=json.dumps({
                'song_ids': [s1.pk],
                'setlist': 'remove',
            }),
            content_type='application/json',
            HTTP_X_REQUESTED_WITH='XMLHttpRequest',
        )
        self.assertEqual(resp2.status_code, 200)
        self.assertEqual(resp2.json()['stats']['setlist'], 1)
        s1.refresh_from_db()
        self.assertFalse(s1.is_setlist)

    def test_select_all_ui_and_sheet_bulk_delete(self):
        self.client.force_login(self.admin_user)
        song = Song.objects.create(number=10, title='테스트 악보 곡', artist='테스터')
        s1 = SheetMusic.objects.create(
            song=song,
            label='악보 1',
            file=SimpleUploadedFile('s1.png', b'\x89PNG\r\n\x1a\n', content_type='image/png'),
            order=1,
        )
        s2 = SheetMusic.objects.create(
            song=song,
            label='악보 2',
            file=SimpleUploadedFile('s2.png', b'\x89PNG\r\n\x1a\n', content_type='image/png'),
            order=2,
        )
        s3 = SheetMusic.objects.create(
            song=song,
            label='악보 3',
            file=SimpleUploadedFile('s3.pdf', b'%PDF-1.4 test', content_type='application/pdf'),
            order=3,
        )

        # Playlist page renders select-all / invert / floating select-all buttons for admin
        list_resp = self.client.get(reverse('playlist:song_list'))
        self.assertEqual(list_resp.status_code, 200)
        self.assertContains(list_resp, 'bulk-select-all-top-btn')
        self.assertContains(list_resp, 'bulk-select-all-floating-btn')
        self.assertContains(list_resp, 'bulk-invert-btn')
        self.assertContains(list_resp, 'bulk-clear-top-btn')

        # Detail & edit pages render sheet select-all controls for admin
        detail_resp = self.client.get(reverse('playlist:song_detail', args=[song.pk]))
        self.assertEqual(detail_resp.status_code, 200)
        self.assertContains(detail_resp, 'data-sheet-select-all')
        self.assertContains(detail_resp, 'data-sheet-bulk-delete')

        edit_resp = self.client.get(reverse('playlist:song_edit', args=[song.pk]))
        self.assertEqual(edit_resp.status_code, 200)
        self.assertContains(edit_resp, 'data-sheet-select-all')
        self.assertContains(edit_resp, 'data-sheet-bulk-delete')

        # Empty sheet_ids returns 400
        empty_resp = self.client.post(
            reverse('playlist:sheet_bulk_delete', args=[song.pk]),
            data=json.dumps({'sheet_ids': []}),
            content_type='application/json',
            HTTP_X_REQUESTED_WITH='XMLHttpRequest',
        )
        self.assertEqual(empty_resp.status_code, 400)

        # Bulk delete s1 and s2 via AJAX JSON
        del_resp = self.client.post(
            reverse('playlist:sheet_bulk_delete', args=[song.pk]),
            data=json.dumps({'sheet_ids': [s1.pk, s2.pk]}),
            content_type='application/json',
            HTTP_X_REQUESTED_WITH='XMLHttpRequest',
        )
        self.assertEqual(del_resp.status_code, 200)
        data = del_resp.json()
        self.assertTrue(data['ok'])
        self.assertEqual(data['deleted_count'], 2)
        self.assertEqual(set(data['deleted_ids']), {s1.pk, s2.pk})
        self.assertEqual(data['sheet_count'], 1)
        self.assertEqual(list(song.sheets.values_list('pk', flat=True)), [s3.pk])

    def test_hidden_admin_url(self):
        # Default /admin/ must be disabled (404)
        self.assertEqual(self.client.get('/admin/').status_code, 404)
        self.assertEqual(self.client.get('/admin/login/').status_code, 404)

        # Configured ADMIN_URL must remain accessible
        admin_resp = self.client.get(f'/{settings.ADMIN_URL}')
        self.assertIn(admin_resp.status_code, (200, 302))

    def test_sheet_file_validator_and_upload_enforcement(self):
        # Uppercase allowed extensions should pass
        validate_sheet_file(SimpleUploadedFile('score.PDF', b'%PDF-1.4', content_type='application/pdf'))
        validate_sheet_file(SimpleUploadedFile('chart.PNG', b'\x89PNG\r\n\x1a\n', content_type='image/png'))

        # Disallowed extensions must raise Korean ValidationError
        for bad_name in ('malware.exe', 'notes.txt', 'script.php'):
            with self.assertRaises(ValidationError) as ctx:
                validate_sheet_file(SimpleUploadedFile(bad_name, b'bad'))
            self.assertIn('지원하지 않는 파일 형식', ' '.join(ctx.exception.messages))

        # File larger than 15MB must raise Korean ValidationError
        class OversizedFile:
            name = 'huge_score.pdf'
            size = MAX_SHEET_FILE_SIZE + 1

        with self.assertRaises(ValidationError) as ctx:
            validate_sheet_file(OversizedFile())
        self.assertIn('15MB', ' '.join(ctx.exception.messages))

        # Upload view enforces both extension & 15MB limit
        self.client.force_login(self.admin_user)
        song = Song.objects.create(number=99, title='검증 테스트 곡', artist='테스터')

        bad_ext_file = SimpleUploadedFile('danger.exe', b'MZ', content_type='application/octet-stream')
        resp_ext = self.client.post(
            reverse('playlist:sheet_upload', args=[song.pk]),
            {'files': [bad_ext_file]},
            HTTP_X_REQUESTED_WITH='XMLHttpRequest',
        )
        self.assertEqual(resp_ext.status_code, 400)
        self.assertIn('지원하지 않는 파일 형식', resp_ext.json()['error'])
        self.assertEqual(song.sheets.count(), 0)

        oversized_upload = SimpleUploadedFile(
            'too_big.pdf',
            b'0' * (MAX_SHEET_FILE_SIZE + 1),
            content_type='application/pdf',
        )
        resp_size = self.client.post(
            reverse('playlist:sheet_upload', args=[song.pk]),
            {'files': [oversized_upload]},
            HTTP_X_REQUESTED_WITH='XMLHttpRequest',
        )
        self.assertEqual(resp_size.status_code, 400)
        self.assertIn('15MB', resp_size.json()['error'])
        self.assertEqual(song.sheets.count(), 0)

        # Regular POST with invalid file returns redirect and error message
        resp_post = self.client.post(
            reverse('playlist:sheet_upload', args=[song.pk]),
            {'files': [SimpleUploadedFile('bad.txt', b'hi', content_type='text/plain')]},
            follow=True,
        )
        self.assertEqual(resp_post.status_code, 200)
        self.assertContains(resp_post, '지원하지 않는 파일 형식')
        self.assertEqual(song.sheets.count(), 0)

    def test_multi_category_selection_badges_and_bulk_update(self):
        self.client.force_login(self.admin_user)

        # Create song with Piano + Vocal
        resp_pv = self.client.post(
            reverse('playlist:song_create'),
            {
                'number': 301,
                'title': '피아노보컬 곡',
                'artist': '아티스트1',
                'category_parts': ['PIANO', 'VOCAL'],
                'status': Song.Status.PRACTICING,
            },
        )
        self.assertEqual(resp_pv.status_code, 302)
        pv_song = Song.objects.get(title='피아노보컬 곡')
        self.assertEqual(pv_song.category, Song.Category.PIANO_VOCAL)
        self.assertEqual(pv_song.category_parts_csv, 'PIANO,VOCAL')
        self.assertEqual(pv_song.category_badges, [('PIANO', 'Piano'), ('VOCAL', 'Vocal')])

        # List & detail pages render both badges
        list_resp = self.client.get(reverse('playlist:song_list'))
        self.assertContains(list_resp, 'data-category-parts="PIANO,VOCAL"')
        detail_resp = self.client.get(reverse('playlist:song_detail', args=[pv_song.pk]))
        self.assertContains(detail_resp, 'badge-cat-PIANO')
        self.assertContains(detail_resp, 'badge-cat-VOCAL')

        # Edit song to Band + Vocal
        self.client.post(
            reverse('playlist:song_edit', args=[pv_song.pk]),
            {
                'number': 301,
                'title': '피아노보컬 곡',
                'artist': '아티스트1',
                'category_parts': ['BAND', 'VOCAL'],
                'status': Song.Status.READY,
            },
        )
        pv_song.refresh_from_db()
        self.assertEqual(pv_song.category, Song.Category.BAND_VOCAL)
        self.assertEqual(pv_song.category_parts_csv, 'BAND,VOCAL')

        # Edit song to Piano + Band + Vocal (ALL)
        self.client.post(
            reverse('playlist:song_edit', args=[pv_song.pk]),
            {
                'number': 301,
                'title': '피아노보컬 곡',
                'artist': '아티스트1',
                'category_parts': ['PIANO', 'BAND', 'VOCAL'],
                'status': Song.Status.READY,
            },
        )
        pv_song.refresh_from_db()
        self.assertEqual(pv_song.category, Song.Category.ALL)
        self.assertEqual(pv_song.category_parts_csv, 'PIANO,BAND,VOCAL')
        self.assertEqual(pv_song.category_badges, [('BOTH', 'Piano & Band'), ('VOCAL', 'Vocal')])

        # Submitting no category parts or legacy category shows Korean error
        bad_resp = self.client.post(
            reverse('playlist:song_create'),
            {
                'number': 302,
                'title': '카테고리 없음',
                'artist': '테스터',
                'status': Song.Status.PLANNED,
            },
        )
        self.assertEqual(bad_resp.status_code, 200)
        self.assertContains(bad_resp, '최소 하나의 연주 파트')

        # Bulk update to PIANO_VOCAL returns parts and badges JSON
        bulk_resp = self.client.post(
            reverse('playlist:bulk_update_songs'),
            data=json.dumps({
                'song_ids': [pv_song.pk],
                'category': Song.Category.PIANO_VOCAL,
            }),
            content_type='application/json',
            HTTP_X_REQUESTED_WITH='XMLHttpRequest',
        )
        self.assertEqual(bulk_resp.status_code, 200)
        applied = bulk_resp.json()['applied']
        self.assertEqual(applied['category'], 'PIANO_VOCAL')
        self.assertEqual(applied['category_parts'], 'PIANO,VOCAL')
        self.assertEqual(
            applied['category_badges'],
            [{'code': 'PIANO', 'label': 'Piano'}, {'code': 'VOCAL', 'label': 'Vocal'}],
        )

    def test_linkify_memo_filter_and_xss_safety(self):
        raw = (
            '유튜브 참고: https://www.youtube.com/watch?v=abc123.\n'
            'HTTP 링크: http://example.com/score?a=1&b=2)\n'
            'WWW 링크: www.google.com, 확인!\n'
            '<script>alert("xss")</script>'
        )
        html = str(linkify_memo(raw))
        self.assertIn(
            '<a href="https://www.youtube.com/watch?v=abc123" target="_blank" rel="noopener noreferrer" class="memo-link">https://www.youtube.com/watch?v=abc123</a>.',
            html,
        )
        self.assertIn(
            '<a href="http://example.com/score?a=1&amp;b=2" target="_blank" rel="noopener noreferrer" class="memo-link">http://example.com/score?a=1&amp;b=2</a>)',
            html,
        )
        self.assertIn(
            '<a href="https://www.google.com" target="_blank" rel="noopener noreferrer" class="memo-link">www.google.com</a>,',
            html,
        )
        self.assertIn('<br>', html)
        self.assertNotIn('<script>', html)
        self.assertIn('&lt;script&gt;alert(&quot;xss&quot;)&lt;/script&gt;', html)
        self.assertEqual(linkify_memo(''), '')

    def test_song_detail_memo_links_and_pdf_viewer_markup(self):
        song = Song.objects.create(
            number=400,
            title='PDF 테스트 곡',
            artist='테스터',
            memo='인트로 참고 https://youtu.be/test123\n브릿지: www.example.com/sheet\n<b>굵게아님</b>',
        )
        pdf_file = SimpleUploadedFile('test_score.pdf', b'%PDF-1.4 test', content_type='application/pdf')
        SheetMusic.objects.create(song=song, label='풀 스코어', file=pdf_file, order=1)

        resp = self.client.get(reverse('playlist:song_detail', args=[song.pk]))
        self.assertEqual(resp.status_code, 200)

        # Auto-linked memo + linebreaks + XSS escape (visible to everyone)
        self.assertContains(
            resp,
            '<a href="https://youtu.be/test123" target="_blank" rel="noopener noreferrer" class="memo-link">https://youtu.be/test123</a>',
        )
        self.assertContains(
            resp,
            '<a href="https://www.example.com/sheet" target="_blank" rel="noopener noreferrer" class="memo-link">www.example.com/sheet</a>',
        )
        self.assertContains(resp, '<br>')
        self.assertNotContains(resp, '<b>굵게아님</b>')
        self.assertContains(resp, '&lt;b&gt;굵게아님&lt;/b&gt;')

        # Anonymous cannot see PDF viewer markup
        self.assertNotContains(resp, 'data-pdf-viewer')
        self.assertNotContains(resp, 'pdfjs-dist@3.11.174/build/pdf.min.js')

        # Approved user / admin sees PDF.js CDN & custom viewer controls
        self.client.force_login(self.admin_user)
        resp_auth = self.client.get(reverse('playlist:song_detail', args=[song.pk]))
        self.assertContains(resp_auth, 'pdfjs-dist@3.11.174/build/pdf.min.js')
        self.assertContains(resp_auth, 'data-pdf-viewer')
        self.assertContains(resp_auth, 'data-pdf-mode="single"')
        self.assertContains(resp_auth, 'data-pdf-mode="spread"')
        self.assertContains(resp_auth, 'data-pdf-mode="vertical"')
        self.assertContains(resp_auth, 'perf-pdf-mode-group')
        self.assertContains(resp_auth, '새 탭 전체화면')
        self.assertContains(resp_auth, '다운로드')

    def _make_sample_pdf_bytes(self, num_pages=2):
        from pypdf import PdfWriter

        writer = PdfWriter()
        for _ in range(num_pages):
            writer.add_blank_page(width=595, height=842)
        buf = io.BytesIO()
        writer.write(buf)
        return buf.getvalue()

    def test_ai_scan_permissions_and_pdf_extraction(self):
        from pypdf import PdfReader

        song = Song.objects.create(number=500, title='AI 스캔 권한 곡', artist='테스터')
        pdf_file = SimpleUploadedFile('sample.pdf', self._make_sample_pdf_bytes(num_pages=2), content_type='application/pdf')
        SheetMusic.objects.create(song=song, label='기본 악보', file=pdf_file, order=1)

        # Unauthenticated requests blocked with 403 JSON
        resp_single = self.client.post(reverse('playlist:scan_song_sheet', args=[song.pk]))
        self.assertEqual(resp_single.status_code, 403)
        self.assertEqual(resp_single.json()['error'], '로그인이 필요합니다.')

        resp_bulk = self.client.post(reverse('playlist:bulk_scan_songs'))
        self.assertEqual(resp_bulk.status_code, 403)
        self.assertEqual(resp_bulk.json()['error'], '로그인이 필요합니다.')

        # pypdf extracts ONLY page 1 as a valid single-page PDF byte stream
        extracted_bytes, mime_type = extract_first_sheet_bytes(song)
        self.assertEqual(mime_type, 'application/pdf')
        self.assertTrue(extracted_bytes.startswith(b'%PDF-'))
        extracted_reader = PdfReader(io.BytesIO(extracted_bytes))
        self.assertEqual(len(extracted_reader.pages), 1)

        # Image sheet returns original bytes with matching MIME type
        img_song = Song.objects.create(number=509, title='이미지 악보 곡', artist='테스터')
        png_bytes = b'\x89PNG\r\n\x1a\nfake'
        SheetMusic.objects.create(
            song=img_song,
            label='이미지 악보',
            file=SimpleUploadedFile('chart.png', png_bytes, content_type='image/png'),
            order=1,
        )
        got_img, img_mime = extract_first_sheet_bytes(img_song)
        self.assertEqual(img_mime, 'image/png')
        self.assertEqual(got_img, png_bytes)

    @patch('playlist.views.scan_song_sheet')
    def test_single_ai_scan_once_limit_and_ui_state(self, mock_scan):
        mock_scan.return_value = {'bpm': 83, 'key': 'G'}
        self.client.force_login(self.admin_user)

        song = Song.objects.create(number=501, title='단건 스캔 곡', artist='테스터')
        pdf_file = SimpleUploadedFile('single.pdf', self._make_sample_pdf_bytes(), content_type='application/pdf')
        SheetMusic.objects.create(song=song, label='피아노 악보', file=pdf_file, order=1)

        # Before scan: active scan button shown
        detail_before = self.client.get(reverse('playlist:song_detail', args=[song.pk]))
        self.assertContains(detail_before, 'AI 악보 스캔')
        self.assertNotContains(detail_before, 'AI 스캔 완료')

        # First scan succeeds
        resp = self.client.post(
            reverse('playlist:scan_song_sheet', args=[song.pk]),
            HTTP_X_REQUESTED_WITH='XMLHttpRequest',
        )
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertEqual(data['bpm'], 83)
        self.assertEqual(data['key'], 'G')
        self.assertTrue(data['updated'])
        self.assertTrue(data['is_ai_scanned'])
        self.assertEqual(mock_scan.call_count, 1)

        song.refresh_from_db()
        self.assertEqual(song.bpm, 83)
        self.assertEqual(song.song_key, 'G')
        self.assertTrue(song.is_ai_scanned)

        # After scan: button disabled with completed label
        detail_after = self.client.get(reverse('playlist:song_detail', args=[song.pk]))
        self.assertContains(detail_after, 'AI 스캔 완료')
        self.assertContains(detail_after, 'disabled')

        # Second direct POST blocked with 400 and does NOT call Gemini again
        resp_again = self.client.post(
            reverse('playlist:scan_song_sheet', args=[song.pk]),
            HTTP_X_REQUESTED_WITH='XMLHttpRequest',
        )
        self.assertEqual(resp_again.status_code, 400)
        self.assertIn('이미 AI 스캔이 완료된 곡입니다.', resp_again.json()['error'])
        self.assertEqual(mock_scan.call_count, 1)

    @patch('playlist.views.scan_song_sheet')
    def test_single_ai_scan_failure_does_not_mark_scanned(self, mock_scan):
        mock_scan.side_effect = SheetScanError('Gemini API 네트워크 오류', status_code=502)
        self.client.force_login(self.admin_user)

        song = Song.objects.create(number=502, title='실패 테스트 곡', artist='테스터')
        pdf_file = SimpleUploadedFile('fail.pdf', self._make_sample_pdf_bytes(), content_type='application/pdf')
        SheetMusic.objects.create(song=song, label='기본 악보', file=pdf_file, order=1)

        resp = self.client.post(
            reverse('playlist:scan_song_sheet', args=[song.pk]),
            HTTP_X_REQUESTED_WITH='XMLHttpRequest',
        )
        self.assertEqual(resp.status_code, 502)
        self.assertFalse(resp.json()['ok'])
        song.refresh_from_db()
        self.assertFalse(song.is_ai_scanned)

    @patch('playlist.views.get_gemini_api_key', return_value='fake-valid-key')
    @patch('playlist.views.scan_song_sheet')
    def test_bulk_ai_scan_skips_scanned_and_only_fills_empty(self, mock_scan, mock_key):
        mock_scan.return_value = {'bpm': 120, 'key': 'Em'}
        self.client.force_login(self.admin_user)

        # Already scanned song -> must be skipped
        s_done = Song.objects.create(number=510, title='완료 곡', artist='A', is_ai_scanned=True)
        SheetMusic.objects.create(
            song=s_done,
            label='악보',
            file=SimpleUploadedFile('done.pdf', self._make_sample_pdf_bytes(), content_type='application/pdf'),
        )

        # Unscanned song with existing BPM -> only empty song_key should be filled
        s_partial = Song.objects.create(number=511, title='부분 입력 곡', artist='B', bpm=96, song_key='', is_ai_scanned=False)
        SheetMusic.objects.create(
            song=s_partial,
            label='악보',
            file=SimpleUploadedFile('partial.pdf', self._make_sample_pdf_bytes(), content_type='application/pdf'),
        )

        # Unscanned song with NO sheet -> skipped safely
        s_nosheet = Song.objects.create(number=512, title='악보 없는 곡', artist='C', is_ai_scanned=False)

        resp = self.client.post(
            reverse('playlist:bulk_scan_songs'),
            data=json.dumps({'song_ids': [s_done.pk, s_partial.pk, s_nosheet.pk]}),
            content_type='application/json',
            HTTP_X_REQUESTED_WITH='XMLHttpRequest',
        )
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertTrue(data['ok'])
        self.assertEqual(data['scanned_count'], 1)
        self.assertEqual(data['skipped_scanned_count'], 1)
        self.assertEqual(data['skipped_no_sheet_count'], 1)
        self.assertIn('1곡 스캔 완료', data['message'])
        self.assertIn('1곡은 이미 스캔되어 건너뜀', data['message'])
        self.assertEqual(mock_scan.call_count, 1)

        s_partial.refresh_from_db()
        self.assertEqual(s_partial.bpm, 96)  # existing BPM preserved
        self.assertEqual(s_partial.song_key, 'Em')  # empty key filled
        self.assertTrue(s_partial.is_ai_scanned)

        s_nosheet.refresh_from_db()
        self.assertFalse(s_nosheet.is_ai_scanned)

    @patch('google.genai.Client')
    def test_gemini_helium_model_and_thinking_level_low(self, mock_client_cls):
        mock_response = type('Resp', (), {'text': '{"bpm": 108, "key": "Bb"}'})()
        mock_generate = mock_client_cls.return_value.models.generate_content
        mock_generate.return_value = mock_response

        self.assertEqual(get_gemini_model(), 'gemini-helium')
        result = scan_sheet_with_gemini(b'%PDF-1.4 fake', mime_type='application/pdf', api_key='fake-key')
        self.assertEqual(result, {'bpm': 108, 'key': 'Bb'})

        _, kwargs = mock_generate.call_args
        self.assertEqual(kwargs['model'], 'gemini-helium')
        self.assertEqual(kwargs['config'].thinking_config.thinking_level.value, 'LOW')
        self.assertEqual(kwargs['contents'][0].inline_data.mime_type, 'application/pdf')

    def test_genre_filtering_form_detail_and_bulk_update(self):
        self.client.force_login(self.admin_user)

        # Create song with KPOP genre via form
        create_resp = self.client.post(
            reverse('playlist:song_create'),
            {
                'number': 601,
                'title': '밤양갱',
                'artist': '비비',
                'category_parts': ['PIANO', 'VOCAL'],
                'genre': Song.Genre.KPOP,
                'status': Song.Status.READY,
            },
        )
        self.assertEqual(create_resp.status_code, 302)
        s_kpop = Song.objects.get(title='밤양갱')
        self.assertEqual(s_kpop.genre, Song.Genre.KPOP)

        # Create JPOP, POP, and unset songs
        s_jpop = Song.objects.create(number=602, title='Lemon', artist='Yonezu Kenshi', genre=Song.Genre.JPOP, status=Song.Status.READY)
        s_pop = Song.objects.create(number=603, title='Everglow', artist='Coldplay', genre=Song.Genre.POP, status=Song.Status.PRACTICING)
        s_unset = Song.objects.create(number=604, title='미분류 곡', artist='알수없음', genre='', status=Song.Status.PLANNED)

        # Detail page displays genre badge & tile (and '미분류' when unset)
        detail_kpop = self.client.get(reverse('playlist:song_detail', args=[s_kpop.pk]))
        self.assertContains(detail_kpop, 'badge-genre-KPOP')
        self.assertContains(detail_kpop, 'K-POP')
        detail_unset = self.client.get(reverse('playlist:song_detail', args=[s_unset.pk]))
        self.assertContains(detail_unset, '미분류')

        # GET genre filtering works accurately
        r_kpop = self.client.get(reverse('playlist:song_list'), {'genre': 'KPOP'})
        self.assertEqual(list(r_kpop.context['songs']), [s_kpop])

        r_jpop = self.client.get(reverse('playlist:song_list'), {'genre': 'JPOP'})
        self.assertEqual(list(r_jpop.context['songs']), [s_jpop])

        r_unset = self.client.get(reverse('playlist:song_list'), {'genre': 'UNSET'})
        self.assertEqual(list(r_unset.context['songs']), [s_unset])

        # Combined filter: genre + q + status
        r_combo = self.client.get(reverse('playlist:song_list'), {'genre': 'JPOP', 'q': 'Lem', 'status': 'READY'})
        self.assertEqual(list(r_combo.context['songs']), [s_jpop])

        # Bulk update genre to POP and then unset
        bulk_resp = self.client.post(
            reverse('playlist:bulk_update_songs'),
            data=json.dumps({
                'song_ids': [s_kpop.pk, s_unset.pk],
                'genre': Song.Genre.POP,
            }),
            content_type='application/json',
            HTTP_X_REQUESTED_WITH='XMLHttpRequest',
        )
        self.assertEqual(bulk_resp.status_code, 200)
        bdata = bulk_resp.json()
        self.assertEqual(bdata['applied']['genre'], 'POP')
        self.assertEqual(bdata['applied']['genre_display'], 'POP')
        self.assertIn('POP', bdata['message'])
        s_kpop.refresh_from_db()
        s_unset.refresh_from_db()
        self.assertEqual(s_kpop.genre, Song.Genre.POP)
        self.assertEqual(s_unset.genre, Song.Genre.POP)

        bulk_clear = self.client.post(
            reverse('playlist:bulk_update_songs'),
            data=json.dumps({'song_ids': [s_unset.pk], 'genre': 'UNSET'}),
            content_type='application/json',
            HTTP_X_REQUESTED_WITH='XMLHttpRequest',
        )
        self.assertEqual(bulk_clear.status_code, 200)
        self.assertEqual(bulk_clear.json()['applied']['genre'], '')
        self.assertIn('미분류', bulk_clear.json()['message'])
        s_unset.refresh_from_db()
        self.assertEqual(s_unset.genre, '')

    def test_sheet_approval_stealth_and_protected_streaming(self):
        song = Song.objects.create(number=700, title='비공개 테스트 곡', artist='테스터')
        sheet = SheetMusic.objects.create(
            song=song,
            label='시크릿 파일',
            file=SimpleUploadedFile('top_secret_score.pdf', b'%PDF-1.4 secret', content_type='application/pdf'),
        )
        file_url = reverse('playlist:sheet_file', args=[sheet.pk])

        # Unapproved regular user cannot see sheets and receives 404 on file URL
        viewer = User.objects.create_user(username='viewer', password='viewer-password-123')
        self.client.force_login(viewer)
        resp_unapproved = self.client.get(reverse('playlist:song_detail', args=[song.pk]))
        self.assertEqual(resp_unapproved.status_code, 200)
        self.assertNotContains(resp_unapproved, '악보')
        self.assertNotContains(resp_unapproved, 'top_secret_score.pdf')
        self.assertNotContains(resp_unapproved, '/sheets/')
        self.assertEqual(self.client.get(file_url).status_code, 404)

        # Approved regular user can view & stream sheets, but CANNOT see admin edit controls
        viewer.profile.is_sheet_approved = True
        viewer.profile.save(update_fields=['is_sheet_approved'])
        resp_approved = self.client.get(reverse('playlist:song_detail', args=[song.pk]))
        self.assertEqual(resp_approved.status_code, 200)
        self.assertContains(resp_approved, '인라인 악보 뷰어')
        self.assertContains(resp_approved, file_url)
        self.assertNotContains(resp_approved, 'sheet-upload-section')
        self.assertNotContains(resp_approved, 'ai-scan-sheet-btn')

        stream_resp = self.client.get(file_url)
        self.assertEqual(stream_resp.status_code, 200)
        self.assertEqual(b''.join(stream_resp.streaming_content), b'%PDF-1.4 secret')
        self.assertEqual(stream_resp['Cache-Control'], 'private, no-store')
        self._close_stream(stream_resp)

        # Approved non-staff user is still blocked from editing APIs
        self.assertEqual(self.client.post(reverse('playlist:toggle_setlist', args=[song.pk])).status_code, 403)
        self.assertEqual(self.client.get(reverse('playlist:song_create')).status_code, 403)
        self.assertEqual(self.client.get(reverse('playlist:request_manage')).status_code, 403)

        # Superuser always has access
        self.client.force_login(self.admin_user)
        admin_stream = self.client.get(file_url)
        self.assertEqual(admin_stream.status_code, 200)
        self._close_stream(admin_stream)

    @override_settings(STREAM_API_KEY='test-stream-secret-key-999')
    def test_stream_song_request_apis_dashboard_and_overlay(self):
        song = Song.objects.create(
            number=801,
            title='사건의 지평선',
            artist='윤하',
            song_key='Db',
            bpm=108,
            genre=Song.Genre.KPOP,
        )
        SheetMusic.objects.create(
            song=song,
            label='비밀',
            file=SimpleUploadedFile('hidden.pdf', b'%PDF-1.4', content_type='application/pdf'),
        )

        # Public search returns top 10 without ANY sheet info
        search_resp = self.client.get(reverse('playlist:api_songs_search'), {'q': '지평선'})
        self.assertEqual(search_resp.status_code, 200)
        sdata = search_resp.json()
        self.assertEqual(sdata['count'], 1)
        item = sdata['songs'][0]
        self.assertEqual(set(item.keys()), {'id', 'title', 'artist', 'key', 'bpm', 'genre'})
        self.assertEqual(item['title'], '사건의 지평선')
        self.assertEqual(item['bpm'], 108)

        # Write API blocked without X-API-Key or admin session
        add_url = reverse('playlist:api_requests_add')
        unauth = self.client.post(
            add_url,
            data=json.dumps({'requester': '시청자A', 'query': '사건의 지평선'}),
            content_type='application/json',
        )
        self.assertEqual(unauth.status_code, 403)

        # Add matched song with X-API-Key
        r_add1 = self.client.post(
            add_url,
            data=json.dumps({'requester': '시청자A', 'query': '사건의 지평선', 'message': '잘 부탁해요'}),
            content_type='application/json',
            HTTP_X_API_KEY='test-stream-secret-key-999',
        )
        self.assertEqual(r_add1.status_code, 201)
        req1 = r_add1.json()['request']
        self.assertEqual(req1['song_id'], song.pk)
        self.assertEqual(req1['status'], 'WAITING')

        # Add free-text unmatched request
        r_add2 = self.client.post(
            add_url,
            data=json.dumps({'requester': '시청자B', 'query': '자유 신청곡 XYZ'}),
            content_type='application/json',
            HTTP_X_API_KEY='test-stream-secret-key-999',
        )
        self.assertEqual(r_add2.status_code, 201)
        req2 = r_add2.json()['request']
        self.assertIsNone(req2['song_id'])
        self.assertEqual(req2['song_title'], '자유 신청곡 XYZ')

        # Change req2 to PLAYING -> appears first in queue
        status_url = reverse('playlist:api_request_status', args=[req2['id']])
        r_status = self.client.post(
            status_url,
            data=json.dumps({'status': 'PLAYING'}),
            content_type='application/json',
            HTTP_X_API_KEY='test-stream-secret-key-999',
        )
        self.assertEqual(r_status.status_code, 200)
        self.assertEqual(r_status.json()['request']['status'], 'PLAYING')

        queue_resp = self.client.get(reverse('playlist:api_requests_queue'))
        self.assertEqual(queue_resp.status_code, 200)
        qdata = queue_resp.json()
        self.assertEqual(qdata['playing'][0]['id'], req2['id'])
        self.assertEqual(qdata['waiting'][0]['id'], req1['id'])

        # Overlay page is public & transparent
        overlay_resp = self.client.get(reverse('playlist:request_overlay'))
        self.assertEqual(overlay_resp.status_code, 200)
        self.assertContains(overlay_resp, 'background: transparent')

        # Manage dashboard requires login; works for admin
        self.assertEqual(self.client.get(reverse('playlist:request_manage')).status_code, 302)
        self.client.force_login(self.admin_user)
        manage_resp = self.client.get(reverse('playlist:request_manage'))
        self.assertEqual(manage_resp.status_code, 200)
        self.assertContains(manage_resp, '사건의 지평선')
        self.assertContains(manage_resp, '자유 신청곡 XYZ')

    def test_overlay_settings_api_manage_and_render(self):
        # Defaults auto-created via get_solo() and included in /api/requests/queue/
        queue_url = reverse('playlist:api_requests_queue')
        save_url = reverse('playlist:api_overlay_settings')

        q_default = self.client.get(queue_url)
        self.assertEqual(q_default.status_code, 200)
        default_settings = q_default.json()['settings']
        self.assertEqual(default_settings['position'], 'top-left')
        self.assertEqual(default_settings['margin_x'], 24)
        self.assertEqual(default_settings['margin_y'], 24)
        self.assertEqual(default_settings['accent_color'], '#38bdf8')
        self.assertEqual(default_settings['text_color'], '#ffffff')
        self.assertEqual(default_settings['bg_color'], '#0f172a')
        self.assertEqual(default_settings['bg_opacity'], 70)
        self.assertEqual(default_settings['font_size'], 16)
        self.assertEqual(default_settings['max_items'], 5)

        payload = {
            'position': 'bottom-right',
            'margin_x': 40,
            'margin_y': 32,
            'accent_color': '#F472B6',
            'text_color': '#F8FAFC',
            'bg_color': '#111827',
            'bg_opacity': 0,
            'font_size': 20,
            'max_items': 8,
        }

        # Anonymous & approved non-admin user blocked with 403
        unauth = self.client.post(save_url, data=json.dumps(payload), content_type='application/json')
        self.assertEqual(unauth.status_code, 403)

        viewer = User.objects.create_user(username='overlay_viewer', password='viewer-password-123')
        viewer.profile.is_sheet_approved = True
        viewer.profile.save(update_fields=['is_sheet_approved'])
        self.client.force_login(viewer)
        non_admin = self.client.post(save_url, data=json.dumps(payload), content_type='application/json')
        self.assertEqual(non_admin.status_code, 403)

        # Admin validation checks (400)
        self.client.force_login(self.admin_user)
        bad_pos = self.client.post(
            save_url, data=json.dumps({'position': 'center'}), content_type='application/json'
        )
        self.assertEqual(bad_pos.status_code, 400)
        bad_color = self.client.post(
            save_url, data=json.dumps({'accent_color': 'red'}), content_type='application/json'
        )
        self.assertEqual(bad_color.status_code, 400)
        bad_opacity = self.client.post(
            save_url, data=json.dumps({'bg_opacity': 120}), content_type='application/json'
        )
        self.assertEqual(bad_opacity.status_code, 400)

        # Admin valid save persists to DB and reflects in queue API, manage UI, and overlay HTML
        ok_resp = self.client.post(save_url, data=json.dumps(payload), content_type='application/json')
        self.assertEqual(ok_resp.status_code, 200)
        saved = ok_resp.json()['settings']
        self.assertEqual(saved['position'], 'bottom-right')
        self.assertEqual(saved['accent_color'], '#f472b6')
        self.assertEqual(saved['bg_opacity'], 0)
        self.assertEqual(saved['font_size'], 20)
        self.assertEqual(saved['max_items'], 8)
        self.assertEqual(OverlaySetting.objects.count(), 1)

        q_after = self.client.get(queue_url).json()['settings']
        self.assertEqual(q_after, saved)

        manage_resp = self.client.get(reverse('playlist:request_manage'))
        self.assertEqual(manage_resp.status_code, 200)
        self.assertContains(manage_resp, 'OBS 오버레이 커스텀')
        self.assertContains(manage_resp, 'overlay-preview-stage')
        self.assertContains(manage_resp, 'OBS URL 복사')

        overlay_resp = self.client.get(reverse('playlist:request_overlay'))
        self.assertEqual(overlay_resp.status_code, 200)
        self.assertContains(overlay_resp, 'background: transparent')
        self.assertContains(overlay_resp, 'text-shadow:')
        self.assertContains(overlay_resp, 'pos-bottom-right')
        self.assertContains(overlay_resp, '#f472b6')
        self.assertContains(overlay_resp, 'is-transparent-bg')
        self.assertContains(overlay_resp, 'overlay-panel')
        self.assertNotContains(overlay_resp, 'backdrop-filter')
        self.assertContains(overlay_resp, 'border-radius: 2px')
        self.assertContains(overlay_resp, 'tabular-nums')
        self.assertContains(overlay_resp, 'NOW PLAYING')
        self.assertContains(overlay_resp, 'UP NEXT')
        self.assertContains(overlay_resp, 'QUEUE')

        # Verify top-left / 70% opacity renders without transparent-bg class
        self.client.post(
            save_url,
            data=json.dumps({'position': 'top-left', 'bg_opacity': 70}),
            content_type='application/json',
        )
        tl_resp = self.client.get(reverse('playlist:request_overlay'))
        self.assertEqual(tl_resp.status_code, 200)
        self.assertContains(tl_resp, 'id="overlay-root"')
        self.assertContains(tl_resp, 'class="overlay-wrap pos-top-left"')

        # Verify top-right / 0% opacity renders with pos-top-right and is-transparent-bg
        self.client.post(
            save_url,
            data=json.dumps({'position': 'top-right', 'bg_opacity': 0}),
            content_type='application/json',
        )
        tr_resp = self.client.get(reverse('playlist:request_overlay'))
        self.assertEqual(tr_resp.status_code, 200)
        self.assertContains(tr_resp, 'class="overlay-wrap pos-top-right is-transparent-bg"')

    def test_site_setting_superuser_only_and_context(self):
        save_url = reverse('playlist:api_site_settings')

        # Default site_name rendered on public pages without edit button
        list_resp = self.client.get(reverse('playlist:song_list'))
        self.assertEqual(list_resp.status_code, 200)
        self.assertContains(list_resp, 'My Playlist')
        self.assertNotContains(list_resp, 'open-site-name-modal')

        # Anonymous blocked (403)
        r_anon = self.client.post(
            save_url,
            data=json.dumps({'site_name': 'Hacked Name'}),
            content_type='application/json',
        )
        self.assertEqual(r_anon.status_code, 403)

        # Regular approved user blocked (403) and no edit UI
        viewer = User.objects.create_user(username='site_viewer', password='viewer-password-123')
        viewer.profile.is_sheet_approved = True
        viewer.profile.save(update_fields=['is_sheet_approved'])
        self.client.force_login(viewer)
        r_viewer = self.client.post(
            save_url,
            data=json.dumps({'site_name': 'Viewer Name'}),
            content_type='application/json',
        )
        self.assertEqual(r_viewer.status_code, 403)
        self.assertNotContains(self.client.get(reverse('playlist:song_list')), 'open-site-name-modal')

        # Staff-only (non-superuser) account blocked (403) and no edit UI
        staff_user = User.objects.create_user(
            username='staff_only',
            password='staff-password-123',
            is_staff=True,
            is_superuser=False,
        )
        self.client.force_login(staff_user)
        r_staff = self.client.post(
            save_url,
            data=json.dumps({'site_name': 'Staff Name'}),
            content_type='application/json',
        )
        self.assertEqual(r_staff.status_code, 403)
        self.assertNotContains(self.client.get(reverse('playlist:song_list')), 'open-site-name-modal')
        self.assertEqual(self.client.get(reverse('playlist:request_manage')).status_code, 403)

        # Superuser sees edit UI, validates blank input (400), and updates site_name across pages
        self.client.force_login(self.admin_user)
        self.assertContains(self.client.get(reverse('playlist:song_list')), 'open-site-name-modal')

        r_blank = self.client.post(
            save_url,
            data=json.dumps({'site_name': '   '}),
            content_type='application/json',
        )
        self.assertEqual(r_blank.status_code, 400)

        r_ok = self.client.post(
            save_url,
            data=json.dumps({'site_name': 'Studio Live Setlist'}),
            content_type='application/json',
        )
        self.assertEqual(r_ok.status_code, 200)
        self.assertEqual(r_ok.json()['site_name'], 'Studio Live Setlist')
        self.assertEqual(SiteSetting.get_site_name(), 'Studio Live Setlist')

        for path in [reverse('playlist:song_list'), reverse('playlist:request_manage')]:
            resp = self.client.get(path)
            self.assertEqual(resp.status_code, 200)
            self.assertContains(resp, 'Studio Live Setlist')

        self.client.logout()
        self.assertContains(self.client.get(reverse('playlist:login')), 'Studio Live Setlist')

    def test_theme_toggle_and_overlay_isolation(self):
        list_resp = self.client.get(reverse('playlist:song_list'))
        self.assertEqual(list_resp.status_code, 200)
        self.assertContains(list_resp, "localStorage.getItem('pb_theme')")
        self.assertContains(list_resp, 'id="theme-toggle-btn"')
        self.assertNotContains(list_resp, '요루시카')
        self.assertNotContains(list_resp, '10cm')

        # Verify edge-to-edge tablet Performance Mode markup & fullscreen CSS
        perf_song = Song.objects.create(number=999, title='태블릿 테스트', artist='연주자')
        SheetMusic.objects.create(
            song=perf_song,
            label='테스트 악보',
            file=SimpleUploadedFile('tab.pdf', b'%PDF-1.4', content_type='application/pdf'),
        )
        self.client.force_login(self.admin_user)
        detail_resp = self.client.get(reverse('playlist:song_detail', args=[perf_song.pk]))
        self.assertEqual(detail_resp.status_code, 200)
        self.assertContains(detail_resp, 'perf-modal')
        self.assertContains(detail_resp, 'data-perf-fit-mode="fit-page"')
        self.assertContains(detail_resp, 'data-perf-fit-mode="fit-width"')
        self.assertContains(detail_resp, 'data-perf-fit-mode="spread"')
        self.assertContains(detail_resp, 'perf-bottombar')

        with open(settings.BASE_DIR / 'playlist' / 'static' / 'playlist' / 'css' / 'style.css', encoding='utf-8') as f:
            css_text = f.read()
        self.assertIn(':fullscreen', css_text)
        self.assertIn(':-webkit-full-screen', css_text)
        self.assertIn('100dvh', css_text)

        self.client.force_login(self.admin_user)
        manage_resp = self.client.get(reverse('playlist:request_manage'))
        self.assertEqual(manage_resp.status_code, 200)
        self.assertContains(manage_resp, 'id="theme-toggle-btn"')

        # OBS overlay remains isolated with transparent background and no site theme toggle
        overlay_resp = self.client.get(reverse('playlist:request_overlay'))
        self.assertEqual(overlay_resp.status_code, 200)
        self.assertContains(overlay_resp, 'background: transparent')
        self.assertNotContains(overlay_resp, 'pb_theme')
        self.assertNotContains(overlay_resp, 'theme-toggle-btn')
        self.assertNotContains(overlay_resp, 'data-theme')

    def test_requests_manage_with_requests_and_resilience(self):
        linked_song = Song.objects.create(number=901, title='테스트 연결곡', artist='테스터')
        SongRequest.objects.create(
            song=linked_song,
            song_title=linked_song.title,
            requester='시청자1',
            status=SongRequest.Status.PLAYING,
        )
        SongRequest.objects.create(
            song=None,
            song_title='자유 신청 테스트',
            requester='시청자2',
            status=SongRequest.Status.WAITING,
        )

        self.client.force_login(self.admin_user)
        resp = self.client.get(reverse('playlist:request_manage'))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, '테스트 연결곡')
        self.assertContains(resp, '자유 신청 테스트')

        # Even if OverlaySetting table is missing (unmigrated DB), page must gracefully return 200
        with patch.object(OverlaySetting, 'get_solo', side_effect=OperationalError('no such table')):
            resilient_resp = self.client.get(reverse('playlist:request_manage'))
            self.assertEqual(resilient_resp.status_code, 200)
            self.assertContains(resilient_resp, 'OBS 오버레이 커스텀')

    def test_chzzk_live_detection_caching_and_error_safety(self):
        cache.clear()
        channel_id = 'chzzk-test-channel-001'

        def _make_mock_resp(payload):
            mock_resp = MagicMock()
            mock_resp.read.return_value = json.dumps(payload).encode('utf-8')
            mock_resp.__enter__.return_value = mock_resp
            mock_resp.__exit__.return_value = False
            return mock_resp

        # 1. OPEN -> live=True & cached for 60s
        with patch(
            'playlist.services.chzzk.urllib.request.urlopen',
            return_value=_make_mock_resp({'content': {'status': 'OPEN', 'liveTitle': '피아노 방송 중'}}),
        ) as mock_open:
            first = check_chzzk_live(channel_id)
            second = check_chzzk_live(channel_id)
            self.assertTrue(first['live'])
            self.assertEqual(first['status'], 'live')
            self.assertEqual(first['title'], '피아노 방송 중')
            self.assertFalse(first['cached'])
            self.assertTrue(second['live'])
            self.assertTrue(second['cached'])
            self.assertEqual(mock_open.call_count, 1)

        # 2. Invalidate + CLOSE -> offline
        invalidate_chzzk_cache(channel_id)
        with patch(
            'playlist.services.chzzk.urllib.request.urlopen',
            return_value=_make_mock_resp({'content': {'status': 'CLOSE', 'liveTitle': ''}}),
        ):
            off = check_chzzk_live(channel_id)
            self.assertFalse(off['live'])
            self.assertEqual(off['status'], 'offline')

        # 3. Network error -> status='error', never raises 500
        invalidate_chzzk_cache(channel_id)
        with patch(
            'playlist.services.chzzk.urllib.request.urlopen',
            side_effect=urllib.error.URLError('blocked'),
        ):
            err = check_chzzk_live(channel_id)
            self.assertFalse(err['live'])
            self.assertEqual(err['status'], 'error')
            self.assertIn('blocked', err['error'])

        # 4. manual_live_override overrides API error
        setting = SiteSetting.get_solo()
        setting.chzzk_channel_id = channel_id
        setting.manual_live_override = True
        setting.save()
        state = get_live_state()
        self.assertTrue(state['is_live'])
        self.assertEqual(state['chzzk_status'], 'error')
        cache.clear()

    def test_public_song_request_live_approval_modes_and_cooldown(self):
        cache.clear()
        song = Song.objects.create(number=1001, title='신청 테스트 곡', artist='아티스트')
        pub_url = reverse('playlist:api_requests_public_add')
        queue_url = reverse('playlist:api_requests_queue')
        stream_url = reverse('playlist:api_stream_settings')

        # Offline: no request button, API returns 403
        setting = SiteSetting.get_solo()
        setting.chzzk_channel_id = ''
        setting.manual_live_override = False
        setting.auto_approve_requests = True
        setting.save()

        offline_list = self.client.get(reverse('playlist:song_list'))
        self.assertEqual(offline_list.status_code, 200)
        self.assertNotContains(offline_list, 'live-status-banner')
        self.assertNotContains(offline_list, 'data-open-song-request')

        r_off = self.client.post(
            pub_url,
            data=json.dumps({'song_id': song.pk, 'requester': '시청자A'}),
            content_type='application/json',
        )
        self.assertEqual(r_off.status_code, 403)

        # /api/stream-settings/ blocked for anonymous
        self.assertEqual(
            self.client.post(
                stream_url,
                data=json.dumps({'manual_live_override': True}),
                content_type='application/json',
            ).status_code,
            403,
        )

        # Admin turns manual live ON (auto-approve mode)
        self.client.force_login(self.admin_user)
        r_cfg = self.client.post(
            stream_url,
            data=json.dumps({'manual_live_override': True, 'auto_approve_requests': True}),
            content_type='application/json',
        )
        self.assertEqual(r_cfg.status_code, 200)
        self.assertTrue(r_cfg.json()['state']['is_live'])
        self.client.logout()

        # Live UI visible to anonymous visitor
        live_list = self.client.get(reverse('playlist:song_list'))
        self.assertContains(live_list, 'live-status-banner')
        self.assertContains(live_list, 'data-open-song-request')

        # Auto-approve submission -> WAITING & visible in /api/requests/queue/
        r_auto = self.client.post(
            pub_url,
            data=json.dumps({'song_id': song.pk, 'requester': '시청자A', 'message': '잘 부탁해요'}),
            content_type='application/json',
        )
        self.assertEqual(r_auto.status_code, 201)
        self.assertEqual(r_auto.json()['request']['status'], 'WAITING')
        self.assertIn('바로 반영', r_auto.json()['message'])
        self.assertEqual(len(self.client.get(queue_url).json()['waiting']), 1)

        # Immediate second request hits 30s cooldown (429)
        r_cool = self.client.post(
            pub_url,
            data=json.dumps({'song_id': song.pk, 'requester': '시청자A'}),
            content_type='application/json',
        )
        self.assertEqual(r_cool.status_code, 429)

        # Clear cooldown, switch to manual approval mode -> PENDING & hidden from queue
        cache.clear()
        session = self.client.session
        session.pop('last_public_request_ts', None)
        session.save()

        self.client.force_login(self.admin_user)
        self.client.post(
            stream_url,
            data=json.dumps({'auto_approve_requests': False}),
            content_type='application/json',
        )
        self.client.logout()

        r_manual = self.client.post(
            pub_url,
            data=json.dumps({'song_id': song.pk, 'requester': '시청자B'}),
            content_type='application/json',
        )
        self.assertEqual(r_manual.status_code, 201)
        manual_req = r_manual.json()['request']
        self.assertEqual(manual_req['status'], 'PENDING')
        self.assertIn('승인 후 반영', r_manual.json()['message'])

        # Queue API MUST exclude PENDING requests
        qdata = self.client.get(queue_url).json()
        all_ids = [item['id'] for item in qdata['queue']]
        self.assertNotIn(manual_req['id'], all_ids)

        # Admin sees PENDING request in /requests/manage/ and approves -> appears in queue
        self.client.force_login(self.admin_user)
        manage_resp = self.client.get(reverse('playlist:request_manage'))
        self.assertEqual(manage_resp.status_code, 200)
        self.assertContains(manage_resp, '승인 대기 중인 신청곡')
        self.assertContains(manage_resp, '시청자B')

        r_approve = self.client.post(
            reverse('playlist:api_request_status', args=[manual_req['id']]),
            data=json.dumps({'status': 'WAITING'}),
            content_type='application/json',
        )
        self.assertEqual(r_approve.status_code, 200)
        qdata_after = self.client.get(queue_url).json()
        self.assertIn(manual_req['id'], [item['id'] for item in qdata_after['queue']])
        cache.clear()

    def test_admin_user_add_and_profile_safety(self):
        from playlist.models import UserProfile
        from playlist.utils import can_view_sheets

        # Superuser can add a user via Django Admin without IntegrityError 500
        self.client.force_login(self.admin_user)
        add_url = reverse('admin:auth_user_add')

        r_get = self.client.get(add_url)
        self.assertEqual(r_get.status_code, 200)
        self.assertNotContains(r_get, 'profile-TOTAL_FORMS')

        r_post = self.client.post(
            add_url,
            {
                'username': 'new_member',
                'usable_password': 'true',
                'password1': 'StrongPass9876!',
                'password2': 'StrongPass9876!',
            },
        )
        self.assertEqual(r_post.status_code, 302)
        new_user = User.objects.get(username='new_member')
        self.assertEqual(UserProfile.objects.filter(user=new_user).count(), 1)
        self.assertFalse(new_user.profile.is_sheet_approved)

        # Change view displays UserProfileInline
        change_url = reverse('admin:auth_user_change', args=[new_user.pk])
        r_change = self.client.get(change_url)
        self.assertEqual(r_change.status_code, 200)
        self.assertContains(r_change, 'profile-TOTAL_FORMS')

        # Legacy user without UserProfile does not cause 500 anywhere
        song = Song.objects.create(number=1100, title='프로필 없는 곡', artist='테스터')
        legacy = User.objects.create_user(username='legacy_user', password='legacy-password-123')
        UserProfile.objects.filter(user=legacy).delete()
        legacy = User.objects.get(pk=legacy.pk)
        self.assertFalse(can_view_sheets(legacy))

        self.client.force_login(legacy)
        self.assertEqual(self.client.get(reverse('playlist:song_list')).status_code, 200)
        self.assertEqual(self.client.get(reverse('playlist:song_detail', args=[song.pk])).status_code, 200)

        self.client.force_login(self.admin_user)
        changelist_url = reverse('admin:auth_user_changelist')
        self.assertEqual(self.client.get(changelist_url).status_code, 200)
        self.assertEqual(self.client.get(reverse('admin:auth_user_change', args=[legacy.pk])).status_code, 200)

        # Admin action approves sheet access safely (creates missing UserProfile)
        r_action = self.client.post(
            changelist_url,
            {
                'action': 'approve_sheet_access',
                '_selected_action': [legacy.pk],
            },
            follow=True,
        )
        self.assertEqual(r_action.status_code, 200)
        legacy.refresh_from_db()
        self.assertTrue(legacy.profile.is_sheet_approved)

        # Non-superuser is_staff cannot access User/SiteSetting/OverlaySetting/SongRequest admin
        staff_user = User.objects.create_user(
            username='staff_admin_check',
            password='staff-password-123',
            is_staff=True,
            is_superuser=False,
        )
        self.client.force_login(staff_user)
        for admin_url_name in (
            'admin:auth_user_changelist',
            'admin:playlist_sitesetting_changelist',
            'admin:playlist_overlaysetting_changelist',
            'admin:playlist_songrequest_changelist',
        ):
            self.assertEqual(self.client.get(reverse(admin_url_name)).status_code, 403)

    @patch('playlist.views.scan_song_sheet', return_value={'bpm': 120, 'key': 'C'})
    def test_four_tier_permission_matrix(self, mock_scan):
        song = Song.objects.create(number=1200, title='권한 매트릭스 곡', artist='아티스트')
        sheet = SheetMusic.objects.create(
            song=song,
            label='메인 악보',
            file=SimpleUploadedFile('matrix_score.pdf', self._make_sample_pdf_bytes(), content_type='application/pdf'),
            order=1,
        )
        song_req = SongRequest.objects.create(
            song=song,
            song_title=song.title,
            requester='시청자',
            status=SongRequest.Status.WAITING,
        )

        staff_user = User.objects.create_user(
            username='tier2_staff',
            password='staff-password-123',
            is_staff=True,
            is_superuser=False,
        )
        approved_user = User.objects.create_user(
            username='tier3_approved',
            password='approved-password-123',
            is_staff=False,
            is_superuser=False,
        )
        approved_user.profile.is_sheet_approved = True
        approved_user.profile.save(update_fields=['is_sheet_approved'])
        unapproved_user = User.objects.create_user(
            username='tier4_unapproved',
            password='unapproved-password-123',
            is_staff=False,
            is_superuser=False,
        )

        manage_url = reverse('playlist:request_manage')
        overlay_api = reverse('playlist:api_overlay_settings')
        stream_api = reverse('playlist:api_stream_settings')
        site_api = reverse('playlist:api_site_settings')
        req_add_api = reverse('playlist:api_requests_add')
        req_status_api = reverse('playlist:api_request_status', args=[song_req.pk])
        sheet_url = reverse('playlist:sheet_file', args=[sheet.pk])
        create_url = reverse('playlist:song_create')
        edit_url = reverse('playlist:song_edit', args=[song.pk])
        delete_url = reverse('playlist:song_delete', args=[song.pk])
        bulk_url = reverse('playlist:bulk_update_songs')
        upload_url = reverse('playlist:sheet_upload', args=[song.pk])
        sheet_del_url = reverse('playlist:sheet_delete', args=[sheet.pk])
        scan_url = reverse('playlist:scan_song_sheet', args=[song.pk])
        bulk_scan_url = reverse('playlist:bulk_scan_songs')
        list_url = reverse('playlist:song_list')
        detail_url = reverse('playlist:song_detail', args=[song.pk])

        # --- Tier 1: Superuser ---
        self.client.force_login(self.admin_user)
        self.assertEqual(self.client.get(manage_url).status_code, 200)
        self.assertEqual(
            self.client.post(overlay_api, data=json.dumps({'font_size': 16}), content_type='application/json').status_code,
            200,
        )
        self.assertEqual(
            self.client.post(stream_api, data=json.dumps({'manual_live_override': False}), content_type='application/json').status_code,
            200,
        )
        self.assertEqual(
            self.client.post(site_api, data=json.dumps({'site_name': 'My Playlist'}), content_type='application/json').status_code,
            200,
        )
        self.assertEqual(
            self.client.post(req_add_api, data=json.dumps({'requester': 'SU', 'query': song.title}), content_type='application/json').status_code,
            201,
        )
        self.assertEqual(
            self.client.post(req_status_api, data=json.dumps({'status': 'PLAYING'}), content_type='application/json').status_code,
            200,
        )
        su_list = self.client.get(list_url)
        self.assertContains(su_list, '신청곡 관리')
        self.assertContains(su_list, '새 곡 추가')
        self.assertContains(su_list, 'open-site-name-modal')
        su_sheet = self.client.get(sheet_url)
        self.assertEqual(su_sheet.status_code, 200)
        self._close_stream(su_sheet)

        # --- Tier 2: Staff (non-superuser) ---
        self.client.force_login(staff_user)
        self.assertEqual(self.client.get(manage_url).status_code, 403)
        for api_url, payload in (
            (overlay_api, {'font_size': 18}),
            (stream_api, {'manual_live_override': True}),
            (site_api, {'site_name': 'Nope'}),
            (req_add_api, {'requester': 'Staff', 'query': song.title}),
            (req_status_api, {'status': 'DONE'}),
        ):
            self.assertEqual(
                self.client.post(api_url, data=json.dumps(payload), content_type='application/json').status_code,
                403,
            )

        self.assertEqual(self.client.get(create_url).status_code, 200)
        self.assertEqual(self.client.get(edit_url).status_code, 200)
        self.assertEqual(self.client.get(delete_url).status_code, 200)
        self.assertEqual(
            self.client.post(
                bulk_url,
                data=json.dumps({'song_ids': [song.pk], 'genre': Song.Genre.POP}),
                content_type='application/json',
                HTTP_X_REQUESTED_WITH='XMLHttpRequest',
            ).status_code,
            200,
        )
        self.assertEqual(
            self.client.post(reverse('playlist:toggle_setlist', args=[song.pk]), HTTP_X_REQUESTED_WITH='XMLHttpRequest').status_code,
            200,
        )
        self.assertEqual(
            self.client.post(
                reverse('playlist:quick_status', args=[song.pk]),
                data=json.dumps({'status': Song.Status.READY}),
                content_type='application/json',
                HTTP_X_REQUESTED_WITH='XMLHttpRequest',
            ).status_code,
            200,
        )
        self.assertEqual(
            self.client.post(
                upload_url,
                {'files': [SimpleUploadedFile('staff_add.png', b'\x89PNG\r\n\x1a\n', content_type='image/png')]},
                HTTP_X_REQUESTED_WITH='XMLHttpRequest',
            ).status_code,
            200,
        )
        self.assertEqual(
            self.client.post(scan_url, HTTP_X_REQUESTED_WITH='XMLHttpRequest').status_code,
            200,
        )
        self.assertEqual(mock_scan.call_count, 1)
        staff_sheet = self.client.get(sheet_url)
        self.assertEqual(staff_sheet.status_code, 200)
        self._close_stream(staff_sheet)

        staff_list = self.client.get(list_url)
        self.assertNotContains(staff_list, '신청곡 관리')
        self.assertNotContains(staff_list, 'open-site-name-modal')
        self.assertContains(staff_list, '새 곡 추가')
        self.assertContains(staff_list, 'bulk-action-bar')

        staff_detail = self.client.get(detail_url)
        self.assertContains(staff_detail, 'sheet-upload-section')
        self.assertContains(staff_detail, 'ai-scan-sheet-btn')
        self.assertContains(staff_detail, 'open-delete-song-modal')
        self.assertContains(staff_detail, '연주 모드')

        # --- Tier 3: Approved regular user ---
        self.client.force_login(approved_user)
        for url in (manage_url, create_url, edit_url, delete_url):
            self.assertEqual(self.client.get(url).status_code, 403)
        for api_url in (overlay_api, stream_api, site_api, bulk_url, upload_url, sheet_del_url, scan_url, bulk_scan_url):
            self.assertEqual(
                self.client.post(api_url, data=json.dumps({}), content_type='application/json', HTTP_X_REQUESTED_WITH='XMLHttpRequest').status_code,
                403,
            )

        app_sheet = self.client.get(sheet_url)
        self.assertEqual(app_sheet.status_code, 200)
        self._close_stream(app_sheet)

        app_list = self.client.get(list_url)
        self.assertNotContains(app_list, '신청곡 관리')
        self.assertNotContains(app_list, '새 곡 추가')
        self.assertNotContains(app_list, 'open-site-name-modal')
        self.assertNotContains(app_list, 'bulk-action-bar')
        self.assertNotContains(app_list, 'song-select-cb')
        self.assertContains(app_list, '악보 보유 곡')

        app_detail = self.client.get(detail_url)
        self.assertContains(app_detail, '인라인 악보 뷰어')
        self.assertContains(app_detail, '연주 모드')
        self.assertContains(app_detail, 'performance-modal')
        self.assertContains(app_detail, '다운로드')
        self.assertNotContains(app_detail, 'sheet-upload-section')
        self.assertNotContains(app_detail, 'ai-scan-sheet-btn')
        self.assertNotContains(app_detail, 'open-delete-song-modal')
        self.assertNotContains(app_detail, edit_url)

        # --- Tier 4a: Unapproved regular user ---
        self.client.force_login(unapproved_user)
        self.assertEqual(self.client.get(sheet_url).status_code, 404)
        unapp_detail = self.client.get(detail_url)
        self.assertNotContains(unapp_detail, '인라인 악보 뷰어')
        self.assertNotContains(unapp_detail, '연주 모드')
        self.assertNotContains(unapp_detail, 'performance-modal')
        self.assertNotContains(unapp_detail, '/sheets/')

        # --- Tier 4b: Anonymous visitor ---
        self.client.logout()
        self.assertEqual(self.client.get(sheet_url).status_code, 404)
        anon_detail = self.client.get(detail_url)
        self.assertNotContains(anon_detail, '인라인 악보 뷰어')
        self.assertNotContains(anon_detail, '연주 모드')
        self.assertNotContains(anon_detail, 'performance-modal')
        self.assertNotContains(anon_detail, '/sheets/')

    @override_settings(STREAM_API_KEY='strong-stream-api-key-12345')
    def test_security_hardening_suite(self):
        from django.test import Client
        from playlist.services.sheet_scanner import scan_sheet_with_gemini

        cache.clear()
        song = Song.objects.create(number=1300, title='보안 테스트 곡', artist='보안 아티스트')
        sheet = SheetMusic.objects.create(
            song=song,
            label='보안 악보',
            file=SimpleUploadedFile('sec.pdf', self._make_sample_pdf_bytes(), content_type='application/pdf'),
            order=1,
        )
        song_req = SongRequest.objects.create(
            song=song,
            song_title=song.title,
            requester='테스터',
            status=SongRequest.Status.WAITING,
        )

        # 1. @csrf_exempt stream APIs enforce CSRF for session auth, skip only for valid X-API-Key
        csrf_client = Client(enforce_csrf_checks=True)
        csrf_client.force_login(self.admin_user)
        add_url = reverse('playlist:api_requests_add')
        status_url = reverse('playlist:api_request_status', args=[song_req.pk])

        r_no_csrf = csrf_client.post(
            add_url,
            data=json.dumps({'requester': 'SU', 'query': song.title}),
            content_type='application/json',
        )
        self.assertEqual(r_no_csrf.status_code, 403)
        r_status_no_csrf = csrf_client.post(
            status_url,
            data=json.dumps({'status': 'DONE'}),
            content_type='application/json',
        )
        self.assertEqual(r_status_no_csrf.status_code, 403)

        # Valid X-API-Key succeeds without CSRF token
        r_api_key = csrf_client.post(
            add_url,
            data=json.dumps({'requester': 'Bot', 'query': song.title}),
            content_type='application/json',
            HTTP_X_API_KEY='strong-stream-api-key-12345',
        )
        self.assertEqual(r_api_key.status_code, 201)

        # Empty STREAM_API_KEY never bypasses auth
        with override_settings(STREAM_API_KEY=''):
            anon_csrf = Client(enforce_csrf_checks=True)
            self.assertEqual(
                anon_csrf.post(
                    add_url,
                    data=json.dumps({'requester': 'Bad', 'query': song.title}),
                    content_type='application/json',
                    HTTP_X_API_KEY='',
                ).status_code,
                403,
            )

        # 2. Non-dict JSON body returns 400 (never 500)
        self.client.force_login(self.admin_user)
        self.assertEqual(
            self.client.post(add_url, data=json.dumps(['bad']), content_type='application/json').status_code,
            400,
        )
        self.assertEqual(
            self.client.post(status_url, data=json.dumps(['bad']), content_type='application/json').status_code,
            400,
        )

        # 3. sheet_file sets nosniff & blocks path traversal outside MEDIA_ROOT even for superuser
        ok_stream = self.client.get(reverse('playlist:sheet_file', args=[sheet.pk]))
        self.assertEqual(ok_stream.status_code, 200)
        self.assertEqual(ok_stream['X-Content-Type-Options'], 'nosniff')
        self.assertEqual(ok_stream['Cache-Control'], 'private, no-store')
        self._close_stream(ok_stream)

        with tempfile.NamedTemporaryFile(suffix='.pdf', delete=False) as outside_tmp:
            outside_tmp.write(b'%PDF-1.4 outside')
            outside_path = outside_tmp.name
        try:
            from unittest.mock import PropertyMock
            with patch('django.db.models.fields.files.FieldFile.path', new_callable=PropertyMock, return_value=outside_path):
                self.assertEqual(
                    self.client.get(reverse('playlist:sheet_file', args=[sheet.pk])).status_code,
                    404,
                )
        finally:
            try:
                import os
                os.unlink(outside_path)
            except OSError:
                pass

        # 4. Spoofed extension files (magic-byte mismatch) are rejected
        fake_pdf = SimpleUploadedFile('fake.pdf', b'<script>alert(1)</script>', content_type='application/pdf')
        r_fake_pdf = self.client.post(
            reverse('playlist:sheet_upload', args=[song.pk]),
            {'files': [fake_pdf]},
            HTTP_X_REQUESTED_WITH='XMLHttpRequest',
        )
        self.assertEqual(r_fake_pdf.status_code, 400)
        self.assertIn('확장자와 일치하지 않', r_fake_pdf.json()['error'])

        fake_png = SimpleUploadedFile('fake.png', b'NOT_A_REAL_PNG', content_type='image/png')
        with self.assertRaises(ValidationError):
            validate_sheet_file(fake_png)

        # 5. Open redirect next URL falls back safely to song detail URL
        valid_png = SimpleUploadedFile('ok.png', b'\x89PNG\r\n\x1a\ncontent', content_type='image/png')
        r_redir = self.client.post(
            reverse('playlist:sheet_upload', args=[song.pk]),
            {'files': [valid_png], 'next': 'https://evil.example/phish'},
        )
        self.assertEqual(r_redir.status_code, 302)
        self.assertEqual(r_redir.url, song.get_absolute_url())

        # 6. Rate-limit X-Forwarded-For spoofing defense
        setting = SiteSetting.get_solo()
        setting.manual_live_override = True
        setting.auto_approve_requests = True
        setting.save()
        pub_url = reverse('playlist:api_requests_public_add')

        with override_settings(TRUST_X_FORWARDED_FOR=False):
            cache.clear()
            c1 = Client()
            r1 = c1.post(
                pub_url,
                data=json.dumps({'song_id': song.pk, 'requester': 'Viewer1'}),
                content_type='application/json',
                REMOTE_ADDR='203.0.113.10',
                HTTP_X_FORWARDED_FOR='198.51.100.1',
            )
            self.assertEqual(r1.status_code, 201)
            c2 = Client()
            r2 = c2.post(
                pub_url,
                data=json.dumps({'song_id': song.pk, 'requester': 'Viewer2'}),
                content_type='application/json',
                REMOTE_ADDR='203.0.113.10',
                HTTP_X_FORWARDED_FOR='198.51.100.2',
            )
            self.assertEqual(r2.status_code, 429)

        with override_settings(TRUST_X_FORWARDED_FOR=True):
            cache.clear()
            c3 = Client()
            r3 = c3.post(
                pub_url,
                data=json.dumps({'song_id': song.pk, 'requester': 'Proxy1'}),
                content_type='application/json',
                HTTP_X_FORWARDED_FOR='1.1.1.1, 198.51.100.77',
            )
            self.assertEqual(r3.status_code, 201)
            c4 = Client()
            r4 = c4.post(
                pub_url,
                data=json.dumps({'song_id': song.pk, 'requester': 'Proxy2'}),
                content_type='application/json',
                HTTP_X_FORWARDED_FOR='2.2.2.2, 198.51.100.77',
            )
            self.assertEqual(r4.status_code, 429)

        # 7. XSS payloads escaped on /requests/manage/ and /overlay/requests/ uses textContent (no innerHTML)
        cache.clear()
        xss_client = Client()
        r_xss = xss_client.post(
            pub_url,
            data=json.dumps({
                'query': '<script>alert("xss")</script>',
                'requester': '<img src=x onerror=alert(1)>',
                'message': '<b>bold</b>',
            }),
            content_type='application/json',
            REMOTE_ADDR='203.0.113.99',
        )
        self.assertEqual(r_xss.status_code, 201)

        manage_resp = self.client.get(reverse('playlist:request_manage'))
        self.assertEqual(manage_resp.status_code, 200)
        self.assertNotContains(manage_resp, '<script>alert("xss")</script>')
        self.assertNotContains(manage_resp, '<img src=x onerror=alert(1)>')
        self.assertContains(manage_resp, '&lt;script&gt;alert(&quot;xss&quot;)&lt;/script&gt;')
        self.assertNotContains(manage_resp, 'previewWaiting.innerHTML')

        overlay_resp = self.client.get(reverse('playlist:request_overlay'))
        self.assertEqual(overlay_resp.status_code, 200)
        self.assertNotContains(overlay_resp, 'innerHTML')
        self.assertContains(overlay_resp, 'textContent')

        # 8. AI scan internal errors do not leak secrets or stack/path details
        with patch('google.genai.Client', side_effect=RuntimeError('SECRET_TOKEN_XYZ /home/user/secret')):
            with self.assertRaises(SheetScanError) as ctx:
                scan_sheet_with_gemini(b'%PDF-1.4', mime_type='application/pdf', api_key='SECRET_TOKEN_XYZ')
            self.assertNotIn('SECRET_TOKEN_XYZ', ctx.exception.message)
            self.assertNotIn('/home/user/secret', ctx.exception.message)
        cache.clear()

    def test_healthz_singleton_guards_and_pg_order_bounds(self):
        from django.contrib import admin as django_admin
        from django.db import connection, transaction
        from django.test import RequestFactory
        from playlist.models import MAX_PG_INT32

        # 1. /healthz/ returns 200 ok normally and 503 error on DB failure
        healthz_url = reverse('playlist:healthz')
        ok_resp = self.client.get(healthz_url)
        self.assertEqual(ok_resp.status_code, 200)
        self.assertEqual(ok_resp.json(), {'status': 'ok'})

        with patch.object(connection, 'cursor', side_effect=OperationalError('db down')):
            err_resp = self.client.get(healthz_url)
            self.assertEqual(err_resp.status_code, 503)
            self.assertEqual(err_resp.json(), {'status': 'error'})

        # 2. Singleton admin guards block creating a second row
        rf = RequestFactory()
        req = rf.get('/')
        req.user = self.admin_user
        overlay_admin = django_admin.site._registry[OverlaySetting]
        site_admin = django_admin.site._registry[SiteSetting]

        OverlaySetting.objects.all().delete()
        SiteSetting.objects.all().delete()
        self.assertTrue(overlay_admin.has_add_permission(req))
        self.assertTrue(site_admin.has_add_permission(req))

        OverlaySetting.get_solo()
        SiteSetting.get_solo()
        self.assertFalse(overlay_admin.has_add_permission(req))
        self.assertFalse(site_admin.has_add_permission(req))

        # 3. sheet_update rejects bool, <1, and >MAX_PG_INT32; accepts valid upper bound
        song = Song.objects.create(number=1400, title='PG 범위 테스트', artist='테스터')
        sheet = SheetMusic.objects.create(
            song=song,
            label='범위 악보',
            file=SimpleUploadedFile('range.pdf', self._make_sample_pdf_bytes(), content_type='application/pdf'),
            order=1,
        )
        self.client.force_login(self.admin_user)
        update_url = reverse('playlist:sheet_update', args=[sheet.pk])

        for bad_order in (0, -1, MAX_PG_INT32 + 1, True):
            r_bad = self.client.post(
                update_url,
                data=json.dumps({'order': bad_order}),
                content_type='application/json',
                HTTP_X_REQUESTED_WITH='XMLHttpRequest',
            )
            self.assertEqual(r_bad.status_code, 400, f'order={bad_order!r} should be rejected')

        r_ok = self.client.post(
            update_url,
            data=json.dumps({'order': MAX_PG_INT32}),
            content_type='application/json',
            HTTP_X_REQUESTED_WITH='XMLHttpRequest',
        )
        self.assertEqual(r_ok.status_code, 200)
        sheet.refresh_from_db()
        self.assertEqual(sheet.order, MAX_PG_INT32)

        # 4. Savepoint resilience inside atomic() prevents poisoning subsequent queries
        with transaction.atomic():
            with patch.object(OverlaySetting, 'get_solo', side_effect=OperationalError('missing table')):
                self.assertEqual(OverlaySetting.get_solo_dict(), OverlaySetting.default_dict())
            with patch.object(SiteSetting, 'get_solo', side_effect=OperationalError('missing table')):
                self.assertEqual(SiteSetting.get_site_name(), 'My Playlist')
            self.assertTrue(Song.objects.filter(pk=song.pk).exists())

    @override_settings(STREAM_API_KEY='test-num-search-key-777')
    def test_song_number_search_main_and_api(self):
        song_1 = Song.objects.create(number=1, title='12월의 기적', artist='EXO')
        song_12 = Song.objects.create(number=12, title='사건의 지평선', artist='윤하')
        SheetMusic.objects.create(
            song=song_12,
            label='비공개 악보',
            file=SimpleUploadedFile('num_search.pdf', self._make_sample_pdf_bytes(), content_type='application/pdf'),
            order=1,
        )
        song_0 = Song.objects.create(number=0, title='인트로 곡', artist='연주자')
        song_title_1994 = Song.objects.create(number=None, title='1994년 어느 늦은 밤', artist='장혜진')
        song_1994 = Song.objects.create(number=1994, title='다른 노래', artist='365밴드')

        list_url = reverse('playlist:song_list')
        search_url = reverse('playlist:api_songs_search')
        add_url = reverse('playlist:api_requests_add')

        # Main playlist placeholder, cache buster & number search
        r_home = self.client.get(list_url)
        self.assertContains(r_home, 'placeholder="제목, 아티스트, 번호(#12) 검색"')
        self.assertContains(r_home, 'style.css?v=')
        self.assertContains(r_home, 'app.js?v=')

        self.assertEqual(list(self.client.get(list_url, {'q': '12'}).context['songs']), [song_12, song_1])
        self.assertEqual(list(self.client.get(list_url, {'q': '#12'}).context['songs']), [song_12])
        self.assertEqual(list(self.client.get(list_url, {'q': '# 12'}).context['songs']), [song_12])
        self.assertEqual(list(self.client.get(list_url, {'q': '12번'}).context['songs']), [song_12])
        self.assertEqual(list(self.client.get(list_url, {'q': '#12번'}).context['songs']), [song_12])
        self.assertEqual(list(self.client.get(list_url, {'q': '#012'}).context['songs']), [song_12])
        self.assertEqual(list(self.client.get(list_url, {'q': '012'}).context['songs']), [song_12])
        self.assertEqual(list(self.client.get(list_url, {'q': '0'}).context['songs']), [song_0])
        self.assertEqual(list(self.client.get(list_url, {'q': '#000'}).context['songs']), [song_0])
        self.assertEqual(
            list(self.client.get(list_url, {'q': '1994'}).context['songs']),
            [song_1994, song_title_1994],
        )
        self.assertEqual(list(self.client.get(list_url, {'q': '365'}).context['songs']), [song_1994])
        # Exact number match stays pinned at top even under title sort
        self.assertEqual(
            list(self.client.get(list_url, {'q': '12', 'sort': 'title'}).context['songs']),
            [song_12, song_1],
        )

        # Missing / invalid / overflow queries return 200 and empty result safely
        for empty_q in ('99999', '#99999', '#abc', '-12', '##12', '99999999999999999999'):
            with self.subTest(list_q=empty_q):
                r_empty = self.client.get(list_url, {'q': empty_q})
                self.assertEqual(r_empty.status_code, 200)
                self.assertEqual(list(r_empty.context['songs']), [])

        # Public API /api/songs/search/ supports number search without leaking sheet info
        r_api_12 = self.client.get(search_url, {'q': '12'})
        self.assertEqual(r_api_12.status_code, 200)
        d_12 = r_api_12.json()
        self.assertEqual(d_12['count'], 2)
        self.assertEqual([s['id'] for s in d_12['songs']], [song_12.pk, song_1.pk])
        self.assertEqual(set(d_12['songs'][0].keys()), {'id', 'title', 'artist', 'key', 'bpm', 'genre'})

        for q_val, expected_ids in (
            ('#12', [song_12.pk]),
            ('# 12', [song_12.pk]),
            ('12번', [song_12.pk]),
            ('#12번', [song_12.pk]),
            ('#012', [song_12.pk]),
            ('0', [song_0.pk]),
            ('#000', [song_0.pk]),
            ('1994', [song_1994.pk, song_title_1994.pk]),
        ):
            with self.subTest(api_q=q_val):
                r_api = self.client.get(search_url, {'q': q_val})
                self.assertEqual(r_api.status_code, 200)
                data = r_api.json()
                self.assertEqual(data['count'], len(expected_ids))
                self.assertEqual([s['id'] for s in data['songs']], expected_ids)

        for empty_q in ('99999', '#abc', '99999999999999999999'):
            with self.subTest(api_empty_q=empty_q):
                r_api_empty = self.client.get(search_url, {'q': empty_q})
                self.assertEqual(r_api_empty.status_code, 200)
                self.assertEqual(r_api_empty.json(), {'ok': True, 'count': 0, 'songs': []})

        # Stream request matching accepts '#12' by Song.number
        r_req = self.client.post(
            add_url,
            data=json.dumps({'requester': '시청자Num', 'query': '#12'}),
            content_type='application/json',
            HTTP_X_API_KEY='test-num-search-key-777',
        )
        self.assertEqual(r_req.status_code, 201)
        self.assertEqual(r_req.json()['request']['song_id'], song_12.pk)


class RequestFeatureTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.manager = User.objects.create_superuser(username='manager')
        cls.viewer = User.objects.create_user(username='viewer')
        cls.staff = User.objects.create_user(username='staff', is_staff=True)
        cls.song = Song.objects.create(title='Blue', artist='Moon', number=12)

    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        self.client.force_login(self.manager)

    def request_song(self, status='WAITING', **kwargs):
        return SongRequest.objects.create(
            song=self.song, song_title=self.song.title, requester='listener', status=status, **kwargs,
        )

    def change(self, row, status):
        response = self.client.post(f'/api/requests/{row.pk}/status/', {'status': status})
        self.assertEqual(response.status_code, 200)
        row.refresh_from_db()
        self.assertEqual(row.status, status)

    def manual(self, live):
        response = self.client.post('/api/stream-settings/', {'manual_live_override': live})
        self.assertEqual(response.status_code, 200)
        return response.json()['state']

    def test_done_once_and_duplicate_does_not_consume_cooldown(self):
        self.manual(True)
        row = self.request_song('PENDING')
        self.assertFalse(self.song.is_played_today)
        self.change(row, 'DONE')
        self.song.refresh_from_db()
        self.assertTrue(row.play_counted)
        self.assertEqual(row.completed_at, self.song.last_played_at)
        self.assertTrue(self.song.is_played_today)
        self.assertEqual(self.song.play_count, 1)
        self.change(row, 'WAITING')
        self.assertEqual(row.queue_order, 1)
        self.change(row, 'DONE')
        self.song.refresh_from_db()
        self.assertEqual(self.song.play_count, 1)
        self.client.logout()
        url = '/api/requests/public-add/'
        response = self.client.post(url, {'requester': 'fan', 'song_id': self.song.pk})
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.json(), {
            'ok': False, 'error': '오늘 이미 연주 완료된 곡입니다.', 'already_played_today': True,
        })
        response = self.client.post(url, {'requester': 'fan', 'query': 'another song'})
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.json()['request']['queue_order'], 1)

    def test_legacy_done_and_local_date_precedence(self):
        self.manual(True)
        row = self.request_song('DONE')
        self.assertTrue(self.pick()['already_played_today'])
        response = self.client.post('/api/requests/public-add/', {'requester': 'fan', 'query': 'Blue'})
        self.assertEqual(response.status_code, 409)
        row.completed_at = timezone.now() - timedelta(days=1)
        row.save()
        self.assertFalse(self.pick()['already_played_today'])
        Song.objects.filter(pk=self.song.pk).update(last_played_at=timezone.now())
        self.assertTrue(self.pick()['already_played_today'])

    def pick(self, **filters):
        response = self.client.get('/api/songs/random/', filters)
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(set(data), {'ok', 'song', 'already_played_today'})
        self.assertEqual(set(data['song']), {'id', 'title', 'artist', 'key', 'bpm', 'genre', 'number'})
        return data

    def test_studio_clean_request_controls(self):
        self.manual(True)
        Song.objects.filter(pk=self.song.pk).update(last_played_at=timezone.now())
        self.request_song()

        home = self.client.get('/')
        self.assertContains(home, 'id="playlist-random-btn"')
        markup = home.content.decode()
        self.assertRegex(markup, r'<span[^>]*badge-played-today[^>]*>오늘 완료</span>')
        self.assertRegex(markup, r'<button[^>]*\sdisabled\b[^>]*>오늘 완료</button>')
        self.assertRegex(markup, r'<button[^>]*id="pub-req-random-btn"[^>]*data-random-song-btn="modal"')

        manage = self.client.get('/requests/manage/')
        for hook in ('req-sound-toggle', 'waiting-queue-list', 'req-recent-reset-btn'):
            self.assertContains(manage, f'id="{hook}"')
        self.assertContains(manage, 'class="req-drag-handle"')

    def test_random_filters_and_sheet_stealth(self):
        target = Song.objects.create(
            title='Red', artist='Star', number=42, category=Song.Category.PIANO_VOCAL,
            genre='JPOP', status='READY', is_setlist=True,
        )
        SheetMusic.objects.create(song=target, file='private.pdf', label='secret')
        filters = dict(q='#042', genre='JPOP', category='VOCAL,PIANO', status='READY', setlist=1)
        for key, value in filters.items():
            self.assertEqual(self.pick(**{key: value})['song']['id'], target.pk)
        self.assertEqual(self.pick(**filters)['song']['number'], 42)
        self.assertEqual(self.pick(genre='UNSET')['song']['id'], self.song.pk)
        self.assertEqual(self.pick(has_sheets=1, exclude_id=target.pk)['song']['id'], target.pk)
        empty = self.client.get('/api/songs/random/', {**filters, 'category': 'BAND,VOCAL'})
        self.assertEqual(empty.status_code, 404)
        self.assertEqual(empty.json()['error'], '현재 조건에 해당하는 곡이 없습니다.')
        self.client.logout()
        for user in (None, self.viewer):
            if user:
                self.client.force_login(user)
            self.assertEqual(self.pick(q='Blue', has_sheets=1)['song']['id'], self.song.pk)

    def test_random_priorities_exclusion_and_fallback(self):
        self.request_song('DONE')
        queued = Song.objects.create(title='Queued', artist='Band')
        row = SongRequest.objects.create(song=queued, requester='fan', status='PENDING')
        fresh = Song.objects.create(title='Fresh', artist='Band')
        for status in ('PENDING', 'WAITING', 'PLAYING'):
            row.status = status
            row.save()
            self.assertEqual(self.pick(exclude_id=fresh.pk)['song']['id'], fresh.pk)
        Song.objects.filter(pk=fresh.pk).update(last_played_at=timezone.now())
        self.assertEqual(self.pick(exclude_id=2**40)['song']['id'], queued.pk)
        queued.last_played_at = timezone.now()
        queued.save()
        data = self.pick(q='Band', exclude_id=fresh.pk)
        self.assertEqual(data['song']['id'], queued.pk)
        self.assertTrue(data['already_played_today'])

    def test_manager_permissions_and_csrf(self):
        self.client.logout()
        for user in (None, self.viewer, self.staff):
            if user:
                self.client.force_login(user)
            self.assertEqual(self.client.get('/api/requests/poll/').status_code, 403)
            for endpoint in ('reorder', 'recent/reset'):
                self.assertEqual(self.client.post(f'/api/requests/{endpoint}/').status_code, 403)
        strict = Client(enforce_csrf_checks=True)
        strict.force_login(self.manager)
        for endpoint in ('reorder', 'recent/reset'):
            self.assertEqual(strict.post(f'/api/requests/{endpoint}/').status_code, 403)

    def reorder(self, order):
        return self.client.post('/api/requests/reorder/', {'order': order}, content_type='application/json')

    def test_reorder_validation_partial_order_and_obs(self):
        legacy = self.request_song()
        a = self.request_song(queue_order=1)
        b = self.request_song(queue_order=2)
        pending = self.request_song('PENDING')
        playing = self.request_song('PLAYING')
        for order in (None, [], '1', [True], [0], [-1], [1.0], ['1'], [[]], [2**31],
                      [a.pk, a.pk], [pending.pk], [a.pk, playing.pk], [999999]):
            self.assertEqual(self.reorder(order).status_code, 400)
        expected = [b.pk, a.pk, legacy.pk]
        response = self.reorder([b.pk])
        self.assertEqual(response.status_code, 200)
        for data in (response.json(), self.client.get('/api/requests/queue/').json()):
            self.assertEqual([r['id'] for r in data['waiting']], expected)
            self.assertEqual([r['queue_order'] for r in data['waiting']], [1, 2, 3])
        context = self.client.get('/requests/manage/').context
        self.assertEqual([r.pk for r in context['waiting_requests']], expected)
        poll = self.client.get('/api/requests/poll/').json()
        self.assertEqual(poll['waiting_ids'], expected)
        self.assertEqual(poll['pending_ids'], [pending.pk])
        self.assertCountEqual(poll['active_request_ids'], [pending.pk, playing.pk, *expected])
        self.assertEqual(poll['counts'], dict(waiting=3, pending=1, playing=1, done=0, skipped=0))
        added = self.client.post('/api/requests/add/', {'requester': 'fan', 'query': 'Blue'})
        self.assertEqual(added.json()['request']['queue_order'], 4)

    def assert_history_reset(self, played_at):
        context = self.client.get('/requests/manage/').context
        self.assertIsNotNone(context['recent_requests_reset_at'])
        self.assertEqual(context['recent_requests'], [])
        self.assertEqual(context['counts']['done'], 0)
        self.assertEqual(context['counts']['skipped'], 0)
        self.song.refresh_from_db()
        self.assertEqual(self.song.play_count, 1)
        self.assertEqual(self.song.last_played_at, played_at)

    def test_manual_off_resets_once_without_erasing_plays(self):
        self.manual(True)
        row = self.request_song()
        self.change(row, 'DONE')
        self.request_song('SKIPPED')
        self.assertEqual(len(self.client.get('/requests/manage/').context['recent_requests']), 2)
        state = self.manual(False)
        self.assertTrue(state['recent_reset_triggered'])
        self.assert_history_reset(row.completed_at)
        again = self.manual(False)
        self.assertFalse(again['recent_reset_triggered'])
        self.assertEqual(again['recent_requests_reset_at'], state['recent_requests_reset_at'])
        self.assertTrue(self.pick()['already_played_today'])

    def test_reset_poll_and_completion_order(self):
        old = self.request_song('DONE')
        self.request_song('SKIPPED')
        response = self.client.post('/api/requests/recent/reset/')
        self.assertEqual(response.status_code, 200)
        poll = self.client.get('/api/requests/poll/').json()
        self.assertEqual(poll['recent_requests_reset_at'], response.json()['recent_requests_reset_at'])
        self.assertEqual(poll['counts']['done'], 0)
        self.assertEqual(poll['counts']['skipped'], 0)
        legacy = self.request_song('DONE')
        self.change(old, 'SKIPPED')
        self.assertIsNotNone(old.completed_at)
        self.assertFalse(old.play_counted)
        context = self.client.get('/requests/manage/').context
        self.assertEqual(context['recent_requests'], [old, legacy])
        poll = self.client.get('/api/requests/poll/').json()
        self.assertEqual(poll['counts'], context['counts'])
        self.assertEqual(poll['counts']['done'], 1)
        self.assertEqual(poll['counts']['skipped'], 1)

    @patch('playlist.services.chzzk.urllib.request.urlopen')
    def test_auto_close_after_temporary_error(self, urlopen):
        setting = SiteSetting.get_solo()
        setting.chzzk_channel_id = 'test-stream'
        setting.save()
        response = urlopen.return_value.__enter__.return_value
        response.read.return_value = b'{"content":{"status":"OPEN"}}'
        self.assertTrue(get_live_state()['is_live'])
        row = self.request_song()
        self.change(row, 'DONE')
        invalidate_chzzk_cache(setting.chzzk_channel_id)
        urlopen.side_effect = urllib.error.URLError('temporary')
        poll = self.client.get('/api/requests/poll/').json()
        self.assertIsNone(poll['recent_requests_reset_at'])
        self.assertEqual(poll['counts']['done'], 1)
        setting.refresh_from_db()
        self.assertTrue(setting.was_live)
        invalidate_chzzk_cache(setting.chzzk_channel_id)
        urlopen.side_effect = None
        response.read.return_value = b'{"content":{"status":"CLOSE"}}'
        self.assert_history_reset(row.completed_at)
        setting.refresh_from_db()
        self.assertFalse(setting.was_live)


class PlaylistMarkup(HTMLParser):
    """Capture the rendered controls and song attributes for SSR and Node tests."""

    def __init__(self, response):
        super().__init__()
        self.controls = {}
        self.buttons = []
        self.rows = []
        self.selected = []
        self.in_sort = False
        self.feed(response.content.decode())

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        element_id = attrs.get('id')
        if element_id in {
            'songs-container', 'playlist-search', 'search-clear-btn', 'playlist-sort',
            'visible-count', 'playlist-empty', 'reset-filters-btn',
        }:
            self.controls[element_id] = attrs
        if tag == 'select':
            self.in_sort = element_id == 'playlist-sort'
        if tag == 'option' and self.in_sort and 'selected' in attrs:
            self.selected.append(attrs['value'])
        if tag == 'button' and any(k.startswith(('data-filter-', 'data-stat-')) for k in attrs):
            self.buttons.append(attrs)
        if tag == 'article' and 'song-item' in attrs['class'].split():
            self.rows.append(attrs)

    def handle_endtag(self, tag):
        if tag == 'select':
            self.in_sort = False

    def active(self, group):
        key = 'data-filter-' + group
        return [b[key] for b in self.buttons if key in b and 'active' in b['class'].split()]

    def visible(self, element_id):
        return 'visible' in self.controls[element_id]['class'].split()


class PlaylistFilterTests(TestCase):
    filters = {
        'genre': 'KPOP', 'category': 'PIANO,VOCAL', 'status': 'READY',
        'has_sheets': '1', 'setlist': '1',
    }

    @classmethod
    def setUpTestData(cls):
        cls.viewer = User.objects.create_user('viewer')
        cls.viewer.profile.is_sheet_approved = True
        cls.viewer.profile.save()
        cls.staff = User.objects.create_user('editor', is_staff=True)
        cls.unapproved = User.objects.create_user('unapproved')
        cls.url = reverse('playlist:song_list')
        now = timezone.now().replace(microsecond=0)

        def song(sheets=1, age=0, **changes):
            fields = dict(title='Track Extra', artist='Band Extra', genre='KPOP',
                          category='PIANO_VOCAL', status='READY', is_setlist=True)
            item = Song.objects.create(**{**fields, **changes})
            Song.objects.filter(pk=item.pk).update(updated_at=now - timedelta(days=age))
            for index in range(sheets):
                SheetMusic.objects.create(song=item, file=f'sheets/{index}.pdf')
            return item

        cls.zero = song(title='Track Zulu', artist='Band Able', number=0, sheets=2, age=3)
        cls.blank = song(title='Track Bravo', artist='Band Able', category='ALL', age=1)
        cls.first = song(title='Track Alpha', artist='Band Zulu', number=8, age=2)
        cls.second = song(title='Track Alpha', artist='Band Zulu', number=8, age=2)
        # Each extra row fails just one requirement of the combined filter.
        cls.unset = song(genre='')
        song(category='BAND_VOCAL')
        song(category='BOTH')
        song(status='PLANNED')
        cls.sheetless = song(sheets=0)
        song(is_setlist=False)
        song(title='Other', artist='Solo')

    def test_composite_search_order_and_rendered_state(self):
        self.client.force_login(self.viewer)
        orders = {
            'number': [self.zero, self.first, self.second, self.blank],
            'title': [self.first, self.second, self.blank, self.zero],
            'artist': [self.blank, self.zero, self.first, self.second],
            'updated': [self.blank, self.first, self.second, self.zero],
        }
        for query in ('tRaCk', 'BAND'):
            for sort, expected in orders.items():
                with self.subTest(q=query, sort=sort):
                    response = self.client.get(self.url, {
                        **self.filters, 'category': ' vocal, PIANO,invalid, vocal ',
                        'q': f' {query} ', 'sort': sort,
                    })
                    self.assertEqual(list(response.context['songs']), expected)
                    self.assertTrue(response.context['server_filtered'])
                    self.assertEqual(response.context['initial_category_parts'], ['PIANO', 'VOCAL'])
                    self.assertEqual(response.context['initial_filters'], {
                        **self.filters, 'q': query, 'sort': sort, 'has_sheets': True, 'setlist': True,
                    })
                    page = PlaylistMarkup(response)
                    self.assertEqual(page.active('genre'), ['KPOP'])
                    self.assertEqual(page.active('category'), ['PIANO', 'VOCAL'])
                    self.assertEqual(page.active('status'), ['READY'])
                    self.assertEqual(page.active('toggle'), ['hasSheets', 'setlistOnly'])
                    self.assertEqual(page.selected, [sort])
                    self.assertEqual(page.controls['playlist-search']['value'], query)
                    self.assertTrue(page.visible('search-clear-btn'))
                    self.assertFalse(page.visible('playlist-empty'))
                    container = page.controls['songs-container']
                    self.assertEqual(container['data-server-filtered'], '1')
                    for key, value in dict(self.filters, q=query, sort=sort).items():
                        self.assertEqual(container['data-init-' + key.replace('_', '-')], value)
                    self.assertEqual([int(r['data-song-id']) for r in page.rows], [s.pk for s in expected])
                    self.assertEqual([r['data-number'] for r in page.rows],
                                     [str(s.number) if s.number is not None else '' for s in expected])
                    self.assertContains(response, '#000', count=1)

    def test_unset_and_empty_search(self):
        self.client.force_login(self.viewer)
        for query, expected in [('band', [self.unset]), ('no & "match"', [])]:
            with self.subTest(q=query):
                response = self.client.get(self.url, {**self.filters, 'genre': ' unset ', 'q': query})
                self.assertEqual(list(response.context['songs']), expected)
                page = PlaylistMarkup(response)
                self.assertEqual(page.active('genre'), ['UNSET'])
                self.assertEqual(page.controls['songs-container']['data-init-q'], query)
                self.assertEqual(page.visible('playlist-empty'), not expected)
                self.assertTrue(page.visible('search-clear-btn'))

    def test_category_normalization_and_exact_matching_codes(self):
        for code in Song.Category.values:
            Song.objects.create(category=code, title='Part test', artist='Test')
        piano = {'PIANO', 'BOTH', 'PIANO_VOCAL', 'ALL'}
        for raw, normalized, codes in [
            ('VOCAL,PIANO', 'PIANO,VOCAL', {'PIANO_VOCAL', 'ALL'}),
            ('PIANO,PIANO', 'PIANO', piano),
            ('PIANO,INVALID', 'PIANO', piano),
            (' band, ,piano ', 'PIANO,BAND', {'BOTH', 'ALL'}),
            ('VOCAL,BAND', 'BAND,VOCAL', {'BAND_VOCAL', 'ALL'}),
            (' vocal,band,piano ', 'PIANO,BAND,VOCAL', {'ALL'}),
            ('INVALID', 'ALL', set(Song.Category.values)),
        ]:
            with self.subTest(category=raw):
                response = self.client.get(self.url, {'category': raw})
                parts = normalized.split(',') if normalized != 'ALL' else []
                self.assertEqual(response.context['initial_category_parts'], parts)
                self.assertEqual(response.context['initial_filters']['category'], normalized)
                self.assertEqual(response.context['server_filtered'], bool(parts))
                self.assertEqual({s.category for s in response.context['songs']}, codes)
                self.assertEqual(PlaylistMarkup(response).active('category'), parts or ['ALL'])

    def test_invalid_filters_and_sort_only_leave_complete_playlist(self):
        invalid = dict(genre='INVALID', category='INVALID', status='INVALID', q='  ',
                       setlist='yes', has_sheets='1')
        for raw, sort in [('INVALID', 'number'), ('TITLE', 'title'), ('  ', 'number'), (' Artist ', 'artist')]:
            with self.subTest(sort=raw):
                response = self.client.get(self.url, dict(invalid, sort=raw))
                self.assertFalse(response.context['server_filtered'])
                self.assertEqual(response.context['initial_filters'], {
                    'q': '', 'genre': 'ALL', 'category': 'ALL', 'status': 'ALL',
                    'sort': sort, 'has_sheets': False, 'setlist': False,
                })
                songs = list(response.context['songs'])
                self.assertCountEqual(songs, Song.objects.all())
                if sort == 'title':
                    self.assertEqual(songs, list(Song.objects.order_by('title', 'id')))
                page = PlaylistMarkup(response)
                self.assertEqual(page.controls['songs-container']['data-server-filtered'], '0')
                self.assertEqual(page.active('genre'), ['ALL'])
                self.assertEqual(page.active('category'), ['ALL'])
                self.assertEqual(page.active('status'), [])
                self.assertEqual(page.active('toggle'), [])
                self.assertEqual(page.selected, [sort])
                self.assertFalse(page.visible('search-clear-btn'))
                self.assertFalse(page.visible('playlist-empty'))

    def test_sheet_filter_permissions_counts_and_combined_results(self):
        for user, allowed in [(None, False), (self.unapproved, False), (self.viewer, True), (self.staff, True)]:
            with self.subTest(user=user):
                if user:
                    self.client.force_login(user)
                single = self.client.get(self.url, {'has_sheets': '1'})
                self.assertEqual(single.context['server_filtered'], allowed)
                self.assertEqual(len(single.context['songs']), Song.objects.count() - int(allowed))
                response = self.client.get(self.url, dict(self.filters, q='track'))
                expected = [self.zero, self.first, self.second, self.blank]
                if not allowed:
                    expected.append(self.sheetless)
                songs = list(response.context['songs'])
                self.assertEqual(songs, expected)
                self.assertEqual(response.context['initial_filters']['has_sheets'], allowed)
                self.assertEqual(response.context['can_edit_playlist'], user == self.staff)
                page = PlaylistMarkup(response)
                self.assertEqual(len(page.rows), len(expected))
                if allowed:
                    self.assertEqual([song.sheet_count for song in songs], [2, 1, 1, 1])
                    self.assertEqual([r['data-sheets'] for r in page.rows], ['2', '1', '1', '1'])
                    self.assertIn('hasSheets', page.active('toggle'))
                else:
                    for marker in ('data-init-has-sheets', 'data-sheets=', 'data-filter-toggle="hasSheets"',
                                   'data-stat-shortcut="sheets"'):
                        self.assertNotContains(response, marker)

    @skipUnless(shutil.which('node'), 'Node.js is unavailable')
    def test_app_js_playlist_interactions(self):
        def render(params):
            response = self.client.get(self.url, params)
            page = PlaylistMarkup(response)
            return dict(controls=page.controls, buttons=page.buttons, rows=page.rows,
                        url=response.wsgi_request.get_full_path())

        pages = {'anonymous': render({'has_sheets': '1'})}
        self.client.force_login(self.viewer)
        pages.update(
            full=render({}),
            genre=render({'genre': 'KPOP'}),
            search=render({'q': 'Track', **self.filters, 'sort': 'artist'}),
            ids=[item.pk for item in (self.zero, self.blank, self.first, self.second, self.unset)],
        )
        script = Path(__file__).parent / 'static' / 'playlist' / 'js' / 'app.js'
        result = subprocess.run(
            ['node', '-e', PLAYLIST_JS_TESTS, str(script)],
            input=json.dumps(pages), capture_output=True, encoding='utf-8', timeout=30,
        )
        self.assertEqual(result.returncode, 0, result.stderr)


PLAYLIST_JS_TESTS = r"""
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const app = fs.readFileSync(process.argv[1], 'utf8');
const pages = JSON.parse(fs.readFileSync(0, 'utf8'));
const [zero, blank, first, second, unset] = pages.ids;

function element(attrs) {
    const dataset = {};
    for (const [key, value] of Object.entries(attrs)) {
        if (key.startsWith('data-')) {
            dataset[key.slice(5).replace(/-([a-z])/g, (_, c) => c.toUpperCase())] = value;
        }
    }
    const classes = new Set((attrs.class || '').split(/\s+/));
    const handlers = {};
    return {
        attrs, dataset, value: attrs.value || '',
        classList: {
            toggle(name, on) { if (on) classes.add(name); else classes.delete(name); },
            contains(name) { return classes.has(name); },
        },
        focus() {},
        addEventListener(type, fn) { handlers[type] = fn; },
        fire(type, props = {}) { handlers[type]({ target: this, preventDefault() {}, ...props }); },
    };
}

function mount(page, overrides = {}, url = page.url) {
    const controls = Object.fromEntries(
        Object.entries(page.controls).map(([id, attrs]) => [id, element(attrs)])
    );
    const buttons = page.buttons.map(element);
    const list = controls['songs-container'];
    const search = controls['playlist-search'];
    const sort = controls['playlist-sort'];
    Object.assign(list.dataset, overrides);
    let rows = page.rows.map(element);
    list.querySelectorAll = selector => selector === '.song-item' ? rows.slice() : [];
    list.appendChild = fragment => { rows = fragment.children; };
    const document = {
        getElementById(id) { return controls[id] || null; },
        querySelectorAll(selector) {
            const match = selector.match(/^\[(data-[\w-]+)(?:="([^"]+)")?\]$/);
            if (!match) return [];
            const [, key, value] = match;
            return buttons.filter(b => key in b.attrs && (!value || b.attrs[key] === value));
        },
        querySelector(selector) { return this.querySelectorAll(selector)[0] || null; },
        createDocumentFragment() {
            return { children: [], appendChild(row) { this.children.push(row); } };
        },
        addEventListener() {},
    };

    const writes = [];
    const navigations = [];
    let current = new URL(url, 'https://playlist.test');
    const location = {
        get pathname() { return current.pathname; },
        get search() { return current.search; },
        get hash() { return current.hash; },
        set href(target) { navigations.push(target); },
    };
    const history = {
        replaceState(_, title, target) {
            writes.push(target);
            current = new URL(target, current);
        },
    };
    const timers = new Map();
    let sequence = 0;
    const window = { location, history };
    vm.runInNewContext(app, {
        window, document, URLSearchParams,
        localStorage: { getItem() { return null; }, setItem() {} },
        setTimeout(fn, delay) {
            timers.set(++sequence, { fn, delay });
            return sequence;
        },
        clearTimeout(id) { timers.delete(id); },
    }, { filename: 'app.js' });

    return {
        controls, search, writes, navigations, timers, window,
        url() { return current.pathname + current.search + current.hash; },
        input(value) { search.value = value; search.fire('input'); },
        click(id) { controls[id].fire('click'); },
        button(key, value) { buttons.find(b => b.dataset[key] === value).fire('click'); },
        sort(value) {
            // Reverse ties before each sort so stable sorting alone cannot pass.
            rows.reverse();
            sort.value = value;
            sort.fire('change');
        },
        visible() {
            const ids = rows.filter(r => !r.classList.contains('hidden-by-filter'))
                .map(r => Number(r.dataset.songId));
            assert.equal(Number(controls['visible-count'].textContent), ids.length);
            assert.equal(controls['playlist-empty'].classList.contains('visible'), ids.length === 0);
            return ids;
        },
        flushSearch() {
            assert.equal(timers.size, 1);
            const [[id, timer]] = timers;
            assert.equal(timer.delay, 300);
            timers.delete(id);
            timer.fn();
        },
        expectNavigation(target) {
            assert.deepEqual(navigations, [target]);
            assert.equal(timers.size, 0);
        },
    };
}

const filters = 'genre=KPOP&category=PIANO%2CVOCAL&status=READY&has_sheets=1&setlist=1';
const sorted = filters + '&sort=artist';
function combine(p) {
    p.button('filterCategory', 'VOCAL');
    p.button('filterCategory', 'PIANO');
    p.button('filterToggle', 'setlistOnly');
    p.button('filterToggle', 'hasSheets');
    p.button('filterStatus', 'READY');
    p.button('filterGenre', 'KPOP');
    p.input('track');
}

{
    const p = mount(pages.full, {}, '/#songs');
    assert.deepEqual(p.writes, []);
    combine(p);
    const base = '/?q=track&' + filters;
    assert.equal(p.url(), base + '#songs');
    for (const [sort, ids] of Object.entries({
        title: [first, second, blank, zero],
        artist: [blank, zero, first, second],
        updated: [blank, first, second, zero],
        number: [zero, first, second, blank],
    })) {
        p.sort(sort);
        assert.deepEqual(p.visible(), ids);
        assert.equal(p.url(), base + (sort === 'number' ? '' : '&sort=' + sort) + '#songs');
    }
    const count = p.writes.length;
    p.window.__applyPlaylistFilters();
    p.input('track');
    assert.equal(p.writes.length, count);
    p.input('band able');
    assert.deepEqual(p.visible(), [zero, blank]);
    assert.equal(p.url(), '/?q=band+able&' + filters + '#songs');
    p.input('no matches');
    assert.deepEqual(p.visible(), []);
    p.click('search-clear-btn');
    assert.equal(p.url(), '/?' + filters + '#songs');
    assert.equal(p.visible().length, 5);
    p.button('filterGenre', 'UNSET');
    assert.deepEqual(p.visible(), [unset]);
    p.button('filterCategory', 'BAND');
    assert.equal(p.url(), '/?genre=UNSET&category=PIANO%2CBAND%2CVOCAL&status=READY&has_sheets=1&setlist=1#songs');
    assert.deepEqual(p.visible(), []);
    p.button('filterCategory', 'BAND');
    assert.deepEqual(p.visible(), [unset]);
    p.sort('artist');
    p.click('reset-filters-btn');
    assert.equal(p.url(), '/#songs');
    assert.equal(p.visible().length, pages.full.rows.length);
    assert.equal(p.visible()[0], zero);
    assert.deepEqual(p.navigations, []);
    assert.equal(p.timers.size, 0);
}

{
    const p = mount(pages.full, {
        initGenre: 'INVALID', initCategory: 'INVALID', initStatus: 'INVALID', initSort: 'bad',
    }, '/?genre=INVALID&status=INVALID&category=INVALID&sort=bad');
    assert.equal(p.visible().length, pages.full.rows.length);
    assert.deepEqual(p.writes, ['/']);
    assert.equal(p.controls['playlist-sort'].value, 'number');
    const normalized = mount(pages.full, {
        initGenre: ' kpop ', initCategory: 'vocal,PIANO,vocal,INVALID',
        initStatus: 'ready', initSort: 'TITLE',
    });
    assert.equal(normalized.url(), '/?genre=KPOP&category=PIANO%2CVOCAL&status=READY&sort=title');
    const anon = mount(pages.anonymous, { initHasSheets: '1' });
    assert.deepEqual(anon.writes, ['/']);
    assert.equal(anon.visible().length, pages.full.rows.length);
    anon.input('band');
    anon.button('filterGenre', 'KPOP');
    assert.equal(anon.url(), '/?q=band&genre=KPOP');
    assert.ok(anon.writes.every(url => !url.includes('has_sheets')));
}

{
    // A server restriction on genre alone still allows arbitrary local searches.
    const p = mount(pages.genre);
    p.input('alpha');
    assert.deepEqual(p.visible(), [first, second]);
    p.input('Solo');
    assert.equal(p.visible().length, 1);
    p.click('search-clear-btn');
    assert.equal(p.visible().length, pages.genre.rows.length);
    assert.equal(p.url(), '/?genre=KPOP');
    assert.equal(p.timers.size, 0);
    assert.deepEqual(p.navigations, []);
}

{
    const p = mount(pages.search);
    assert.deepEqual(p.writes, []);
    assert.equal(p.url(), '/?q=Track&' + sorted);
    p.input('Tr');
    assert.equal(p.timers.size, 1);
    p.input('track alpha');
    p.search.fire('keydown', { key: 'Enter' });
    assert.equal(p.timers.size, 0);
    assert.deepEqual(p.navigations, []);
    assert.deepEqual(p.visible(), [first, second]);
    assert.equal(p.url(), '/?q=track+alpha&' + sorted);
    p.click('search-clear-btn');
    p.expectNavigation('/?' + sorted);
}

for (const [query, prefix] of [['Tr', 'q=Tr&'], ['', ''], ['new & different', 'q=new+%26+different&']]) {
    const p = mount(pages.search);
    p.input('Tra');
    p.input(query);
    assert.deepEqual(p.navigations, []);
    assert.deepEqual(p.writes, []);
    p.flushSearch();
    p.expectNavigation('/?' + prefix + sorted);
}

{
    const p = mount(pages.search);
    p.input('Other');
    p.sort('updated');
    assert.deepEqual(p.writes, []);
    p.search.fire('keydown', { key: 'Enter' });
    p.expectNavigation('/?q=Other&' + filters + '&sort=updated');
}

for (const [action, target] of [
    [p => p.click('reset-filters-btn'), '/'],
    [p => p.click('search-clear-btn'), '/?' + sorted],
    [p => p.button('filterCategory', 'VOCAL'),
        '/?q=Tr&genre=KPOP&category=PIANO&status=READY&has_sheets=1&setlist=1&sort=artist'],
    [p => p.button('filterGenre', 'JPOP'), '/?q=Tr&' + sorted.replace('KPOP', 'JPOP')],
    [p => p.button('filterStatus', 'READY'), '/?q=Tr&' + sorted.replace('status=READY&', '')],
    [p => p.button('filterToggle', 'hasSheets'), '/?q=Tr&' + sorted.replace('has_sheets=1&', '')],
    [p => p.button('filterToggle', 'setlistOnly'), '/?q=Tr&' + sorted.replace('setlist=1&', '')],
]) {
    const p = mount(pages.search);
    p.input('Tr');
    action(p);
    p.expectNavigation(target);
}

for (const [shortcut, param, field, value] of [
    ['all', '', null, null],
    ['sheets', 'has_sheets=1&', 'data-sheets', '0'],
    ['ready', 'status=READY&', 'data-status', 'PLANNED'],
    ['setlist', 'setlist=1&', 'data-setlist', '0'],
]) {
    const p = mount(pages.full);
    combine(p);
    p.sort('artist');
    p.button('statShortcut', shortcut);
    const target = '/?' + param + 'sort=artist';
    assert.equal(p.url(), target);
    assert.equal(p.search.value, '');
    assert.ok(!p.controls['search-clear-btn'].classList.contains('visible'));
    const expected = pages.full.rows.filter(row => !field || row[field] !== value);
    assert.deepEqual(new Set(p.visible()), new Set(expected.map(row => Number(row['data-song-id']))));
    assert.deepEqual(p.navigations, []);
    const server = mount(pages.search);
    server.input('Tr');
    server.button('statShortcut', shortcut);
    server.expectNavigation(target);
}

{
    const p = mount(pages.full);
    p.input('8');
    assert.deepEqual(p.visible(), [first, second]);
    assert.equal(p.url(), '/?q=8');
    p.input('#8');
    assert.deepEqual(p.visible(), [first, second]);
    assert.equal(p.url(), '/?q=%238');
    p.input('#008');
    assert.deepEqual(p.visible(), [first, second]);
    assert.equal(p.url(), '/?q=%23008');
    p.input('# 8');
    assert.deepEqual(p.visible(), [first, second]);
    p.input('8번');
    assert.deepEqual(p.visible(), [first, second]);
    p.input('#8번');
    assert.deepEqual(p.visible(), [first, second]);
    p.input('0');
    assert.deepEqual(p.visible(), [zero]);
    assert.equal(p.url(), '/?q=0');
    p.input('#000');
    assert.deepEqual(p.visible(), [zero]);
    assert.equal(p.url(), '/?q=%23000');
    p.input('9999');
    assert.deepEqual(p.visible(), []);
    assert.equal(p.url(), '/?q=9999');
    p.click('search-clear-btn');
    assert.equal(p.url(), '/');
    assert.equal(p.visible().length, pages.full.rows.length);
}
"""
