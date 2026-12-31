import os

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models, transaction
from django.db.models.signals import post_save
from django.db.utils import OperationalError, ProgrammingError
from django.dispatch import receiver
from django.urls import reverse
from django.utils import timezone


ALLOWED_SHEET_EXTENSIONS = ['pdf', 'png', 'jpg', 'jpeg', 'webp']
IMAGE_SHEET_EXTENSIONS = {'.png', '.jpg', '.jpeg', '.webp'}
MAX_SHEET_FILE_SIZE_MB = 15
MAX_SHEET_FILE_SIZE = MAX_SHEET_FILE_SIZE_MB * 1024 * 1024
MAX_PG_INT32 = 2147483647


_SHEET_MAGIC_CHECKS = {
    'pdf': lambda h: h.startswith(b'%PDF-'),
    'png': lambda h: h.startswith(b'\x89PNG\r\n\x1a\n'),
    'jpg': lambda h: h.startswith(b'\xff\xd8\xff'),
    'jpeg': lambda h: h.startswith(b'\xff\xd8\xff'),
    'webp': lambda h: len(h) >= 12 and h[:4] == b'RIFF' and h[8:12] == b'WEBP',
}


def validate_sheet_file(value):
    """악보 업로드 파일 확장자(대소문자 무관), 최대 용량(15MB) 및 파일 시그니처(매직 바이트)를 검증합니다."""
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
    magic_check = _SHEET_MAGIC_CHECKS.get(ext)
    if magic_check and hasattr(value, 'read'):
        pos = None
        try:
            if hasattr(value, 'tell'):
                pos = value.tell()
            header = value.read(16) or b''
        finally:
            if pos is not None and hasattr(value, 'seek'):
                value.seek(pos)
            elif hasattr(value, 'seek'):
                value.seek(0)
        if not magic_check(header):
            raise ValidationError(
                '파일 내용이 확장자와 일치하지 않거나 손상된 악보 파일입니다.'
            )


