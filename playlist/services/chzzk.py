import json
import urllib.error
import urllib.request

from django.core.cache import cache
from django.db import transaction
from django.db.utils import OperationalError, ProgrammingError
from django.utils import timezone

from playlist.models import SiteSetting

CHZZK_LIVE_STATUS_URL = 'https://api.chzzk.naver.com/polling/v2/channels/{channel_id}/live-status'
CHZZK_CACHE_TTL = 60
CHZZK_REQUEST_TIMEOUT = 3
CHZZK_USER_AGENT = (
    'Mozilla/5.0 (Windows NT 10.0; Win64; x64) '
    'AppleWebKit/537.36 (KHTML, like Gecko) '
    'Chrome/124.0.0.0 Safari/537.36'
)


def _cache_key(channel_id):
    return f'chzzk_live_status:{channel_id}'


def invalidate_chzzk_cache(channel_id):
    cid = (channel_id or '').strip()
    if cid:
        cache.delete(_cache_key(cid))


def check_chzzk_live(channel_id, force_refresh=False):
    """치지직 live-status API를 조회해 60초간 캐싱한 결과를 반환합니다."""
    cid = (channel_id or '').strip()
    if not cid:
        return {
            'live': False,
            'status': 'unconfigured',
            'title': '',
            'cached': False,
            'error': '',
        }

    key = _cache_key(cid)
    if not force_refresh:
        cached = cache.get(key)
        if isinstance(cached, dict):
            return {**cached, 'cached': True}

    url = CHZZK_LIVE_STATUS_URL.format(channel_id=cid)
    req = urllib.request.Request(
        url,
        headers={
            'User-Agent': CHZZK_USER_AGENT,
            'Accept': 'application/json',
        },
        method='GET',
    )

    try:
        with urllib.request.urlopen(req, timeout=CHZZK_REQUEST_TIMEOUT) as resp:
            raw = resp.read().decode('utf-8', errors='replace')
        data = json.loads(raw)
        content = data.get('content') if isinstance(data, dict) else None
        if not isinstance(content, dict):
            result = {
                'live': False,
                'status': 'offline',
                'title': '',
                'cached': False,
                'error': '',
            }
        else:
            is_open = str(content.get('status') or '').upper() == 'OPEN'
            title = str(content.get('liveTitle') or '').strip()[:120]
            result = {
                'live': is_open,
                'status': 'live' if is_open else 'offline',
                'title': title if is_open else '',
                'cached': False,
                'error': '',
            }
    except (urllib.error.URLError, TimeoutError, ValueError, OSError, Exception) as exc:
        result = {
            'live': False,
            'status': 'error',
            'title': '',
            'cached': False,
            'error': str(exc)[:180],
        }

    cache.set(key, result, CHZZK_CACHE_TTL)
    return result


def get_live_state(force_refresh=False):
    """SiteSetting과 치지직 API 캐시를 종합해 최종 방송 상태(is_live)와 설정을 반환합니다."""
    try:
        with transaction.atomic():
            setting = SiteSetting.get_solo()
            stream_cfg = setting.to_stream_dict()
    except (OperationalError, ProgrammingError):
        setting = None
        stream_cfg = SiteSetting.get_stream_defaults()

    chzzk_channel_id = stream_cfg['chzzk_channel_id']
    auto_detect_live = stream_cfg['auto_detect_live']
    manual_live_override = stream_cfg['manual_live_override']
    auto_approve_requests = stream_cfg['auto_approve_requests']

    if auto_detect_live and chzzk_channel_id:
        chzzk_info = check_chzzk_live(chzzk_channel_id, force_refresh=force_refresh)
    elif not auto_detect_live:
        chzzk_info = {
            'live': False,
            'status': 'disabled',
            'title': '',
            'cached': False,
            'error': '',
        }
    else:
        chzzk_info = {
            'live': False,
            'status': 'unconfigured',
            'title': '',
            'cached': False,
            'error': '',
        }

    is_live = bool(manual_live_override or (auto_detect_live and chzzk_info['live']))
    recent_reset_triggered = False
    if setting and setting.was_live != is_live and (is_live or chzzk_info['status'] != 'error'):
        # Lock only after the network call and recheck concurrent polls/settings changes.
        with transaction.atomic():
            setting = SiteSetting.objects.select_for_update().get(pk=setting.pk)
            if setting.was_live != is_live and setting.to_stream_dict() == stream_cfg:
                setting.was_live = is_live
                fields = ['was_live', 'updated_at']
                if not is_live:
                    setting.recent_requests_reset_at = timezone.now()
                    fields.append('recent_requests_reset_at')
                    recent_reset_triggered = True
                setting.save(update_fields=fields)
    reset_at = setting.recent_requests_reset_at if setting else None
    return {
        'recent_requests_reset_at': reset_at.isoformat() if reset_at else None,
        'recent_reset_triggered': recent_reset_triggered,
        'is_live': is_live,
        'manual_live_override': manual_live_override,
        'auto_detect_live': auto_detect_live,
        'auto_approve_requests': auto_approve_requests,
        'chzzk_channel_id': chzzk_channel_id,
        'chzzk_status': chzzk_info['status'],
        'chzzk_live': chzzk_info['live'],
        'chzzk_title': chzzk_info['title'],
        'chzzk_error': chzzk_info['error'],
        'chzzk_cached': chzzk_info['cached'],
    }
