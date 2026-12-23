from django.core.exceptions import ObjectDoesNotExist


def can_manage_stream(user):
    """최고 관리자(is_superuser=True) 전용 권한: 신청곡 관리, 방송 감지/수동 ON·OFF, OBS 오버레이, 사이트 이름."""
    return bool(
        user
        and getattr(user, 'is_authenticated', False)
        and getattr(user, 'is_superuser', False)
    )


def can_edit_playlist(user):
    """하위 관리자 이상(is_superuser 또는 is_staff) 권한: 곡/악보 편집, 일괄 작업, AI 스캔."""
    return bool(
        user
        and getattr(user, 'is_authenticated', False)
        and (getattr(user, 'is_superuser', False) or getattr(user, 'is_staff', False))
    )


def can_view_sheets(user):
    """로그인한 슈퍼유저/스태프 또는 악보 열람 승인된 일반 사용자에게만 True를 반환합니다."""
    if not user or not getattr(user, 'is_authenticated', False):
        return False
    if getattr(user, 'is_superuser', False) or getattr(user, 'is_staff', False):
        return True
    for attr in ('profile', 'userprofile'):
        try:
            profile = getattr(user, attr, None)
        except ObjectDoesNotExist:
            profile = None
        if profile is not None:
            return bool(getattr(profile, 'is_sheet_approved', False))
    return False
