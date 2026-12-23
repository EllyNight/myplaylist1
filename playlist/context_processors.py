from .models import SiteSetting
from .services.chzzk import get_live_state
from .utils import can_edit_playlist, can_manage_stream, can_view_sheets


def sheet_permissions(request):
    """모든 템플릿에 4단계 권한 플래그를 일관되게 전달합니다."""
    user = getattr(request, 'user', None)
    return {
        'can_manage_stream': can_manage_stream(user),
        'can_edit_playlist': can_edit_playlist(user),
        'can_view_sheets': can_view_sheets(user),
    }


def site_settings(request):
    """모든 템플릿에 동적 사이트 이름(site_name)과 방송/승인 상태를 전달합니다."""
    live_state = get_live_state()
    return {
        'site_name': SiteSetting.get_site_name(),
        'is_live': live_state['is_live'],
        'auto_approve_requests': live_state['auto_approve_requests'],
    }
