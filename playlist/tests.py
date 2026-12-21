import tempfile

from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse

from playlist.models import SheetMusic, Song


@override_settings(MEDIA_ROOT=tempfile.mkdtemp())
class PlaylistAppTests(TestCase):
    def test_seed_songs_command_idempotent(self):
        call_command('seed_songs')
        self.assertEqual(Song.objects.count(), 151)

        # Running twice should not create duplicates
        call_command('seed_songs')
        self.assertEqual(Song.objects.count(), 151)

        first = Song.objects.get(number=1)
        last = Song.objects.get(number=151)
        self.assertEqual(first.title, '너에게 닿기를')
        self.assertEqual(first.artist, '10cm')
        self.assertEqual(last.title, '恋')
        self.assertEqual(last.artist, '호시노 겐')

    def test_song_crud_and_ajax_endpoints(self):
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

        # List and detail views
        self.assertEqual(self.client.get(reverse('playlist:song_list')).status_code, 200)
        detail_resp = self.client.get(reverse('playlist:song_detail', args=[song.pk]))
        self.assertEqual(detail_resp.status_code, 200)
        self.assertContains(detail_resp, '테스트 곡')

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

    def test_sheet_music_upload_update_delete_and_type_helpers(self):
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
