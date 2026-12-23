from django.core.management.base import BaseCommand

from playlist.models import Song

# 공개 저장소용 기본 샘플 데이터 (실제 개인 플레이리스트는 DB에서만 관리)
INITIAL_SONGS = [
    {"number": 1, "title": "Canon in D (Sample)", "artist": "Johann Pachelbel"},
    {"number": 2, "title": "Autumn Leaves (Sample)", "artist": "Jazz Standard"},
]


class Command(BaseCommand):
    help = "샘플 곡 2개를 중복 없이(get_or_create) 초기 데이터로 적재합니다."

    def handle(self, *args, **options):
        created_count = 0
        existing_count = 0

        for item in INITIAL_SONGS:
            _, created = Song.objects.get_or_create(
                title=item["title"],
                artist=item["artist"],
                defaults={"number": item["number"]},
            )
            if created:
                created_count += 1
            else:
                existing_count += 1

        total = Song.objects.count()
        self.stdout.write(
            self.style.SUCCESS(
                f"샘플 시드 완료: 신규 생성 {created_count}곡, 기존 유지 {existing_count}곡 (전체 {total}곡)"
            )
        )
