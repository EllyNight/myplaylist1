from .utils import can_view_sheets


def sheet_permissions(request):
    """모든 템플릿에 악보 열람 권한 플래그(can_view_sheets)를 일관되게 전달합니다."""
    return {
        'can_view_sheets': can_view_sheets(getattr(request, 'user', None)),
    }
