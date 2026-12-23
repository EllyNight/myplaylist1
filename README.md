# Piano/Band Playlist

**Piano/Band Playlist**는 연주곡 아카이브(초기 151곡)와 악보(PDF/이미지)를 한곳에서 관리하고, 태블릿·모니터에서 바로 보며 연주할 수 있도록 만든 **Django 5.2 기반 풀스택 웹 애플리케이션**입니다.

- **공개 열람(Read-Only):** 누구나 플레이리스트 검색·필터·정렬, 악보 인라인 뷰어, 확대 라이트박스, 연주 모드를 사용할 수 있습니다.
- **관리자 전용 편집:** 회원가입 없이 슈퍼유저(관리자) 로그인 후에만 곡 CRUD, 다중 선택 일괄 편집/전체 선택, 악보 다중 업로드/라벨·순서 수정/일괄 삭제, 셋리스트 즐겨찾기 토글이 활성화됩니다.
- **배포 호환:** PythonAnywhere 무료 호스팅(`EllyNight.pythonanywhere.com`) 배포 설정이 완료되어 있습니다 ([DEPLOY_PYTHONANYWHERE.md](DEPLOY_PYTHONANYWHERE.md) 참고).

---

## 1. 기술 스택

| 영역 | 기술 |
| --- | --- |
| Backend | Python 3.11, Django 5.2.20, `python-dotenv`, `google-genai`, `pypdf` |
| Database | SQLite3 (`db.sqlite3`) |
| Frontend | Django Template Engine, 순수 CSS (다크 스튜디오 글래스모피즘), Vanilla JS (빌드 도구 없음) |
| Media | Pillow (`>=10.4.0`), Django `FileField` (`PDF`, `PNG`, `JPG`, `JPEG`, `WEBP`) |
| Hosting | PythonAnywhere (WSGI + `/static/`, `/media/` 정적 매핑) |

---

## 2. 전체 시스템 아키텍처

```mermaid
flowchart TD
    Visitor["방문자 브라우저 (비로그인)"] --> Router["django_project/urls.py"]
    Admin["관리자 브라우저 (로그인)"] --> Router

    Router -->|"/"| PlaylistUrls["playlist/urls.py"]
    Router -->|"/blog/"| BlogUrls["blog/urls.py (기존 앱 유지)"]
    Router -->|"/{DJANGO_ADMIN_URL}"| DjangoAdmin["Django Admin (Song + SheetMusicInline, 기본 /admin/ 비활성화)"]
    Router -->|"/media/ (DEBUG=True)"| MediaFiles["media/sheets/YYYY/MM/"]

    PlaylistUrls --> PublicViews["공개 뷰: song_list, song_detail"]
    PlaylistUrls --> AuthViews["인증 뷰: LoginView(/login/), LogoutView(/logout/ POST)"]
    PlaylistUrls --> Guard["권한 계층: @login_required / @ajax_or_login_required / @api_login_required"]

    Guard --> AdminViews["편집·일괄·악보 뷰 (playlist/views.py)"]
    PublicViews --> ORM["Django ORM (Song, SheetMusic)"]
    AdminViews --> ORM
    ORM --> DB[("SQLite (db.sqlite3)")]
    AdminViews --> MediaFiles

    PublicViews --> Templates["Templates (base, song_list, song_detail, ...)"]
    AdminViews --> Templates
    Templates --> Assets["Static Assets (style.css, app.js)"]
```

- **클라이언트 ↔ 서버 하이브리드 구조:**
  - 최초 페이지 렌더링은 Django 템플릿이 담당하며, 실시간 검색·필터·정렬·라이트박스·연주 모드·드래그 앤 드롭 스테이징은 Vanilla JS([app.js](playlist/static/playlist/js/app.js))가 처리합니다.
  - 셋리스트 토글, 빠른 상태 변경, 곡 일괄 변경, 악보 라벨/순서 수정 및 개별·일괄 삭제는 `Fetch API + CSRF 토큰`으로 비동기 통신합니다.

---

## 3. 디렉터리 구조

