import json
import os
import re

from django.conf import settings


_PLACEHOLDER_KEYS = {
    '',
    '여기에_본인_API_키_입력',
    'your-gemini-api-key',
    'replace-with-gemini-api-key',
}

_EXT_TO_MIME = {
    '.png': 'image/png',
    '.jpg': 'image/jpeg',
    '.jpeg': 'image/jpeg',
    '.webp': 'image/webp',
}

_SCAN_PROMPT = (
    'You are an expert sheet music analyst. Examine the first page of this musical score carefully.\n'
    'Extract ONLY the following two fields as strict JSON:\n'
    '1. "bpm": tempo BPM as an integer between 20 and 320 if explicitly shown (e.g., "♩ = 83", "BPM 120", "♪=140"), otherwise null.\n'
    '2. "key": musical key signature as a concise standard string (e.g., "C", "G", "Am", "Em", "Bb", "F#m", "Eb", "C#m") '
    'by combining the key signature (sharps/flats on the staff), the first/final chords if shown, and any printed Key label. '
    'Return null if it cannot be determined.\n'
    'Respond ONLY with valid JSON like {"bpm": 83, "key": "G"}.'
)


class SheetScanError(Exception):
    """악보 AI 스캔 과정에서 발생하는 사용자 노출 가능 오류."""

    def __init__(self, message, status_code=502):
        super().__init__(message)
        self.message = message
        self.status_code = status_code


class SheetScanConfigError(SheetScanError):
    """Gemini API 키 등 설정 누락 오류."""

    def __init__(self, message):
        super().__init__(message, status_code=400)


def get_gemini_api_key():
    raw_key = (
        os.environ.get('gemini-api-key')
        or os.environ.get('GEMINI_API_KEY')
        or getattr(settings, 'GEMINI_API_KEY', '')
        or ''
    ).strip()
    if raw_key in _PLACEHOLDER_KEYS:
        raise SheetScanConfigError(
            'Gemini API 키가 설정되지 않았습니다. 프로젝트 루트의 .env 파일에 gemini-api-key를 입력해 주세요.'
        )
    return raw_key


def get_gemini_model():
    return (
        os.environ.get('GEMINI_MODEL')
        or getattr(settings, 'GEMINI_MODEL', '')
        or 'gemini-helium'
    ).strip()


def pick_primary_sheet(song):
    """곡의 악보 중 첫 번째 PDF 악보를 우선 선택하고, 없으면 첫 번째 이미지 악보를 반환합니다."""
    sheets = list(song.sheets.all())
    if not sheets:
        return None
    for sheet in sheets:
        if sheet.is_pdf():
            return sheet
    for sheet in sheets:
        if sheet.is_image():
            return sheet
    return None


def render_first_sheet_to_png_bytes(song):
    """곡의 첫 번째 PDF(또는 이미지) 악보 1페이지를 고해상도 PNG 메모리 바이트로 변환합니다."""
    sheet = pick_primary_sheet(song)
    if not sheet or not sheet.file:
        raise SheetScanError('스캔할 PDF 또는 이미지 악보 파일이 등록되어 있지 않습니다.', status_code=400)

    try:
        file_path = sheet.file.path
    except NotImplementedError:
        file_path = None

    if not file_path or not os.path.exists(file_path):
        raise SheetScanError('등록된 악보 파일을 서버에서 찾을 수 없습니다.', status_code=404)

    try:
        import fitz  # PyMuPDF
    except ImportError as exc:
        raise SheetScanConfigError(
            'pymupdf 패키지가 설치되지 않았습니다. `pip install pymupdf`를 실행해 주세요.'
        ) from exc

    if sheet.is_pdf():
        try:
            with fitz.open(file_path) as doc:
                if doc.page_count < 1:
                    raise SheetScanError('PDF 파일에 읽을 수 있는 페이지가 없습니다.', status_code=400)
                page = doc.load_page(0)
                pix = page.get_pixmap(matrix=fitz.Matrix(2.0, 2.0), alpha=False)
                return pix.tobytes('png'), 'image/png'
        except SheetScanError:
            raise
        except Exception as exc:
            raise SheetScanError(f'PDF 1페이지 이미지 변환에 실패했습니다: {exc}', status_code=500) from exc

    # 이미지 악보인 경우 PyMuPDF로 PNG 바이트 표준화 (실패 시 원본 바이트 사용)
    try:
        with fitz.open(file_path) as doc:
            page = doc.load_page(0)
            pix = page.get_pixmap(alpha=False)
            return pix.tobytes('png'), 'image/png'
    except Exception:
        ext = sheet.extension
        mime_type = _EXT_TO_MIME.get(ext, 'image/png')
        with open(file_path, 'rb') as fp:
            return fp.read(), mime_type


