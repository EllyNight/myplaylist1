from django.core.exceptions import ObjectDoesNotExist


def can_view_sheets(user):
    """로그인한 슈퍼유저/스태프 또는 악보 열람 승인된 사용자에게만 True를 반환합니다."""
    if not user or not getattr(user, 'is_authenticated', False):
        return False
    if getattr(user, 'is_superuser', False) or getattr(user, 'is_staff', False):
        return True
    try:
        profile = user.profile
    except (AttributeError, ObjectDoesNotExist):
        return False
    return bool(profile.is_sheet_approved)