```text
work5/
├── manage.py                         # Django CLI 엔트리포인트
├── requirements.txt                  # 핵심 패키지 (Django, Pillow, python-dotenv, google-genai, pypdf)
├── .env                              # 로컬 비밀 환경 변수 (gemini-api-key 등, Git 제외)
├── .env.example                      # 운영 환경 변수 템플릿 (SECRET_KEY, DEBUG, ALLOWED_HOSTS, ADMIN_URL, gemini-api-key)
├── .gitignore                        # db.sqlite3, /staticfiles/, /media/, .env 등 제외 (!.env.example 추적)
├── DEPLOY_PYTHONANYWHERE.md          # PythonAnywhere 단계별 배포·보안 설정 매뉴얼
├── README.md                         # 프로젝트 작동 구조 문서 (현재 파일)
├── db.sqlite3                        # 로컬 SQLite 데이터베이스 (Git 제외)
├── staticfiles/                      # collectstatic 수집 결과 (Git 제외)
├── media/                            # 업로드된 악보 PDF/이미지 저장소 (Git 제외)
├── django_project/
│   ├── settings.py                   # 앱 등록, ko-kr/Asia/Seoul, DEBUG/SECRET_KEY 환경변수, STATIC/MEDIA, LOGIN 리다이렉트
│   ├── urls.py                       # 루트(/ → playlist), /blog/, /{DJANGO_ADMIN_URL}, 개발 환경 /media/ 서빙
│   ├── wsgi.py                       # WSGI 배포 진입점
│   └── asgi.py                       # ASGI 진입점
├── playlist/
│   ├── apps.py                       # PlaylistConfig ('Piano/Band Playlist')
│   ├── models.py                     # Song, SheetMusic 모델, validate_sheet_file(확장자+15MB), is_pdf()/is_image()
│   ├── forms.py                      # SongForm, SheetMusicUpdateForm, validate_uploaded_sheet 헬퍼
│   ├── admin.py                      # SongAdmin(SheetMusicInline 포함), SheetMusicAdmin
│   ├── urls.py                       # 인증, 공개, CRUD, 일괄 변경, 악보 관리 라우팅
│   ├── views.py                      # 권한 데코레이터, CRUD, AJAX, 일괄 처리 뷰 로직
│   ├── utils.py                      # can_view_sheets(user) 악보 열람 권한 통합 헬퍼
│   ├── context_processors.py         # 전 템플릿 can_view_sheets 컨텍스트 프로세서
│   ├── tests.py                      # 시드/권한/CRUD/악보/일괄/보안/카테고리/메모·PDF/AI스캔/장르/승인·방송API 테스트 (19개)
│   ├── services/
│   │   ├── __init__.py
│   │   └── sheet_scanner.py          # pypdf 1페이지 PDF 추출 + Gemini Helium BPM·Key 추출 서비스
│   ├── templatetags/
│   │   ├── __init__.py
│   │   └── playlist_extras.py        # linkify_memo XSS 안전 URL 자동 하이퍼링크 필터
│   ├── migrations/
│   │   ├── 0001_initial.py           # Song, SheetMusic 초기 마이그레이션
│   │   ├── 0002_alter_sheetmusic_file.py # validate_sheet_file 커스텀 검증기 적용
│   │   ├── 0003_alter_song_category.py   # Piano/Band/Vocal 중복 카테고리 조합 확장
│   │   ├── 0004_song_is_ai_scanned.py    # 곡당 1회 AI 스캔 제한 플래그 추가
│   │   ├── 0005_song_genre.py            # 곡 장르(KPOP/JPOP/POP/OTHER) 필드 추가
│   │   └── 0006_songrequest_userprofile.py # UserProfile(악보 승인) 및 SongRequest(신청곡) 추가
│   ├── management/commands/
│   │   └── seed_songs.py             # 초기 151곡 멱등 적재 커맨드 (get_or_create)
│   ├── templates/playlist/
│   │   ├── base.html                 # 공통 다크 스튜디오 헤더/네비게이션/토스트
│   │   ├── login.html                # 관리자 로그인 페이지 (글래스모피즘 카드)
│   │   ├── song_list.html            # 메인 플레이리스트 (통계 바, 필터, 리스트/카드, 일괄 편집 바)
│   │   ├── song_detail.html          # 곡 상세, 메모 자동 링크, PDF.js 뷰어, 라이트박스, 연주 모드, 악보 관리
│   │   ├── song_form.html            # 곡 등록/수정 폼 + 드래그 앤 드롭 업로드 + 등록 악보 일괄 관리
│   │   └── song_confirm_delete.html  # 곡 삭제 확인 페이지
│   └── static/playlist/
│       ├── css/style.css             # 다크 모드 테마, 글래스모피즘, 반응형 레이아웃
│       └── js/app.js                 # 실시간 필터, 일괄 선택/Shift+클릭, PDF.js 뷰어, 라이트박스/연주 모드, AJAX
└── blog/                             # 기존 Django 블로그 앱 (/blog/ 경로로 충돌 없이 유지)
```

