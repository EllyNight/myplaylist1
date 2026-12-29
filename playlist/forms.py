from django import forms
from django.core.exceptions import ValidationError

from .models import (
    ALLOWED_SHEET_EXTENSIONS,
    MAX_PG_INT32,
    MAX_SHEET_FILE_SIZE_MB,
    SheetMusic,
    Song,
    validate_sheet_file,
)


class SongForm(forms.ModelForm):
    category_parts = forms.MultipleChoiceField(
        choices=Song.PART_CHOICES,
        widget=forms.CheckboxSelectMultiple(attrs={'class': 'part-checkbox-input'}),
        required=False,
        label='연주 파트 (중복 선택 가능)',
    )

    class Meta:
        model = Song
        fields = [
            'number',
            'title',
            'artist',
            'category',
            'genre',
            'status',
            'song_key',
            'bpm',
            'reference_url',
            'memo',
            'is_setlist',
        ]
        widgets = {
            'number': forms.NumberInput(
                attrs={
                    'class': 'form-input',
                    'placeholder': '예: 152',
                    'min': 1,
                }
            ),
            'title': forms.TextInput(
                attrs={
                    'class': 'form-input',
                    'placeholder': '곡 제목을 입력하세요',
                    'required': True,
                }
            ),
            'artist': forms.TextInput(
                attrs={
                    'class': 'form-input',
                    'placeholder': '아티스트 이름을 입력하세요',
                    'required': True,
                }
            ),
            'category': forms.Select(attrs={'class': 'form-select'}),
            'genre': forms.Select(attrs={'class': 'form-select'}),
            'status': forms.Select(attrs={'class': 'form-select'}),
            'song_key': forms.TextInput(
                attrs={
                    'class': 'form-input',
                    'placeholder': '예: 원키, +2키, -1키, Cm',
                }
            ),
            'bpm': forms.NumberInput(
                attrs={
                    'class': 'form-input',
                    'placeholder': '예: 128',
                    'min': 20,
                    'max': 320,
                }
            ),
            'reference_url': forms.URLInput(
                attrs={
                    'class': 'form-input',
                    'placeholder': 'https://www.youtube.com/watch?v=...',
                }
            ),
            'memo': forms.Textarea(
                attrs={
                    'class': 'form-textarea',
                    'rows': 5,
                    'placeholder': '코드 진행, 주법, 브릿지 전조, 합주 주의사항 등 연주 메모를 남겨보세요.',
                }
            ),
            'is_setlist': forms.CheckboxInput(attrs={'class': 'form-checkbox'}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['category'].required = False
        self.fields['genre'].choices = [('', '미분류 (선택 안 함)'), *Song.Genre.choices]
        if self.instance and self.instance.pk:
            self.fields['category_parts'].initial = self.instance.category_parts
        else:
            self.fields['category_parts'].initial = ['PIANO', 'BAND']

    def clean(self):
        cleaned_data = super().clean()
        parts = cleaned_data.get('category_parts') or []
        legacy_category = cleaned_data.get('category')

        if parts:
            resolved = Song.category_from_parts(parts)
            if not resolved:
                self.add_error('category_parts', '유효한 연주 파트를 선택해 주세요.')
            else:
                cleaned_data['category'] = resolved
        elif legacy_category:
            # 기존 단일 category POST 요청 호환
            cleaned_data['category'] = legacy_category
        else:
            self.add_error(
                'category_parts',
                '최소 하나의 연주 파트(Piano, Band, Vocal)를 선택해 주세요.',
            )

        return cleaned_data


class SheetMusicUpdateForm(forms.ModelForm):
    class Meta:
        model = SheetMusic
        fields = ['label', 'order']
        widgets = {
            'label': forms.TextInput(
                attrs={
                    'class': 'form-input form-input-sm',
                    'placeholder': '악보 라벨 (예: 피아노 솔로)',
                }
            ),
            'order': forms.NumberInput(
                attrs={
                    'class': 'form-input form-input-sm',
                    'min': 1,
                    'max': MAX_PG_INT32,
                }
            ),
        }


def validate_uploaded_sheet(uploaded_file):
    """업로드된 악보 파일을 검증하고 (성공 여부, 한국어 에러 메시지)를 반환합니다."""
    try:
        validate_sheet_file(uploaded_file)
    except ValidationError as exc:
        return False, ' '.join(exc.messages)
    return True, ''


def is_allowed_sheet_file(uploaded_file):
    ok, _ = validate_uploaded_sheet(uploaded_file)
    return ok
