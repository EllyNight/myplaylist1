import hashlib
from pathlib import Path

from .models import SiteSetting
from .services.chzzk import get_live_state
from .utils import can_edit_playlist, can_manage_stream, can_view_sheets


def _compute_static_version():
    """프로세스 기동 시 1회 CSS/JS 콘텐츠 해시를 계산해 브라우저 캐시를 무효화합니다."""
    digest = hashlib.sha256()
    static_dir = Path(__file__).resolve().parent / 'static' / 'playlist'
    for rel_path in ('css/style.css', 'js/app.js'):
        target = static_dir / rel_path
        try:
            digest.update(target.read_bytes())
        except OSError:
            continue
    return digest.hexdigest()[:10]


_STATIC_VERSION = _compute_static_version()


def sheet_permissions(request):
    """모든 템플릿에 4단계 권한 플래그를 일관되게 전달합니다."""
    user = getattr(request, 'user', None)
    return {
        'can_manage_stream': can_manage_stream(user),
        'can_edit_playlist': can_edit_playlist(user),
        'can_view_sheets': can_view_sheets(user),
    }


def site_settings(request):
    """모든 템플릿에 동적 사이트 이름(site_name), 정적 자산 버전, 방송/승인 상태를 전달합니다."""
    live_state = get_live_state()
    return {
        'site_name': SiteSetting.get_site_name(),
        'is_live': live_state['is_live'],
        'auto_approve_requests': live_state['auto_approve_requests'],
        'static_version': _STATIC_VERSION,
    }