---

## 4. 데이터베이스 모델 구조

하나의 곡(`Song`)에 여러 개의 악보(`SheetMusic`)를 연결하는 **1 : N 관계**(`on_delete=models.CASCADE`, `related_name='sheets'`)입니다.

```mermaid
erDiagram
    Song ||--o{ SheetMusic : "sheets (1:N)"
    Song {
        BigAutoField id PK
        PositiveIntegerField number "곡 번호 (nullable)"
        CharField title "노래 제목"
        CharField artist "아티스트"
        CharField category "PIANO | BAND | BOTH | VOCAL | PIANO_VOCAL | BAND_VOCAL | ALL"
        CharField status "READY | PRACTICING | PLANNED"
        CharField genre "KPOP | JPOP | POP | OTHER | '' (미분류)"
        CharField song_key "연주 키 (예: 원키, +2키, Cm)"
        PositiveIntegerField bpm "템포 BPM (nullable)"
        URLField reference_url "참고 영상 링크"
        TextField memo "연주 메모 / 합주 주의사항"
        BooleanField is_setlist "셋리스트 즐겨찾기"
        BooleanField is_ai_scanned "AI 스캔 완료 여부 (곡당 1회 제한)"
        DateTimeField created_at "등록일"
        DateTimeField updated_at "수정일"
    }
    SheetMusic {
        BigAutoField id PK
        ForeignKey song FK "Song.id (CASCADE)"
        CharField label "악보 라벨 (기본: 기본 악보)"
        FileField file "sheets/YYYY/MM/ (pdf/png/jpg/jpeg/webp)"
        PositiveIntegerField order "표시 순서"
        DateTimeField uploaded_at "업로드일"
    }
```

- **`SheetMusic` 파일 판별 메서드 (`playlist/models.py`):**
  - `extension` / `filename` 프로퍼티로 파일 확장자·이름을 추출합니다.
  - `is_pdf()`: `.pdf` 여부 반환 → 템플릿에서 PDF.js 커스텀 뷰어(가로 1쪽/2쪽 펼침/세로 스크롤, 실패 시 동일 출처 `<iframe>` 폴백) 렌더링.
  - `is_image()`: `.png`, `.jpg`, `.jpeg`, `.webp` 여부 반환 → 템플릿에서 고해상도 미리보기 및 라이트박스 렌더링.
  - 업로드 시 커스텀 Validator `validate_sheet_file`(`playlist/models.py`)과 `validate_uploaded_sheet()` 헬퍼(`playlist/forms.py`)로 **확장자(대소문자 무관 `pdf`, `png`, `jpg`, `jpeg`, `webp`)** 및 **최대 파일 용량(`15MB` 이하)**을 백엔드에서 강제 검증하며, 위반 시 한국어 에러 메시지를 반환합니다.
- **Admin 연동 (`playlist/admin.py`):** `SongAdmin`에 `SheetMusicInline(TabularInline)`이 포함되어 있어 관리자 페이지에서도 곡과 악보를 한 화면에서 관리할 수 있습니다.

---

## 5. URL 라우팅 및 API 작동 흐름