def _parse_scan_json(raw_text):
    text = (raw_text or '').strip()
    if text.startswith('```'):
        text = re.sub(r'^```(?:json)?\s*', '', text, flags=re.IGNORECASE)
        text = re.sub(r'\s*```$', '', text)
    text = text.strip()

    try:
        data = json.loads(text)
    except (TypeError, ValueError):
        match = re.search(r'\{[\s\S]*\}', text)
        if not match:
            raise SheetScanError('AI 응답에서 JSON 결과를 해석하지 못했습니다.')
        try:
            data = json.loads(match.group(0))
        except (TypeError, ValueError) as exc:
            raise SheetScanError('AI 응답 JSON 형식이 올바르지 않습니다.') from exc

    if not isinstance(data, dict):
        raise SheetScanError('AI 응답 형식이 예상과 다릅니다.')

    raw_bpm = data.get('bpm')
    bpm = None
    if raw_bpm is not None and str(raw_bpm).strip() != '':
        try:
            bpm_num = int(round(float(str(raw_bpm).strip())))
            if 20 <= bpm_num <= 320:
                bpm = bpm_num
        except (TypeError, ValueError):
            bpm = None

    raw_key = data.get('key')
    song_key = None
    if raw_key is not None:
        cleaned_key = str(raw_key).strip()
        if cleaned_key and cleaned_key.lower() not in ('null', 'none', 'unknown', 'n/a'):
            song_key = cleaned_key[:50]

    return {'bpm': bpm, 'key': song_key}


def scan_sheet_image_with_gemini(image_bytes, mime_type='image/png', api_key=None, model=None):
    """Gemini 비전 모델을 호출해 악보 1페이지 이미지에서 BPM과 Key를 추출합니다."""
    resolved_key = api_key or get_gemini_api_key()
    resolved_model = model or get_gemini_model()

    try:
        from google import genai
        from google.genai import types
    except ImportError as exc:
        raise SheetScanConfigError(
            'google-genai 패키지가 설치되지 않았습니다. `pip install google-genai`를 실행해 주세요.'
        ) from exc

    try:
        client = genai.Client(api_key=resolved_key)
        response = client.models.generate_content(
            model=resolved_model,
            contents=[
                types.Part.from_bytes(data=image_bytes, mime_type=mime_type),
                _SCAN_PROMPT,
            ],
            config=types.GenerateContentConfig(
                response_mime_type='application/json',
                temperature=0.1,
                thinking_config=types.ThinkingConfig(thinking_level='low'),
            ),
        )
        return _parse_scan_json(getattr(response, 'text', ''))
    except SheetScanError:
        raise
    except Exception as exc:
        raise SheetScanError(f'Gemini API 호출 중 오류가 발생했습니다: {exc}', status_code=502) from exc


def scan_song_sheet(song):
    """곡의 대표 악보 1페이지를 이미지로 변환하고 Gemini로 BPM · Key를 추출합니다."""
    api_key = get_gemini_api_key()
    model = get_gemini_model()
    image_bytes, mime_type = render_first_sheet_to_png_bytes(song)
    return scan_sheet_image_with_gemini(
        image_bytes,
        mime_type=mime_type,
        api_key=api_key,
        model=model,
    )
