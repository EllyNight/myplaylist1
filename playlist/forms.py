from django import forms

from .models import ALLOWED_SHEET_EXTENSIONS, SheetMusic, Song


class SongForm(forms.ModelForm):
    class Meta:
        model = Song
        fields = [
            'number',
            'title',
            'artist',
            'category',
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
                }
            ),
        }


def is_allowed_sheet_file(uploaded_file):
    name = (uploaded_file.name or '').lower()
    return any(name.endswith(f'.{ext}') for ext in ALLOWED_SHEET_EXTENSIONS)