| 경로 | HTTP | 뷰 / 이름 | 권한 | 역할 |
| --- | --- | --- | --- | --- |
| `/login/` | GET/POST | `LoginView` (`playlist:login`) | 공개 | 관리자 전용 로그인 (이미 로그인 시 `/` 이동, 회원가입 없음) |
| `/logout/` | POST | `LogoutView` (`playlist:logout`) | 공개 | Django 5.x 호환 POST 로그아웃 (`/` 이동) |
| `/` | GET | `song_list` (`playlist:song_list`) | 공개 | 전체 곡 목록, 통계 요약 바, 필터/정렬, (관리자) 일괄 편집 UI |
| `/song/<pk>/` | GET | `song_detail` (`playlist:song_detail`) | 공개 | 곡 메타데이터, 인라인 악보 뷰어, 라이트박스, 연주 모드 |
| `/song/new/` | GET/POST | `song_create` (`playlist:song_create`) | 로그인 | 새 곡 등록 + 초기 악보 다중 업로드 |
| `/song/<pk>/edit/` | GET/POST | `song_edit` (`playlist:song_edit`) | 로그인 | 곡 정보 수정 + 추가 업로드 + 등록 악보 인라인/일괄 관리 |
| `/song/<pk>/delete/` | GET/POST | `song_delete` (`playlist:song_delete`) | 로그인 | 곡 및 연결된 모든 악보 파일/레코드 영구 삭제 |
| `/sheets/<sheet_id>/file/` | GET | `sheet_file` (`playlist:sheet_file`) | 승인/스태프 (`404` 은닉) | 보호된 악보 파일 스트리밍 (`FileResponse`, `?download=1` 첨부 다운로드, 미승인 시 `Http404`) |
| `/api/songs/search/` | GET | `api_songs_search` (`playlist:api_songs_search`) | 공개 | 방송용 곡 검색 (상위 10곡, 악보 정보 미포함 JSON) |
| `/api/requests/queue/` | GET | `api_requests_queue` (`playlist:api_requests_queue`) | 공개 | 현재 `PLAYING`/`WAITING` 신청곡 큐 JSON |
| `/api/requests/add/` | POST | `api_requests_add` (`playlist:api_requests_add`) | `X-API-Key` / 관리자 | 방송 신청곡 등록 (`@csrf_exempt`, 플레이리스트 자동 매칭) |
| `/api/requests/<req_id>/status/` | POST | `api_request_status` (`playlist:api_request_status`) | `X-API-Key` / 관리자 | 신청곡 상태 변경 (`PLAYING`/`DONE`/`SKIPPED`/`WAITING`) |
| `/requests/manage/` | GET | `request_manage` (`playlist:request_manage`) | 관리자 | 방송용 신청곡 큐 관리 대시보드 |
| `/overlay/requests/` | GET | `request_overlay` (`playlist:request_overlay`) | 공개 | OBS 브라우저 소스용 투명 오버레이 (5초 자동 갱신) |
| `/songs/bulk-update/` | POST | `bulk_update_songs` (`playlist:bulk_update_songs`) | 관리자(AJAX 403) | 선택 곡의 `status`/`category`/`genre`/`is_setlist`를 ORM `.update()`로 일괄 갱신 + 최신 `stats` JSON 반환 |
| `/song/<pk>/toggle-setlist/` | POST | `toggle_setlist` (`playlist:toggle_setlist`) | 로그인(항상 403) | 셋리스트 별표 토글 후 `is_setlist`, `setlist_count` JSON 반환 |
| `/song/<pk>/quick-status/` | POST | `quick_status` (`playlist:quick_status`) | 로그인(항상 403) | 곡 상세에서 연습 상태 즉시 변경 JSON 반환 |
| `/song/<pk>/scan-sheet/` | POST | `scan_song_sheet_view` (`playlist:scan_song_sheet`) | 로그인(항상 403) | 대표 악보 1페이지 Gemini AI 스캔(BPM·키 추출, 곡당 1회 제한) |
| `/songs/bulk-scan/` | POST | `bulk_scan_songs` (`playlist:bulk_scan_songs`) | 로그인(항상 403) | 선택 곡 중 미스캔 악보 일괄 AI 스캔 (비어 있는 BPM·키만 채움) |
| `/song/<pk>/sheets/upload/` | POST | `sheet_upload` (`playlist:sheet_upload`) | 로그인(AJAX 403) | 다중 악보 파일 업로드 (`_save_uploaded_sheets` 헬퍼 사용) |
| `/song/<pk>/sheets/bulk-delete/` | POST | `sheet_bulk_delete` (`playlist:sheet_bulk_delete`) | 로그인(AJAX 403) | 선택한 여러 악보의 실제 파일과 DB 레코드 일괄 삭제 |
| `/sheet/<sheet_id>/update/` | POST | `sheet_update` (`playlist:sheet_update`) | 로그인(AJAX 403) | 개별 악보 라벨·표시 순서 수정 |
| `/sheet/<sheet_id>/delete/` | POST | `sheet_delete` (`playlist:sheet_delete`) | 로그인(AJAX 403) | 개별 악보 파일 및 DB 레코드 삭제 |
| `/blog/` | GET | `blog.urls` | 공개 | 기존 블로그 앱 유지 |
| `/{ADMIN_URL}` | GET/POST | `admin.site.urls` | 관리자 | 숨겨진 Django 관리자 페이지 (기본 `'studio-manage-admin/'`, 기존 `/admin/`은 `404` 차단) |

