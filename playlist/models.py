import os

from django.core.exceptions import ValidationError
from django.db import models
from django.urls import reverse


ALLOWED_SHEET_EXTENSIONS = ['pdf', 'png', 'jpg', 'jpeg', 'webp']
IMAGE_SHEET_EXTENSIONS = {'.png', '.jpg', '.jpeg', '.webp'}
MAX_SHEET_FILE_SIZE_MB = 15
MAX_SHEET_FILE_SIZE = MAX_SHEET_FILE_SIZE_MB * 1024 * 1024


def validate_sheet_file(value):
    """악보 업로드 파일 확장자(대소문자 무관) 및 최대 용량(15MB)을 검증합니다."""
    if not value:
        return
    ext = os.path.splitext(value.name or '')[1].lower().lstrip('.')
    if ext not in ALLOWED_SHEET_EXTENSIONS:
        raise ValidationError(
            '지원하지 않는 파일 형식입니다. PDF, PNG, JPG, JPEG, WEBP 파일만 업로드할 수 있습니다.'
        )
    file_size = getattr(value, 'size', 0) or 0
    if file_size > MAX_SHEET_FILE_SIZE:
        raise ValidationError(
            f'파일 용량은 최대 {MAX_SHEET_FILE_SIZE_MB}MB 이하만 업로드할 수 있습니다.'
        )


class Song(models.Model):
    class Category(models.TextChoices):
        PIANO = 'PIANO', 'Piano'
        BAND = 'BAND', 'Band'
        BOTH = 'BOTH', 'Piano & Band'
        VOCAL = 'VOCAL', 'Vocal'

    class Status(models.TextChoices):
        READY = 'READY', '완곡 가능'
        PRACTICING = 'PRACTICING', '연습 중'
        PLANNED = 'PLANNED', '연습 예정'

    number = models.PositiveIntegerField(
        null=True,
        blank=True,
        verbose_name='곡 번호',
        help_text='목록 정렬용 번호 (선택 사항)',
    )
    title = models.CharField(max_length=200, verbose_name='노래 제목')
    artist = models.CharField(max_length=200, verbose_name='아티스트')
    category = models.CharField(
        max_length=10,
        choices=Category.choices,
        default=Category.BOTH,
        verbose_name='연주 파트',
    )
    status = models.CharField(
        max_length=15,
        choices=Status.choices,
        default=Status.PRACTICING,
        verbose_name='연습 상태',
    )
    song_key = models.CharField(
        max_length=50,
        blank=True,
        verbose_name='연주 키',
        help_text='예: 원키, +2키, -1키, Cm',
    )
    bpm = models.PositiveIntegerField(
        null=True,
        blank=True,
        verbose_name='템포 (BPM)',
    )
    reference_url = models.URLField(
        blank=True,
        verbose_name='참고 영상 링크',
        help_text='유튜브, 릴스, 커버 영상 등 URL',
    )
    memo = models.TextField(
        blank=True,
        verbose_name='연주 메모',
        help_text='코드 진행, 주법, 합주 주의사항 등을 자유롭게 기록하세요.',
    )
    is_setlist = models.BooleanField(
        default=False,
        verbose_name='셋리스트 즐겨찾기',
    )
    created_at = models.DateTimeField(auto_now_add=True, verbose_name='등록일')
    updated_at = models.DateTimeField(auto_now=True, verbose_name='수정일')

    class Meta:
        ordering = ['number', 'title', 'id']
        verbose_name = '곡'
        verbose_name_plural = '곡 목록'

    def __str__(self):
        prefix = f'#{self.number} ' if self.number is not None else ''
        return f'{prefix}{self.title} - {self.artist}'

    def get_absolute_url(self):
        return reverse('playlist:song_detail', kwargs={'pk': self.pk})


class SheetMusic(models.Model):
    song = models.ForeignKey(
        Song,
        on_delete=models.CASCADE,
        related_name='sheets',
        verbose_name='곡',
    )
    label = models.CharField(
        max_length=100,
        default='기본 악보',
        verbose_name='악보 라벨',
        help_text='예: 피아노 솔로, 밴드 스코어, 코드표',
    )
    file = models.FileField(
        upload_to='sheets/%Y/%m/',
        validators=[validate_sheet_file],
        verbose_name='악보 파일',
    )
    order = models.PositiveIntegerField(
        default=1,
        verbose_name='표시 순서',
    )
    uploaded_at = models.DateTimeField(auto_now_add=True, verbose_name='업로드일')

    class Meta:
        ordering = ['order', 'uploaded_at', 'id']
        verbose_name = '악보'
        verbose_name_plural = '악보 목록'

    def __str__(self):
        return f'{self.song.title} - {self.label}'

    @property
    def extension(self):
        if not self.file:
            return ''
        return os.path.splitext(self.file.name)[1].lower()

    @property
    def filename(self):
        if not self.file:
            return ''
        return os.path.basename(self.file.name)

    def is_pdf(self):
        return self.extension == '.pdf'

    def is_image(self):
        return self.extension in IMAGE_SHEET_EXTENSIONS