class Song(models.Model):
    class Category(models.TextChoices):
        PIANO = 'PIANO', 'Piano'
        BAND = 'BAND', 'Band'
        BOTH = 'BOTH', 'Piano & Band'
        VOCAL = 'VOCAL', 'Vocal'
        PIANO_VOCAL = 'PIANO_VOCAL', 'Piano + Vocal'
        BAND_VOCAL = 'BAND_VOCAL', 'Band + Vocal'
        ALL = 'ALL', 'Piano & Band + Vocal'

    PART_CHOICES = [
        ('PIANO', 'Piano'),
        ('BAND', 'Band'),
        ('VOCAL', 'Vocal'),
    ]

    CATEGORY_PARTS_MAP = {
        Category.PIANO: ['PIANO'],
        Category.BAND: ['BAND'],
        Category.BOTH: ['PIANO', 'BAND'],
        Category.VOCAL: ['VOCAL'],
        Category.PIANO_VOCAL: ['PIANO', 'VOCAL'],
        Category.BAND_VOCAL: ['BAND', 'VOCAL'],
        Category.ALL: ['PIANO', 'BAND', 'VOCAL'],
    }

    PARTS_TO_CATEGORY_MAP = {
        frozenset({'PIANO'}): Category.PIANO,
        frozenset({'BAND'}): Category.BAND,
        frozenset({'PIANO', 'BAND'}): Category.BOTH,
        frozenset({'VOCAL'}): Category.VOCAL,
        frozenset({'PIANO', 'VOCAL'}): Category.PIANO_VOCAL,
        frozenset({'BAND', 'VOCAL'}): Category.BAND_VOCAL,
        frozenset({'PIANO', 'BAND', 'VOCAL'}): Category.ALL,
    }

    class Status(models.TextChoices):
        READY = 'READY', '완곡 가능'
        PRACTICING = 'PRACTICING', '연습 중'
        PLANNED = 'PLANNED', '연습 예정'

    class Genre(models.TextChoices):
        KPOP = 'KPOP', 'K-POP'
        JPOP = 'JPOP', 'J-POP'
        POP = 'POP', 'POP'
        OTHER = 'OTHER', '기타'

    play_count = models.PositiveIntegerField(default=0, verbose_name='누적 연주 횟수')
    last_played_at = models.DateTimeField(null=True, blank=True, verbose_name='마지막 연주 시각')

    @property
    def is_played_today(self):
        return self.last_played_at is not None and timezone.localdate(self.last_played_at) == timezone.localdate()

    number = models.PositiveIntegerField(
        null=True,
        blank=True,
        verbose_name='곡 번호',
        help_text='목록 정렬용 번호 (선택 사항)',
    )
    title = models.CharField(max_length=200, verbose_name='노래 제목')
    artist = models.CharField(max_length=200, verbose_name='아티스트')
    category = models.CharField(
        max_length=20,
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
    genre = models.CharField(
        max_length=10,
        choices=Genre.choices,
        blank=True,
        default='',
        verbose_name='장르',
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
    is_ai_scanned = models.BooleanField(
        default=False,
        verbose_name='AI 스캔 완료 여부',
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

    @classmethod
    def category_from_parts(cls, parts):
        """선택된 파트 목록(PIANO/BAND/VOCAL)을 대응하는 Category 코드로 변환합니다."""
        valid = {'PIANO', 'BAND', 'VOCAL'}
        selected = frozenset(p.upper() for p in parts if p and p.upper() in valid)
        return cls.PARTS_TO_CATEGORY_MAP.get(selected)

    @classmethod
    def badges_for_category(cls, category_code):
        """카테고리 코드에 대한 화면 표시용 (css_code, label) 배지 리스트를 반환합니다."""
        mapping = {
            cls.Category.PIANO: [('PIANO', 'Piano')],
            cls.Category.BAND: [('BAND', 'Band')],
            cls.Category.BOTH: [('BOTH', 'Piano & Band')],
            cls.Category.VOCAL: [('VOCAL', 'Vocal')],
            cls.Category.PIANO_VOCAL: [('PIANO', 'Piano'), ('VOCAL', 'Vocal')],
            cls.Category.BAND_VOCAL: [('BAND', 'Band'), ('VOCAL', 'Vocal')],
            cls.Category.ALL: [('BOTH', 'Piano & Band'), ('VOCAL', 'Vocal')],
        }
        return mapping.get(category_code, [('BOTH', 'Piano & Band')])

    @property
    def category_parts(self):
        return list(self.CATEGORY_PARTS_MAP.get(self.category, ['PIANO', 'BAND']))

    @property
    def category_parts_csv(self):
        return ','.join(self.category_parts)

    @property
    def category_badges(self):
        return self.badges_for_category(self.category)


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


class UserProfile(models.Model):
    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='profile',
        verbose_name='사용자',
    )
    is_sheet_approved = models.BooleanField(
        default=False,
        verbose_name='악보 열람 승인',
        help_text='체크하면 일반 사용자도 악보 뷰어 및 파일에 접근할 수 있습니다. (스태프/슈퍼유저는 항상 허용)',
    )

    class Meta:
        verbose_name = '사용자 프로필'
        verbose_name_plural = '사용자 프로필 목록'

    def __str__(self):
        status = '승인' if self.is_sheet_approved else '미승인'
        return f'{self.user.username} ({status})'


@receiver(post_save, sender=settings.AUTH_USER_MODEL)
def ensure_user_profile(sender, instance, created, **kwargs):
    if created and not kwargs.get('raw', False):
        UserProfile.objects.get_or_create(user=instance)


class SongRequest(models.Model):
    class Status(models.TextChoices):
        PENDING = 'PENDING', '승인대기'
        WAITING = 'WAITING', '대기중'
        PLAYING = 'PLAYING', '연주중'
        DONE = 'DONE', '완료'
        SKIPPED = 'SKIPPED', '패스'

    song = models.ForeignKey(
        Song,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name='requests',
        verbose_name='연결된 곡',
    )
    song_title = models.CharField(max_length=200, verbose_name='신청곡 제목')
    requester = models.CharField(max_length=100, verbose_name='신청자')
    message = models.CharField(max_length=200, blank=True, verbose_name='신청 메모')
    status = models.CharField(
        max_length=10,
        choices=Status.choices,
        default=Status.WAITING,
        verbose_name='상태',
    )
    created_at = models.DateTimeField(auto_now_add=True, verbose_name='신청 시각')
    queue_order = models.PositiveIntegerField(default=0, verbose_name='대기열 순서')
    play_counted = models.BooleanField(default=False, verbose_name='연주 횟수 반영 여부')
    completed_at = models.DateTimeField(null=True, blank=True, verbose_name='처리 시각')

    class Meta:
        ordering = ['created_at', 'id']
        verbose_name = '신청곡'
        verbose_name_plural = '신청곡 목록'

    def __str__(self):
        title = self.song.title if self.song else self.song_title
        return f'[{self.get_status_display()}] {title} — {self.requester}'


class OverlaySetting(models.Model):
    class Position(models.TextChoices):
        TOP_LEFT = 'top-left', '좌측 상단'
        TOP_RIGHT = 'top-right', '우측 상단'
        BOTTOM_LEFT = 'bottom-left', '좌측 하단'
        BOTTOM_RIGHT = 'bottom-right', '우측 하단'

    position = models.CharField(
        max_length=20,
        choices=Position.choices,
        default=Position.TOP_LEFT,
        verbose_name='위치',
    )
    margin_x = models.IntegerField(default=24, verbose_name='좌우 여백 (px)')
    margin_y = models.IntegerField(default=24, verbose_name='상하 여백 (px)')
    accent_color = models.CharField(max_length=7, default='#38bdf8', verbose_name='강조색')
    text_color = models.CharField(max_length=7, default='#ffffff', verbose_name='글자색')
    bg_color = models.CharField(max_length=7, default='#0f172a', verbose_name='배경색')
    bg_opacity = models.IntegerField(default=70, verbose_name='배경 불투명도 (%)')
    font_size = models.IntegerField(default=16, verbose_name='기본 글자 크기 (px)')
    max_items = models.IntegerField(default=5, verbose_name='대기열 최대 표시 곡 수')

    class Meta:
        verbose_name = 'OBS 오버레이 설정'
        verbose_name_plural = 'OBS 오버레이 설정'

    def __str__(self):
        return f'OBS 오버레이 설정 ({self.get_position_display()}, {self.font_size}px)'

    @classmethod
    def default_dict(cls):
        return {
            'position': cls.Position.TOP_LEFT,
            'margin_x': 24,
            'margin_y': 24,
            'accent_color': '#38bdf8',
            'text_color': '#ffffff',
            'bg_color': '#0f172a',
            'bg_opacity': 70,
            'font_size': 16,
            'max_items': 5,
        }

    @classmethod
    def get_solo(cls):
        obj, _ = cls.objects.get_or_create(pk=1)
        return obj

    @classmethod
    def get_solo_dict(cls):
        try:
            with transaction.atomic():
                return cls.get_solo().to_dict()
        except (OperationalError, ProgrammingError):
            return cls.default_dict()

    def to_dict(self):
        return {
            'position': self.position,
            'margin_x': self.margin_x,
            'margin_y': self.margin_y,
            'accent_color': self.accent_color,
            'text_color': self.text_color,
            'bg_color': self.bg_color,
            'bg_opacity': self.bg_opacity,
            'font_size': self.font_size,
            'max_items': self.max_items,
        }


class SiteSetting(models.Model):
    was_live = models.BooleanField(default=False, verbose_name='직전 방송 상태')
    recent_requests_reset_at = models.DateTimeField(null=True, blank=True, verbose_name='최근 처리 내역 리셋 시각')
    site_name = models.CharField(
        max_length=100,
        default='My Playlist',
        verbose_name='사이트 이름',
    )
    chzzk_channel_id = models.CharField(
        max_length=100,
        blank=True,
        default='',
        verbose_name='치지직 채널 ID',
    )
    auto_detect_live = models.BooleanField(
        default=True,
        verbose_name='치지직 자동 방송 감지',
    )
    manual_live_override = models.BooleanField(
        default=False,
        verbose_name='수동 방송 ON (강제 활성화)',
    )
    auto_approve_requests = models.BooleanField(
        default=True,
        verbose_name='신청곡 자동 승인',
    )
    updated_at = models.DateTimeField(auto_now=True, verbose_name='수정일')

    class Meta:
        verbose_name = '사이트 설정'
        verbose_name_plural = '사이트 설정'

    def __str__(self):
        return self.site_name

    @classmethod
    def get_stream_defaults(cls):
        return {
            'chzzk_channel_id': '',
            'auto_detect_live': True,
            'manual_live_override': False,
            'auto_approve_requests': True,
        }

    def to_stream_dict(self):
        return {
            'chzzk_channel_id': (self.chzzk_channel_id or '').strip(),
            'auto_detect_live': bool(self.auto_detect_live),
            'manual_live_override': bool(self.manual_live_override),
            'auto_approve_requests': bool(self.auto_approve_requests),
        }

    @classmethod
    def get_solo(cls):
        obj, _ = cls.objects.get_or_create(pk=1)
        return obj

    @classmethod
    def get_site_name(cls):
        try:
            with transaction.atomic():
                name = (cls.get_solo().site_name or '').strip()
            return name or 'My Playlist'
        except (OperationalError, ProgrammingError):
            return 'My Playlist'