> 악보 업로드·수정·삭제나 곡 일괄 변경이 발생하면 `Song.updated_at`을 갱신하여 메인 페이지의 **최근 수정순** 정렬에 즉시 반영됩니다.

---

## 6. 권한 제어(Authorization) 작동 원리

### 백엔드 3단계 보호 데코레이터 (`playlist/views.py`)

1. **`@login_required`** (`song_create`, `song_edit`, `song_delete`)
   - 비로그인 상태에서 직접 접속하면 `LOGIN_URL = '/login/'` 설정에 따라 `/login/?next=<요청경로>`로 리다이렉트합니다.
2. **`@ajax_or_login_required`** (`bulk_update_songs`, `sheet_upload`, `sheet_update`, `sheet_delete`, `sheet_bulk_delete`)
   - `X-Requested-With: XMLHttpRequest` 또는 `Accept: application/json` 헤더가 있는 AJAX 요청이 비로그인 상태이면 HTML 리다이렉트 대신 **`403 JsonResponse({'ok': False, 'error': '로그인이 필요합니다.'})`**를 반환합니다.
   - 일반 브라우저 POST 요청은 `/login/`으로 리다이렉트합니다.
3. **`@api_login_required`** (`toggle_setlist`, `quick_status`)
   - 순수 Fetch/AJAX 전용 엔드포인트로, 헤더 유무와 관계없이 비로그인 요청에 항상 **`403 JSON`**을 반환합니다.

### 템플릿 조건부 UI (`{% if user.is_authenticated %}`)

- **비로그인 상태:** 상단 네비게이션에는 `관리자 로그인` 버튼만 노출됩니다. 수정·삭제·악보 업로드/편집·드래그 앤 드롭 영역·일괄 선택 바가 완전히 숨겨지며, 셋리스트 별표는 선정된 곡의 읽기 전용 배지/아이콘만 표시됩니다.
- **로그인 상태:** `새 곡 추가`, `로그아웃`(`POST` 폼 + CSRF), 셋리스트 토글 버튼, 곡/악보 편집·업로드·삭제 및 전체 선택/일괄 편집 UI가 모두 활성화됩니다.

---

## 7. 프론트엔드 작동 구조 (`app.js` & `style.css`)

### 7-1. 메인 플레이리스트 (`/`)
- 서버가 `Song.objects.annotate(sheet_count=Count('sheets'))`로 곡 목록과 4종 요약 통계(`total`, `with_sheets`, `ready`, `setlist`)를 한 번에 내려줍니다.
- 각 곡 항목(`<article class="song-item">`)에 `data-song-id`, `data-number`, `data-title`, `data-artist`, `data-category`, `data-status`, `data-sheets`, `data-setlist`, `data-updated` 속성을 부여합니다.
- [app.js](playlist/static/playlist/js/app.js)가 이 속성을 읽어 **서버 재요청 없이 즉시** 다음 기능을 수행합니다.
  - 곡 제목/아티스트 실시간 검색
  - 장르(`전체` / `K-POP` / `J-POP` / `POP` / `기타` / `미분류`, GET `?genre=...` 서버·클라이언트 조합 필터 지원)
  - 카테고리(`전체` / `Piano` / `Band` / `Vocal` — **중복 토글 지원**, 예: `Piano` + `Vocal` 동시 선택 시 둘 다 포함한 곡 필터링), 토글(`악보 있음` / `셋리스트만 보기`), 연습 상태별 필터 조합
  - 정렬(`번호순` / `제목순` / `아티스트순` / `최근 수정순`)
  - URL 쿼리 파라미터 동기화(`history.replaceState`) 및 통계 카드 클릭 숏컷
  - 리스트형 / 카드형 보기 전환 (`localStorage`의 `pb_playlist_view` 키에 저장)

### 7-2. 일괄 편집 & 전체 선택 (관리자 전용)
- **상단 선택 바 (`#bulk-select-bar`):** 현재 필터링되어 화면에 보이는 곡(`.song-item:not(.hidden-by-filter)`)만 대상으로 동작하는 전체 선택 체크박스, `전체 선택`/`전체 해제` 토글 버튼, `선택 반전`, `선택 해제` 버튼을 제공합니다.
- **`Shift + 클릭` 범위 선택:** 직전에 클릭한 곡과 현재 클릭한 곡 사이의 보이는 곡들을 한 번에 같은 체크 상태로 지정합니다.
- **하단 플로팅 작업 바 (`#bulk-action-bar`):** 1곡 이상 선택 시 부드럽게 나타나며, 선택 수 표시·연습 상태/카테고리/셋리스트 드롭다운·`적용`·`전체 선택`/`전체 해제`·`선택 해제` 버튼을 제공합니다. 적용 완료 시 서버 응답의 `stats`와 `applied` 값으로 DOM 배지·별표·상단 통계 바를 즉시 갱신하고 토스트 알림을 띄웁니다.

### 7-3. 인라인 악보 뷰어, 연주 모드 및 악보 관리 (`/song/<pk>/`, `/song/<pk>/edit/`)
- 서버가 악보 목록 JSON을 `{{ sheets_json_data|json_script:"song-sheets-data" }}`로 XSS 안전하게 템플릿에 주입합니다.
- **연주 메모 자동 하이퍼링크:** `playlist/templatetags/playlist_extras.py`의 `linkify_memo` 필터가 `http://`, `https://`, `www.` URL을 자동 감지해 `target="_blank" rel="noopener noreferrer"` 링크(`.memo-link`, `#38BDF8`, `word-break: break-all`)로 변환하며, 끝 문장부호 분리·HTML 이스케이프·`<br>` 줄바꿈을 유지해 XSS를 방지합니다.
- **이미지 악보:** 고해상도 미리보기 + 클릭 시 전체화면 라이트박스(확대/축소 `40%–260%`, 이전/다음 이동, 키보드 단축키 `Esc`, `←/→`, `+/-`, `0`).
- **PDF 악보:** PDF.js CDN(`pdfjs-dist@3.11.174`) 기반 `createPdfViewer()` 커스텀 뷰어로 **가로 1쪽(기본)**, **가로 2쪽(펼침)**, **세로 스크롤** 3가지 보기 모드를 지원합니다(`localStorage` `pb_pdf_view_mode` 기억). 이전/다음 이동, 현재 페이지 표시, 확대/축소(`50%–240%`), 키보드(`←`/`→`), 터치 스와이프, 스테이지 좌/우 클릭 넘김과 CDN 로딩 실패 시 `<iframe>` 폴백, 새 탭 전체화면/다운로드 버튼을 제공합니다.
- **연주 모드 (Performance Mode):** Fullscreen API로 모든 악보(이미지+PDF)를 한 번에 넘기며 볼 수 있으며, PDF 악보에서도 가로 1쪽/2쪽/세로 모드 전환·페이지 넘김·확대/축소가 그대로 연동됩니다. 상단바 숨기기/보이기 토글을 지원해 태블릿 연주 환경에 최적화되어 있습니다.
- **다중 드래그 앤 드롭 업로드:** `DataTransfer` 객체로 여러 파일을 스테이징하며 파일별 악보 라벨을 업로드 전에 편집하거나 개별 제외할 수 있습니다. 클라이언트에서도 비허용 확장자 및 `15MB` 초과 파일을 즉시 차단·안내하며, 백엔드 `validate_sheet_file`로 이중 검증합니다.
- **등록 악보 일괄 관리 (`[data-sheet-manager]`):** 곡 상세와 수정 페이지 모두에서 `악보 전체 선택` 체크박스, 선택 개수 표시, `선택 삭제` 버튼으로 여러 악보를 한 번에 삭제할 수 있습니다.

---

## 8. 주요 설정 및 배포 보안 (`django_project/settings.py`)

환경 변수 템플릿은 루트의 [.env.example](.env.example)에 정리되어 있으며, 실제 비밀 값이 담긴 `.env` 파일은 `.gitignore`로 제외됩니다(`!.env.example`로 템플릿만 추적).

| 설정 | 값 / 동작 |
| --- | --- |
| `LANGUAGE_CODE` / `TIME_ZONE` | `'ko-kr'` / `'Asia/Seoul'` |
| `DEBUG` | `os.environ.get('DJANGO_DEBUG', 'True').lower() == 'true'` (로컬 기본 `True`, 배포 시 `False`) |
| `SECRET_KEY` | 환경 변수 `DJANGO_SECRET_KEY` 우선 사용 (로컬 기본값 폴백) |
| `ALLOWED_HOSTS` | 환경 변수 `DJANGO_ALLOWED_HOSTS`(쉼표 구분) 지원, 미설정 시 `['127.0.0.1', 'localhost', '.pythonanywhere.com']` |
| `ADMIN_URL` | 환경 변수 `DJANGO_ADMIN_URL` 지원 (기본 `'studio-manage-admin/'`, 선행 `/` 제거·후행 `/` 자동 보장, 기존 `/admin/` 차단) |
| `CSRF_TRUSTED_ORIGINS` | `['https://*.pythonanywhere.com']` |
| `STATIC_URL` / `STATIC_ROOT` | `'/static/'` / `BASE_DIR / 'staticfiles'` |
| `MEDIA_URL` / `MEDIA_ROOT` | `'/media/'` / `BASE_DIR / 'media'` |
| `X_FRAME_OPTIONS` | `'SAMEORIGIN'` (PDF 동일 출처 `<iframe>` 임베드 허용) |
| `LOGIN_URL` / `LOGIN_REDIRECT_URL` / `LOGOUT_REDIRECT_URL` | `'/login/'` / `'/'` / `'/'` |
| `GEMINI_API_KEY` / `GEMINI_MODEL` | `load_dotenv(BASE_DIR / '.env')` 후 `gemini-api-key`(우선) 또는 `GEMINI_API_KEY` 로드, 모델 기본값 `'gemini-helium'` (`thinking_level=low`, `GEMINI_MODEL` 오버라이드 지원) |

### 운영 전용 보안 옵션 (`if not DEBUG:`)

`DJANGO_DEBUG=False`로 실행되면 아래 HTTPS·쿠키·헤더 보안 설정이 자동 활성화됩니다.

- `SESSION_COOKIE_SECURE = True`, `CSRF_COOKIE_SECURE = True`, `SESSION_COOKIE_HTTPONLY = True`
- `SECURE_CONTENT_TYPE_NOSNIFF = True`, `SECURE_BROWSER_XSS_FILTER = True`
- `X_FRAME_OPTIONS = 'SAMEORIGIN'` (인라인 PDF 악보 뷰어 유지를 위해 유지; `check --deploy`의 `security.W019`는 의도된 경고)
- `SECURE_SSL_REDIRECT = True`, `SECURE_PROXY_SSL_HEADER = ('HTTP_X_FORWARDED_PROTO', 'https')`
- `SECURE_HSTS_SECONDS = 31536000`, `SECURE_HSTS_INCLUDE_SUBDOMAINS = True`, `SECURE_HSTS_PRELOAD = True`

---

## 9. 로컬 실행, 테스트 및 배포

### 로컬 실행 (`django_test` 가상환경 기준)

```powershell
# 1. 마이그레이션 적용
python manage.py migrate

# 2. 초기 151곡 데이터 적재 (get_or_create 기반 중복 방지, 여러 번 실행해도 안전)
python manage.py seed_songs

# 3. 관리자 계정 생성
python manage.py createsuperuser

# 4. 정적 파일 수집 (CSS/JS/Admin → staticfiles/)
python manage.py collectstatic --noinput

# 5. 개발 서버 실행
python manage.py runserver 127.0.0.1:8000
```

### 점검 및 자동화 테스트

```powershell
python manage.py check
# 배포 보안 점검 (PowerShell에서 DJANGO_DEBUG=False 및 운영용 DJANGO_SECRET_KEY 설정 후 실행)
$env:DJANGO_DEBUG="False"; $env:DJANGO_SECRET_KEY=(python -c "from django.core.management.utils import get_random_secret_key; print(get_random_secret_key())"); python manage.py check --deploy
python manage.py test playlist -v 2
```

[tests.py](playlist/tests.py)는 다음 19개 항목을 검증합니다.
1. `seed_songs` 151곡 적재 및 중복 방지(멱등성)
2. 비로그인 읽기 전용 UI 노출 및 편집 URL 리다이렉트·AJAX `403 JSON` 차단
3. 관리자 로그인 / Django 5.x `POST` 로그아웃 / 곡 CRUD 전체 흐름
4. 악보(PDF/PNG) 다중 업로드, `is_pdf()`/`is_image()`, 라벨·순서 수정 및 삭제
5. 곡 다중 선택 일괄 변경(`bulk_update_songs`) DB·통계 반영
6. 전체 선택/반전 UI 노출 및 악보 일괄 삭제(`sheet_bulk_delete`) 검증
7. 기본 `/admin/` `404` 차단 및 숨긴 `settings.ADMIN_URL` 접근 확인
8. `validate_sheet_file` 대소문자 확장자·비허용 확장자·`15MB` 초과 파일 차단 및 업로드 뷰 한국어 에러 응답 검증
9. 다중 카테고리(`Piano`/`Band`/`Vocal`) 중복 선택, 배지 렌더링, 빈 선택 검증 및 일괄 변경 JSON 응답
10. `linkify_memo` 필터 URL 자동 하이퍼링크(`http://`, `https://`, `www.`, 끝 문장부호 분리, `<br>`) 및 XSS 이스케이프 검증
11. 곡 상세 페이지 메모 하이퍼링크, PDF.js CDN·보기 모드 토글(`single`/`spread`/`vertical`) 및 연주 모드 연동 마크업 검증
12. AI 악보 스캔 비로그인 `403 JSON` 차단 및 `pypdf` 1페이지 PDF 추출·이미지 MIME 반환 검증
13. 단건 AI 스캔 성공, 버튼 `disabled` / `✅ AI 스캔 완료` 전환, 재요청 `400` 차단 검증
14. AI 스캔 API 오류 시 `is_ai_scanned=False` 유지 검증
15. 일괄 AI 스캔 이미 스캔된 곡 건너뜀, 비어 있는 `bpm`/`song_key`만 채움 및 요약 메시지 검증
16. `gemini-helium` 기본 모델 및 `thinking_level=low` 설정 전달 검증
17. 곡 장르(`KPOP`/`JPOP`/`POP`/`OTHER`/`UNSET`) 폼·상세 표시, GET 조합 필터 및 일괄 장르 변경 검증
18. 악보 승인제(`UserProfile.is_sheet_approved`) 완전 은닉, `/sheets/<id>/file/` `404` 차단 및 보호 스트리밍 검증
19. 방송 신청곡 JSON API 4종(`X-API-Key` 인증, 악보 정보 미노출, 자동 매칭), 관리 대시보드 및 투명 OBS 오버레이 검증

### PythonAnywhere 배포
상세한 배포 및 재배포 절차는 [DEPLOY_PYTHONANYWHERE.md](DEPLOY_PYTHONANYWHERE.md)를 참고해 주세요.
