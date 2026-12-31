# My Playlist (Playlist Book + OBS Overlay)

**My Playlist**는 연주곡 아카이브와 악보(PDF/이미지)를 한곳에서 관리하고, 태블릿·모니터에서 바로 보며 연주할 수 있도록 만든 **오픈소스(Open Source) Django 5.2 기반 풀스택 웹 애플리케이션**입니다. (Git 저장소에는 개인 DB·악보 파일·개인 곡 목록이 포함되지 않으며, 클론 후 빈 플레이리스트로 시작하거나 `seed_songs`로 샘플 2곡을 적재할 수 있습니다.)

- **공개 열람(Read-Only):** 누구나 플레이리스트 검색·필터·정렬, 곡 메타데이터(키·BPM·장르·참고 링크) 및 연주 메모 열람, 방송용 신청곡 조회·OBS 오버레이, 다크/라이트 테마 전환을 사용할 수 있습니다.
- **4단계 권한 체계 & 승인제 악보 은닉(Stealth Protection):**
  - **최고 관리자(`is_superuser=True`):** 모든 기능 + 신청곡 관리(`/requests/manage/`), 치지직 방송 감지/수동 ON·OFF, OBS 오버레이 설정, 사이트 이름 변경(`POST /api/site-settings/`), Django Admin 사용자/설정 관리
  - **하위 관리자(`is_staff=True`, `is_superuser=False`):** 곡 추가/수정/삭제, 일괄 편집, 악보 업로드/수정/삭제, AI 악보 스캔, 악보 열람 (신청곡 관리 및 사이트/오버레이 설정 불가)
  - **악보 열람 일반 사용자(`UserProfile.is_sheet_approved=True`):** 인라인 PDF.js·이미지 악보 뷰어, 확대 라이트박스, 연주 모드 및 보호 파일 스트리밍(`/sheets/<id>/file/`) 열람만 가능 (곡/악보 편집 불가)
  - **미승인 사용자 / 비로그인 방문자:** UI·HTML 소스에서 악보 흔적을 완전히 제거하고, 파일 URL 직접 접근 시 `404`로 은닉합니다. (공개 열람·검색·필터·방송 중 신청·OBS 오버레이·테마 전환은 모두 가능)
- **배포 구성:** 1인 상시 운영에 적합한 **PythonAnywhere 무료 호스팅 (WSGI + SQLite)**을 기본으로 지원하며, **Docker Compose + PostgreSQL 16 + Caddy 자동 HTTPS (AWS EC2 호환)** 컨테이너 배포 아키텍처를 함께 제공합니다 ([DEPLOY_PYTHONANYWHERE.md](DEPLOY_PYTHONANYWHERE.md) 참고).
- **오픈소스 프로젝트:** 누구나 자유롭게 포크(Fork)·클론·커스터마이징·자체 호스팅 및 기여(Issue/PR)할 수 있는 오픈소스 소프트웨어입니다 ([11. 오픈소스 및 라이선스](#11-오픈소스-및-라이선스-open-source) 참고).

> [!WARNING]
> **저작권 및 미승인 영리 이용 금지 고지:** 본 저장소에는 어떠한 악보 파일(`media/`)도 포함되어 있지 않습니다. 또한 **악보바다(Akbobada) 등 저작권·무단 복제 및 재배포 금지가 명시된 상업용/유료 악보는 일절 사용하지 않으며, 권리자의 사전 허락 없이 악보 열람 기능을 영리 활동(유료 멤버십·후원 연동·유료 강의/레슨 교재 배포·유료 판매 등)에 이용하는 행위를 엄격히 금지합니다.** 적발 시 민·형사상 법적 리스크 및 관련 조항(비친고죄·법정손해배상 등)은 문서 하단 [10. 저작권 및 법적 고지](#10-저작권-및-법적-고지-악보-사용-권한-안내)를 반드시 확인해 주세요.

---

## 1. 기술 스택

| 영역 | 기술 |
| --- | --- |
| Backend | Python 3.11, Django 5.2.20, `python-dotenv`, `google-genai`, `pypdf` |
| Database | SQLite3 (기본 / PythonAnywhere) · PostgreSQL 16 (`DATABASE_URL` 설정 시 `psycopg[binary]` + `dj-database-url` 자동 분기, Docker / CI / 클라우드 배포) |
| Frontend | Django Template Engine, 순수 CSS (스위스 에디토리얼 4색 시스템, 좌측 고정 사이드바 + 고밀도 데이터 테이블, 다크/라이트 토글), Vanilla JS (빌드 도구 없음) |
| Media | Pillow (`>=10.4.0`), Django `FileField` (`PDF`, `PNG`, `JPG`, `JPEG`, `WEBP`) |
| Infra & CI | PythonAnywhere (WSGI + SQLite, 1인 상시 운영) · Docker Compose (`gunicorn`, `whitenoise`, PostgreSQL 16, HTTPS 리버스 프록시 `Caddy`) · GitHub Actions 이중 DB CI (SQLite + PostgreSQL 16) |

---

## 2. 전체 시스템 아키텍처

```mermaid
flowchart TD
    Visitor["방문자 (비로그인·미승인)"] --> Router["django_project/urls.py"]
    Approved["승인 사용자 (is_sheet_approved)"] --> Router
    Staff["하위 관리자 (is_staff)"] --> Router
    Superuser["최고 관리자 (is_superuser)"] --> Router

    Router -->|"/"| PlaylistUrls["playlist/urls.py"]
    Router -->|"/{DJANGO_ADMIN_URL}"| DjangoAdmin["Django Admin (Song, SheetMusicInline, UserProfileInline, SongRequest / 기본 /admin/ 비활성화)"]

    PlaylistUrls --> PublicViews["공개 뷰: song_list, song_detail, request_overlay, API 조회"]
    PlaylistUrls --> AuthViews["인증 뷰: LoginView(/login/), LogoutView(/logout/ POST)"]
    PlaylistUrls -->|"/sheets/<id>/file/ (can_view_sheets / 404)"| SheetStream["sheet_file FileResponse"]
    SheetStream --> MediaFiles["media/sheets/YYYY/MM/ (직접 /media/ 노출 차단)"]
    PlaylistUrls --> EditGuard["편집 권한: @admin_login_required / @ajax_or_login_required / @api_login_required (can_edit_playlist)"]
    PlaylistUrls --> StreamGuard["최고 관리자 권한: @stream_manager_required / @stream_api_login_required / X-API-Key (can_manage_stream)"]

    EditGuard --> EditViews["곡·악보 CRUD·일괄·AI 스캔 뷰 (playlist/views.py)"]
    StreamGuard --> StreamViews["신청곡 관리·방송 감지·오버레이·사이트 설정 뷰 (playlist/views.py)"]
    PublicViews --> ORM["Django ORM (Song, SheetMusic, UserProfile, SongRequest, OverlaySetting, SiteSetting)"]
    EditViews --> ORM
    StreamViews --> ORM
    SheetStream --> ORM
    ORM --> DB[("SQLite3 / PostgreSQL 16 (DATABASE_URL 분기)")]
    EditViews --> MediaFiles

    PublicViews --> Templates["Templates (base, song_list, song_detail, request_overlay, ...)"]
    AdminViews --> Templates
    Templates --> Assets["Static Assets (style.css, app.js)"]
```

- **클라이언트 ↔ 서버 하이브리드 구조:**
  - 최초 페이지 렌더링은 Django 템플릿이 담당하며, 실시간 검색·필터·정렬·드래그 앤 드롭 스테이징(및 악보 열람 승인 사용자/관리자 한정 라이트박스·연주 모드)은 Vanilla JS([app.js](playlist/static/playlist/js/app.js))가 처리합니다.
  - 셋리스트 토글, 빠른 상태 변경, 곡 일괄 변경, 악보 라벨/순서 수정 및 개별·일괄 삭제는 `Fetch API + CSRF 토큰`으로 비동기 통신합니다.

---

## 3. 디렉터리 구조

```text
<project-root>/
├── manage.py                         # Django CLI 엔트리포인트
├── requirements.txt                  # 핵심 패키지 (Django, Pillow, python-dotenv, google-genai, pypdf — PythonAnywhere 호환)
├── requirements-docker.txt           # Docker/CI/PostgreSQL 추가 패키지 (-r requirements.txt + psycopg[binary], dj-database-url, gunicorn, whitenoise)
├── .dockerignore                     # Docker 이미지 빌드 제외 목록 (.env*, .git, db.sqlite3, media/, staticfiles/ 등)
├── Dockerfile                        # python:3.11-slim + 비루트(appuser) + gunicorn 이미지
├── docker-compose.yml                # 로컬 HTTP 검증용 (postgres:16-alpine + web + /healthz/ healthcheck)
├── docker-compose.prod.yml           # AWS EC2 HTTPS 운영용 (db + web + caddy)
├── Caddyfile                         # DOMAIN 기반 자동 HTTPS 리버스 프록시 설정
├── .github/workflows/ci.yml          # GitHub Actions 이중 DB CI (SQLite + PostgreSQL 16, Node.js 20, skipped=0)
├── .env                              # 로컬 비밀 환경 변수 (gemini-api-key, STREAM_API_KEY 등, Git 제외)
├── .env.example                      # 운영 환경 변수 템플릿 (SECRET_KEY, DEBUG, ALLOWED_HOSTS, ADMIN_URL, gemini-api-key, STREAM_API_KEY)
├── .gitignore                        # db.sqlite3, /staticfiles/, /media/, .env 등 제외 (!.env.example 추적)
├── DEPLOY_PYTHONANYWHERE.md          # PythonAnywhere 단계별 배포·보안 설정 매뉴얼
├── LICENSE                           # MIT 오픈소스 라이선스
├── README.md                         # 프로젝트 작동 구조 문서 (현재 파일)
├── db.sqlite3                        # 로컬 SQLite 데이터베이스 (Git 제외)
├── staticfiles/                      # collectstatic 수집 결과 (Git 제외)
├── media/                            # 업로드된 악보 PDF/이미지 저장소 (Git 제외)
├── django_project/
│   ├── settings.py                   # 앱 등록, ko-kr/Asia/Seoul, DEBUG/SECRET_KEY 환경변수, STATIC/MEDIA, LOGIN 리다이렉트
│   ├── urls.py                       # 루트(/ → playlist), /{DJANGO_ADMIN_URL}, /media/ 직접 공개 서빙 차단
│   ├── wsgi.py                       # WSGI 배포 진입점
│   └── asgi.py                       # ASGI 진입점
└── playlist/
    ├── apps.py                       # PlaylistConfig ('Piano/Band Playlist')
    ├── models.py                     # Song, SheetMusic, UserProfile, SongRequest, OverlaySetting, SiteSetting 모델, validate_sheet_file(확장자+15MB), is_pdf()/is_image()
    ├── forms.py                      # SongForm, SheetMusicUpdateForm, validate_uploaded_sheet 헬퍼
    ├── admin.py                      # SongAdmin(SheetMusicInline), SheetMusicAdmin, SuperuserOnlyAdminMixin 기반 CustomUserAdmin(사용자 추가 시 인라인 숨김·일괄 승인 액션)/UserProfileAdmin/SongRequestAdmin/OverlaySettingAdmin/SiteSettingAdmin
    ├── urls.py                       # 인증, 공개, CRUD, 일괄 변경, 악보 관리 라우팅
    ├── views.py                      # 4단계 권한 데코레이터, CRUD, AJAX, 일괄 처리 뷰 로직
    ├── utils.py                      # can_manage_stream / can_edit_playlist / can_view_sheets 4단계 권한 통합 헬퍼
    ├── context_processors.py         # 전 템플릿 can_manage_stream, can_edit_playlist, can_view_sheets, site_name, static_version, is_live, auto_approve_requests 컨텍스트 프로세서
    ├── tests.py                      # 시드/권한/CRUD/악보/일괄/보안/카테고리/메모·PDF/AI스캔/장르/승인·방송API·오버레이·사이트설정·테마·치지직 감지·Admin 사용자 추가·4단계 권한 매트릭스·복합 필터/검색/정렬/URL 동기화·app.js 통합·/healthz/·PG 방어·곡 번호 검색·오늘 연주 완료/중복 차단/랜덤 선곡/대기열 순서 변경/방송 OFF 자동 리셋 테스트 (46개)
    ├── services/
    │   ├── __init__.py
    │   ├── chzzk.py                  # 치지직(CHZZK) live-status 감지 서비스 (urllib.request + 60초 캐싱 + LIVE ON→OFF 최근 처리 내역 자동 리셋)
    │   └── sheet_scanner.py          # pypdf 1페이지 PDF 추출 + Gemini Helium BPM·Key 추출 서비스
    ├── templatetags/
    │   ├── __init__.py
    │   └── playlist_extras.py        # linkify_memo XSS 안전 URL 자동 하이퍼링크 필터
    ├── migrations/
    │   ├── 0001_initial.py           # Song, SheetMusic 초기 마이그레이션
    │   ├── 0002_alter_sheetmusic_file.py # validate_sheet_file 커스텀 검증기 적용
    │   ├── 0003_alter_song_category.py   # Piano/Band/Vocal 중복 카테고리 조합 확장
    │   ├── 0004_song_is_ai_scanned.py    # 곡당 1회 AI 스캔 제한 플래그 추가
    │   ├── 0005_song_genre.py            # 곡 장르(KPOP/JPOP/POP/OTHER) 필드 추가
    │   ├── 0006_songrequest_userprofile.py # UserProfile(악보 승인) 및 SongRequest(신청곡) 추가
    │   ├── 0007_overlaysetting.py        # OBS 오버레이 커스텀 설정(OverlaySetting) 추가
    │   ├── 0008_sitesetting.py           # 동적 사이트 이름 설정(SiteSetting) 추가
    │   ├── 0009_sitesetting_auto_approve_requests_and_more.py # 치지직 방송 감지/승인 모드 필드 및 SongRequest PENDING 추가
    │   └── 0010_sitesetting_recent_requests_reset_at_and_more.py # Song play_count/last_played_at, SongRequest queue_order/play_counted/completed_at, SiteSetting was_live/recent_requests_reset_at 추가
    ├── management/commands/
    │   └── seed_songs.py             # 선택 사항 샘플 2곡 멱등 적재 커맨드 (get_or_create)
    ├── templates/playlist/
    │   ├── base.html                 # 공통 헤더(다크/라이트 토글, 최상위 관리자 사이트 이름 변경 모달)/네비게이션/토스트
    │   ├── login.html                # 관리자 로그인 페이지 (스튜디오 클린 카드)
    │   ├── song_list.html            # 메인 플레이리스트 (통계 바, 필터, 리스트/카드, 일괄 편집 바)
    │   ├── song_detail.html          # 곡 상세, 메모 자동 링크, PDF.js 뷰어, 라이트박스, 연주 모드, 악보 관리
    │   ├── song_form.html            # 곡 등록/수정 폼 + 드래그 앤 드롭 업로드 + 등록 악보 일괄 관리
    │   ├── song_confirm_delete.html  # 곡 삭제 확인 페이지
    │   ├── request_manage.html       # 방송용 신청곡 큐 관리 대시보드 (관리자 전용)
    │   └── request_overlay.html      # OBS 브라우저 소스용 투명 신청곡 오버레이 (5초 자동 갱신)
    └── static/playlist/
        ├── css/style.css             # 스위스 에디토리얼 4색 다크·라이트 테마, 좌측 사이드바 + 고밀도 테이블, 반응형 레이아웃
        └── js/app.js                 # 실시간 필터, 일괄 선택/Shift+클릭, PDF.js 뷰어, 라이트박스/연주 모드, AJAX
```

---

## 4. 데이터베이스 모델 구조

하나의 곡(`Song`)에 여러 개의 악보(`SheetMusic`)를 연결하는 **1 : N 관계**(`on_delete=models.CASCADE`, `related_name='sheets'`)입니다.

```mermaid
erDiagram
    Song ||--o{ SheetMusic : "sheets (1:N)"
    Song ||--o{ SongRequest : "song (nullable 1:N)"
    User ||--o| UserProfile : "profile (1:1)"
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
        PositiveIntegerField play_count "누적 연주 횟수"
        DateTimeField last_played_at "마지막 연주 시각 (nullable)"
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
    UserProfile {
        BigAutoField id PK
        OneToOneField user FK "User.id (CASCADE)"
        BooleanField is_sheet_approved "악보 열람 승인 여부"
    }
    SongRequest {
        BigAutoField id PK
        ForeignKey song FK "Song.id (SET_NULL, nullable)"
        CharField song_title "자유 신청곡 제목"
        CharField requester "시청자 닉네임"
        CharField message "신청 메모"
        CharField status "PENDING | WAITING | PLAYING | DONE | SKIPPED"
        PositiveIntegerField queue_order "대기열 표시 순서"
        BooleanField play_counted "연주 횟수 반영 여부"
        DateTimeField completed_at "처리 시각 (nullable)"
        DateTimeField created_at "신청 일시"
    }
    OverlaySetting {
        BigAutoField id PK
        CharField position "top-left | top-right | bottom-left | bottom-right"
        IntegerField margin_x "좌우 여백 px (기본 24)"
        IntegerField margin_y "상하 여백 px (기본 24)"
        CharField accent_color "강조색 #RRGGBB (기본 #38bdf8)"
        CharField text_color "글자색 #RRGGBB (기본 #ffffff)"
        CharField bg_color "배경색 #RRGGBB (기본 #0f172a)"
        IntegerField bg_opacity "배경 불투명도 0~100% (기본 70)"
        IntegerField font_size "기본 글자 크기 px (기본 16)"
        IntegerField max_items "대기열 최대 표시 곡 수 (기본 5)"
    }
```

- **`SheetMusic` 파일 판별 메서드 및 보호 서빙 (`playlist/models.py`, `playlist/views.py`):**
  - `extension` / `filename` 프로퍼티로 파일 확장자·이름을 추출합니다.
  - `is_pdf()`: `.pdf` 여부 반환 → 승인 사용자/관리자에게 PDF.js 커스텀 뷰어(가로 1쪽/2쪽 펼침/세로 스크롤, 실패 시 동일 출처 `<iframe>` 폴백) 렌더링.
  - `is_image()`: `.png`, `.jpg`, `.jpeg`, `.webp` 여부 반환 → 승인 사용자/관리자에게 고해상도 미리보기 및 라이트박스 렌더링.
  - 업로드 시 커스텀 Validator `validate_sheet_file`(`playlist/models.py`)과 `validate_uploaded_sheet()` 헬퍼(`playlist/forms.py`)로 **확장자(대소문자 무관 `pdf`, `png`, `jpg`, `jpeg`, `webp`)** 및 **최대 파일 용량(`15MB` 이하)**을 백엔드에서 강제 검증하며, 위반 시 한국어 에러 메시지를 반환합니다.
  - 악보 파일은 `/media/` 공개 URL로 노출하지 않고 `/sheets/<sheet_id>/file/` 전용 보호 엔드포인트를 통해서만 `FileResponse`로 스트리밍합니다(미승인·비로그인 접근 시 `Http404`).
- **Admin 연동 (`playlist/admin.py`):**
  - `SongAdmin`에 `SheetMusicInline(TabularInline)`이 포함되어 있어 곡과 악보를 한 화면에서 관리할 수 있습니다.
  - `CustomUserAdmin`은 사용자 생성(Add) 화면에서 `UserProfileInline`을 숨겨(`get_inline_instances`) `post_save` 시그널(`ensure_user_profile`)과의 `UNIQUE constraint` 500 충돌을 방지하며, `save_formset`에서도 `update_or_create`로 안전하게 저장합니다.
  - 사용자 목록에서 `is_superuser`, `is_staff`(인라인 편집), `is_sheet_approved_display`(필터·정렬·일괄 승인/해제 액션)를 한눈에 관리할 수 있습니다.
  - `SuperuserOnlyAdminMixin`이 `User`, `UserProfile`, `SongRequest`, `OverlaySetting`, `SiteSetting` Admin에 적용되어 `is_staff` 비-슈퍼유저의 접근을 차단합니다.

---

## 5. URL 라우팅 및 API 작동 흐름

| 경로 | HTTP | 뷰 / 이름 | 권한 | 역할 |
| --- | --- | --- | --- | --- |
| `/healthz/` | GET | `healthz` (`playlist:healthz`) | 공개 | Docker/로드밸런서용 경량 헬스체크 (DB `SELECT 1`만 확인 후 `200 {"status": "ok"}` / 실패 시 `503`) |
| `/login/` | GET/POST | `LoginView` (`playlist:login`) | 공개 | 승인 사용자 및 관리자 로그인 (이미 로그인 시 `/` 이동, 회원가입 없음) |
| `/logout/` | POST | `LogoutView` (`playlist:logout`) | 공개 | Django 5.x 호환 POST 로그아웃 (`/` 이동) |
| `/` | GET | `song_list` (`playlist:song_list`) | 공개 | 전체 곡 목록, 통계 요약 바, 필터/정렬, (관리자) 일괄 편집 UI (악보 관련 UI·필터는 승인 사용자/관리자 한정) |
| `/song/<pk>/` | GET | `song_detail` (`playlist:song_detail`) | 공개 | 곡 메타데이터, 연주 메모(자동 하이퍼링크), (승인 사용자/관리자 한정) 인라인 악보 뷰어·라이트박스·연주 모드 — 미승인 시 악보 완전 은닉 |
| `/song/new/` | GET/POST | `song_create` (`playlist:song_create`) | 하위 관리자 이상 (`can_edit_playlist`) | 새 곡 등록 + 초기 악보 다중 업로드 |
| `/song/<pk>/edit/` | GET/POST | `song_edit` (`playlist:song_edit`) | 하위 관리자 이상 (`can_edit_playlist`) | 곡 정보 수정 + 추가 업로드 + 등록 악보 인라인/일괄 관리 |
| `/song/<pk>/delete/` | GET/POST | `song_delete` (`playlist:song_delete`) | 하위 관리자 이상 (`can_edit_playlist`) | 곡 및 연결된 모든 악보 파일/레코드 영구 삭제 |
| `/sheets/<sheet_id>/file/` | GET | `sheet_file` (`playlist:sheet_file`) | 승인/스태프 (`404` 은닉) | 보호된 악보 파일 스트리밍 (`FileResponse`, `?download=1` 첨부 다운로드, 미승인 시 `Http404`) |
| `/api/songs/search/` | GET | `api_songs_search` (`playlist:api_songs_search`) | 공개 | 방송용 곡 검색 (제목·아티스트·곡 번호 `12`/`#12`/`12번`, 정확한 번호 우선, 상위 10곡, 악보 정보 미포함 JSON) |
| `/api/songs/random/` | GET | `api_songs_random` (`playlist:api_songs_random`) | 공개 | 시청자용 랜덤 추천곡 1곡 반환 (현재 필터 적용, 오늘 완료·대기열 우선 제외, 악보 정보 미노출 JSON) |
| `/api/requests/queue/` | GET | `api_requests_queue` (`playlist:api_requests_queue`) | 공개 | 현재 `PLAYING`/`WAITING`(`queue_order` 순) 신청곡 큐 + `settings`(OBS 오버레이 설정) JSON |
| `/api/requests/add/` | POST | `api_requests_add` (`playlist:api_requests_add`) | `X-API-Key` / 최고 관리자 (`is_superuser`) | 방송 신청곡 등록 (`@csrf_exempt`, 플레이리스트 자동 매칭) |
| `/api/requests/public-add/` | POST | `api_requests_public_add` (`playlist:api_requests_public_add`) | 공개 (방송 중 한정) | 비로그인 방문자 곡 신청 (오늘 이미 연주 완료된 곡 `409` 차단, 30초 쿨타임, 자동=`WAITING`/수동=`PENDING` 분기) |
| `/api/requests/reorder/` | POST | `api_requests_reorder` (`playlist:api_requests_reorder`) | **최고 관리자 (`is_superuser`, CSRF 필수)** | 대기열 드래그 앤 드롭 순서(`queue_order`) 저장 (관리자 화면·OBS 오버레이 동시 반영) |
| `/api/requests/recent/reset/` | POST | `api_requests_recent_reset` (`playlist:api_requests_recent_reset`) | **최고 관리자 (`is_superuser`, CSRF 필수)** | '최근 처리된 곡' 목록 수동 리셋(`recent_requests_reset_at` 갱신, `play_count` 보존) |
| `/api/requests/poll/` | GET | `api_requests_poll` (`playlist:api_requests_poll`) | **최고 관리자 (`is_superuser`, 항상 403)** | 관리 대시보드 5초 폴링용(새 신청곡 알림음 트리거·세션 카운트·방송 ON→OFF 자동 리셋 동기화) |
| `/api/stream-settings/` | POST | `api_stream_settings` (`playlist:api_stream_settings`) | **최고 관리자 (`is_superuser`, 항상 403)** | 치지직 채널 ID·자동 감지·수동 강제 ON·자동/수동 승인 모드 저장 (방송 `ON → OFF` 시 최근 처리 내역 자동 리셋) |
| `/api/requests/<req_id>/status/` | POST | `api_request_status` (`playlist:api_request_status`) | `X-API-Key` / 최고 관리자 (`is_superuser`) | 신청곡 상태 변경 (`PLAYING`/`DONE`/`SKIPPED`/`WAITING` — `DONE` 시 `play_count`/`last_played_at` 1회 반영) |
| `/api/overlay/settings/` | POST | `api_overlay_settings` (`playlist:api_overlay_settings`) | **최고 관리자 (`is_superuser`, 항상 403)** | OBS 오버레이 위치·여백·색상·투명도·글자 크기·표시 곡 수 검증/저장 |
| `/api/site-settings/` | POST | `api_site_settings` (`playlist:api_site_settings`) | **최고 관리자 (`is_superuser`, 항상 403)** | 동적 `site_name` 검증/저장 (`is_staff`만 있는 계정·비로그인 `403`) |
| `/requests/manage/` | GET | `request_manage` (`playlist:request_manage`) | **최고 관리자 (`is_superuser`)** | 방송용 신청곡 큐 관리 대시보드 + OBS 오버레이 커스텀·실시간 미리보기 |
| `/overlay/requests/` | GET | `request_overlay` (`playlist:request_overlay`) | 공개 | OBS 브라우저 소스용 투명 오버레이 (5초 폴링으로 대기열·스타일 동적 갱신) |
| `/songs/bulk-update/` | POST | `bulk_update_songs` (`playlist:bulk_update_songs`) | 하위 관리자 이상 (AJAX 403) | 선택 곡의 `status`/`category`/`genre`/`is_setlist`를 ORM `.update()`로 일괄 갱신 + 최신 `stats` JSON 반환 |
| `/song/<pk>/toggle-setlist/` | POST | `toggle_setlist` (`playlist:toggle_setlist`) | 하위 관리자 이상 (항상 403) | 셋리스트 별표 토글 후 `is_setlist`, `setlist_count` JSON 반환 |
| `/song/<pk>/quick-status/` | POST | `quick_status` (`playlist:quick_status`) | 하위 관리자 이상 (항상 403) | 곡 상세에서 연습 상태 즉시 변경 JSON 반환 |
| `/song/<pk>/scan-sheet/` | POST | `scan_song_sheet_view` (`playlist:scan_song_sheet`) | 하위 관리자 이상 (항상 403) | 대표 악보 1페이지 Gemini AI 스캔(BPM·키 추출, 곡당 1회 제한) |
| `/songs/bulk-scan/` | POST | `bulk_scan_songs` (`playlist:bulk_scan_songs`) | 하위 관리자 이상 (항상 403) | 선택 곡 중 미스캔 악보 일괄 AI 스캔 (비어 있는 BPM·키만 채움) |
| `/song/<pk>/sheets/upload/` | POST | `sheet_upload` (`playlist:sheet_upload`) | 하위 관리자 이상 (AJAX 403) | 다중 악보 파일 업로드 (`_save_uploaded_sheets` 헬퍼 사용) |
| `/song/<pk>/sheets/bulk-delete/` | POST | `sheet_bulk_delete` (`playlist:sheet_bulk_delete`) | 하위 관리자 이상 (AJAX 403) | 선택한 여러 악보의 실제 파일과 DB 레코드 일괄 삭제 |
| `/sheet/<sheet_id>/update/` | POST | `sheet_update` (`playlist:sheet_update`) | 하위 관리자 이상 (AJAX 403) | 개별 악보 라벨·표시 순서 수정 |
| `/sheet/<sheet_id>/delete/` | POST | `sheet_delete` (`playlist:sheet_delete`) | 하위 관리자 이상 (AJAX 403) | 개별 악보 파일 및 DB 레코드 삭제 |
| `/{ADMIN_URL}` | GET/POST | `admin.site.urls` | **최고 관리자** (사용자/설정/신청곡 제한) | 숨겨진 Django 관리자 페이지 (기본 `'studio-manage-admin/'`, 기존 `/admin/`은 `404` 차단) |

> 악보 업로드·수정·삭제나 곡 일괄 변경이 발생하면 `Song.updated_at`을 갱신하여 메인 페이지의 **최근 수정순** 정렬에 즉시 반영됩니다.

---

## 6. 권한 제어(Authorization) 작동 원리

### 백엔드 권한 헬퍼 & 보호 데코레이터 (`playlist/utils.py`, `playlist/views.py`)

1. **`can_manage_stream(user)` / `can_edit_playlist(user)` / `can_view_sheets(user)`** (`playlist/utils.py` + `playlist/context_processors.py`)
   - `can_manage_stream`: 로그인 상태의 `is_superuser`일 때만 `True`.
   - `can_edit_playlist`: 로그인 상태의 `is_superuser` 또는 `is_staff`일 때 `True`.
   - `can_view_sheets`: 로그인 상태이면서 `is_superuser`, `is_staff`, 또는 `UserProfile.is_sheet_approved == True`일 때만 `True` (`profile`/`userprofile` 조회 시 `ObjectDoesNotExist` 방어).
   - 컨텍스트 프로세서가 모든 템플릿에 위 3개 플래그를 주입하며, `/sheets/<sheet_id>/file/`은 미승인·비로그인 접근 시 **`Http404`**로 존재 자체를 은닉하고 승인된 요청에만 `Cache-Control: private, no-store` 헤더로 파일을 스트리밍합니다.
2. **`@stream_manager_required`** (`request_manage`)
   - 비로그인 일반 요청은 `/login/?next=<요청경로>`로 리다이렉트(AJAX는 `403 JSON`), 로그인했으나 `is_superuser`가 아닌 경우(`is_staff` 포함) `403`으로 차단하며 로그인 템플릿에 `permission_error`를 안내합니다.
3. **`@stream_api_login_required`** (`api_overlay_settings`, `api_stream_settings`, `api_site_settings`)
   - 미인증 또는 `is_superuser`가 아닌 모든 요청에 항상 **`403 JSON`**을 반환합니다.
4. **`@admin_login_required`** (`song_create`, `song_edit`, `song_delete`)
   - 비로그인 직접 접속 시 `/login/?next=<요청경로>`로 리다이렉트하고, `can_edit_playlist`가 없는 일반(승인) 계정이면 `403`으로 차단합니다.
5. **`@ajax_or_login_required`** (`bulk_update_songs`, `sheet_upload`, `sheet_update`, `sheet_delete`, `sheet_bulk_delete`)
   - 비로그인 AJAX 요청 또는 편집 권한(`can_edit_playlist`)이 없는 계정의 요청이면 HTML 리다이렉트 대신 **`403 JsonResponse`**를 반환합니다.
   - 비로그인 일반 브라우저 POST 요청은 `/login/`으로 리다이렉트합니다.
6. **`@api_login_required`** (`toggle_setlist`, `quick_status`, `scan_song_sheet_view`, `bulk_scan_songs`)
   - 순수 Fetch/AJAX 전용 엔드포인트로, 헤더 유무와 관계없이 비로그인·권한 부족 요청에 항상 **`403 JSON`**을 반환합니다.
7. **`_is_stream_api_authorized`** (`api_requests_add`, `api_request_status`)
   - 방송 신청곡 쓰기·상태 변경 API는 요청 헤더 `X-API-Key`가 `STREAM_API_KEY`와 일치하거나 **최고 관리자(`is_superuser`)** 세션 로그인 상태일 때만 허용합니다.

### 템플릿 조건부 UI (`can_manage_stream`, `can_edit_playlist`, `can_view_sheets`)

- **비로그인 / 미승인 사용자 (`can_view_sheets=False`):** 악보 섹션, 인라인 뷰어, 다운로드 버튼, 연주 모드 버튼, AI 악보 스캔 버튼, 메인 목록의 악보 배지·개수·`악보 있음` 필터·통계 카드가 DOM과 HTML 소스에서 **완전히 제거**됩니다.
- **악보 승인 일반 사용자 (`can_view_sheets=True`, `can_edit_playlist=False`):** 악보 인라인 뷰어, 다운로드, 확대 라이트박스, 연주 모드, `악보 있음` 필터·통계를 열람할 수 있습니다. 곡·악보 편집·업로드·삭제·일괄 편집·AI 스캔·신청곡 관리 UI는 숨겨지며 백엔드에서도 `403`으로 차단됩니다.
- **하위 관리자 (`can_edit_playlist=True`, `can_manage_stream=False`):** `새 곡 추가`, 곡/악보 편집·업로드·AI 스캔·삭제, 셋리스트 토글, 전체 선택/일괄 편집 UI가 활성화됩니다. `신청곡 관리` 링크와 사이트 이름 편집 버튼·모달은 숨겨지며 해당 엔드포인트는 `403`으로 차단됩니다.
- **최고 관리자 (`can_manage_stream=True`):** 위 모든 기능과 함께 `신청곡 관리`, 방송 감지/수동 ON·OFF, OBS 오버레이 설정, 사이트 이름 편집 버튼·모달이 모두 활성화됩니다.

---

## 7. 프론트엔드 작동 구조 (`app.js` & `style.css`)

### 디자인 시스템 (스위스 에디토리얼 · 엄격한 4색 / 고밀도 사이드바 워크스페이스)
- **엄격한 4색 팔레트 & 테마 전환:** 라이트 기본(배경 `#F8F8F6`, 텍스트 `#111111`, 보조 `#666666`, 포인트 `#D9381E`), 다크 토글(배경 `#111111`, 텍스트 `#F8F8F6`, 보조 `#999999`, 포인트 `#D9381E`)만 사용하며 `box-shadow`, `backdrop-filter`, 그라데이션, 이모지 장식을 전면 제거했습니다.
- **샤프 모서리 & 1px 구분선:** 모든 UI 모서리를 `border-radius: 0px ~ 2px` 이하로 제한하고, 영역 구분은 오직 `1px solid` 테두리선으로만 처리합니다.
- **타이포그래피 위계:** `Pretendard` + `Inter` 조합과 `font-variant-numeric: tabular-nums`(곡 번호, BPM, 키, 시간)로 세로 줄을 정렬합니다.
- **레이아웃 구조:** 데스크톱(`>= 1024px`)에서는 좌측 고정 사이드바(메뉴·통계·테마 토글·로그인/관리) + 우측 워크스페이스(메인 상단 장르·파트·연습 상태·악보 유무·셋리스트 필터 바 + 고밀도 데이터 테이블 `/`), 좌측 메타·제어 패널 + 우측 악보/대기열 워크스페이스(`/song/<id>/`, `/requests/manage/`)로 구성되며, 모바일/태블릿(`< 1024px`)에서는 상단 접이식 드로어와 2단 카드형 반응형 구조로 전환됩니다.
- **OBS 오버레이 & 연주 모드:** `/overlay/requests/`는 투명 배경·5초 폴링·커스텀 설정·테마 격리를 유지하면서 `border-radius: 2px`, 그림자/블러 제거, `1px solid` 테두리, `#D9381E` 기본 포인트 톤으로 통일했으며, 갤럭시 탭 S9 전체화면 연주 모드(`:fullscreen`/`100dvh`)도 그대로 유지됩니다.

### 7-1. 메인 플레이리스트 (`/`)
- 서버가 곡 목록과 요약 통계를 내려줍니다. `with_sheets` 통계 카드, `data-sheets` 속성, `악보 있음` 필터 칩은 **`can_view_sheets=True`일 때만** 렌더링되며, 미승인·비로그인 시에는 3열 통계(`전체 곡`, `완곡 가능`, `셋리스트`)만 표시되고 `?has_sheets=1` 파라미터도 무시됩니다.
- 각 곡 항목(`<article class="song-item">`)에 `data-song-id`, `data-number`, `data-title`, `data-artist`, `data-category`, `data-status`, `data-genre`, `data-setlist`, `data-updated`(승인 시 `data-sheets` 포함) 속성을 부여합니다.
- [app.js](playlist/static/playlist/js/app.js)가 이 속성을 읽어 **서버 재요청 없이 즉시** 다음 기능을 수행합니다.
  - 곡 제목/아티스트/곡 번호(`12`, `#12`, `#012`) 실시간 검색 (정확한 번호 일치 최상단 우선 노출, 초기 URL에 서버 필터 검색어 `q`가 포함된 상태에서 검색어를 지우거나 범위를 넓히면 300ms 디바운스·`Enter` 즉시 재조회로 DOM과 URL 불일치를 방지)
  - 장르(`전체` / `K-POP` / `J-POP` / `POP` / `기타` / `미분류`, GET `?genre=...` 서버·클라이언트 조합 필터 지원)
  - 카테고리(`전체` / `Piano` / `Band` / `Vocal` — **중복 토글 지원**, 클릭 순서와 무관하게 `PIANO,BAND,VOCAL` 정규 순서로 중복 제거·직렬화), 토글(`악보 있음`(승인 사용자/관리자 한정) / `셋리스트만 보기`), 연습 상태별 필터 조합
  - 정렬(`번호순`(`#000` 포함) / `제목순` / `아티스트순` / `최근 수정순` — 서버·클라이언트 모두 `songId` 타이브레이커 일치)
  - 쿼리 파라미터 정규화(`genre`/`category`/`status`/`sort` 무효값 안전 폴백, SSR 활성 칩·정렬 선택 상태 동기화), URL 쿼리 동기화(`history.replaceState`, 해시 보존) 및 통계 카드 클릭 숏컷(기존 검색어 `q` 동시 초기화)
  - 리스트형 / 카드형 보기 전환 (`localStorage`의 `pb_playlist_view` 키에 저장)

### 7-2. 일괄 편집 & 전체 선택 (관리자 전용)
- **상단 선택 바 (`#bulk-select-bar`):** 현재 필터링되어 화면에 보이는 곡(`.song-item:not(.hidden-by-filter)`)만 대상으로 동작하는 전체 선택 체크박스, `전체 선택`/`전체 해제` 토글 버튼, `선택 반전`, `선택 해제` 버튼을 제공합니다.
- **`Shift + 클릭` 범위 선택:** 직전에 클릭한 곡과 현재 클릭한 곡 사이의 보이는 곡들을 한 번에 같은 체크 상태로 지정합니다.
- **하단 플로팅 작업 바 (`#bulk-action-bar`):** 1곡 이상 선택 시 부드럽게 나타나며, 선택 수 표시·연습 상태/카테고리/장르/셋리스트 드롭다운·`적용`·`✨ 선택 곡 AI 스캔`·`전체 선택`/`전체 해제`·`선택 해제` 버튼을 제공합니다. 적용 완료 시 서버 응답의 `stats`와 `applied` 값으로 DOM 배지·별표·상단 통계 바를 즉시 갱신하고 토스트 알림을 띄웁니다.

### 7-3. 인라인 악보 뷰어, 연주 모드 및 악보 관리 (`/song/<pk>/`, `/song/<pk>/edit/`)
- **승인 사용자/관리자 한정 악보 렌더링:** `sheets_json_data`(`{{ sheets_json_data|json_script:"song-sheets-data" }}`), PDF.js 뷰어, 이미지 라이트박스, 연주 모드, `/sheets/<sheet_id>/file/` 링크는 **`can_view_sheets=True`일 때만** 서버 템플릿에서 렌더링됩니다. 미승인·비로그인 방문자의 HTML에는 악보 데이터가 전혀 주입되지 않으며, 연주 메모 자동 하이퍼링크(`linkify_memo`)만 공개됩니다.
- **연주 메모 자동 하이퍼링크:** `playlist/templatetags/playlist_extras.py`의 `linkify_memo` 필터가 `http://`, `https://`, `www.` URL을 자동 감지해 `target="_blank" rel="noopener noreferrer"` 링크(`.memo-link`, `#38BDF8`, `word-break: break-all`)로 변환하며, 끝 문장부호 분리·HTML 이스케이프·`<br>` 줄바꿈을 유지해 XSS를 방지합니다.
- **이미지 악보:** 고해상도 미리보기 + 클릭 시 전체화면 라이트박스(확대/축소 `40%–260%`, 이전/다음 이동, 키보드 단축키 `Esc`, `←/→`, `+/-`, `0`).
- **PDF 악보:** PDF.js CDN(`pdfjs-dist@3.11.174`) 기반 `createPdfViewer()` 커스텀 뷰어로 **가로 1쪽(기본)**, **가로 2쪽(펼침)**, **세로 스크롤** 3가지 보기 모드를 지원합니다(`localStorage` `pb_pdf_view_mode` 기억). 이전/다음 이동, 현재 페이지 표시, 확대/축소(`50%–240%`), 키보드(`←`/`→`), 터치 스와이프, 스테이지 좌/우 클릭 넘김과 CDN 로딩 실패 시 `<iframe>` 폴백, 새 탭 전체화면/다운로드 버튼을 제공합니다.
- **연주 모드 (Performance Mode — 태블릿·모바일·PC 반응형 전체화면):** `:fullscreen` / `:-webkit-full-screen` 및 `100dvh` 기반 여백 없는 전체화면 뷰어로, **화면 맞춤(Fit Page)**, **가로 꽉 채우기(Fit Width)**, **2페이지 양면(PDF 전용)** 모드를 지원합니다(`localStorage` `pb_perf_fit_mode`). 상단·하단 컨트롤 바는 `position: fixed` 플로팅 오버레이로 동작하며 악보 중앙 터치로 숨김/표시 토글, 좌/우 터치·스와이프로 페이지 넘김이 가능하고, 창 크기 변경(`resize`)·화면 회전(`orientationchange`)·전체화면 전환(`fullscreenchange`) 시 악보 해상도를 즉시 재계산합니다.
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
| `CSRF_TRUSTED_ORIGINS` | 기본 `['https://*.pythonanywhere.com']` + 환경 변수 `DJANGO_CSRF_TRUSTED_ORIGINS`(쉼표 구분) 추가 지원 |
| `DATABASE_URL` | 미설정 시 기본 SQLite3 (`db.sqlite3`). 설정 시 `dj_database_url` 지연 import로 PostgreSQL 사용 (`conn_max_age=600`, `conn_health_checks=True`, 잘못된 URL은 즉시 에러) |
| `DJANGO_ENABLE_WHITENOISE` | 기본 `False` (PythonAnywhere 의존성 보호). `True`일 때만 `WhiteNoiseMiddleware` + `CompressedStaticFilesStorage` 활성화 (`/media/` 미연결) |
| `DJANGO_SECURE_SSL_REDIRECT` / `DJANGO_COOKIE_SECURE` | 기본값 `not DEBUG` (PythonAnywhere HTTPS 보안 유지). Docker 로컬 HTTP는 둘 다 `False`, AWS EC2+Caddy 운영은 리다이렉트 `False`·쿠키 `True` |
| `STATIC_URL` / `STATIC_ROOT` | `'/static/'` / `BASE_DIR / 'staticfiles'` |
| `MEDIA_URL` / `MEDIA_ROOT` | `'/media/'` / `BASE_DIR / 'media'` (공개 URL 직접 서빙 비활성화 — `/sheets/<sheet_id>/file/` 전용 보호 스트리밍) |
| `X_FRAME_OPTIONS` | `'SAMEORIGIN'` (PDF 동일 출처 `<iframe>` 임베드 허용) |
| `LOGIN_URL` / `LOGIN_REDIRECT_URL` / `LOGOUT_REDIRECT_URL` | `'/login/'` / `'/'` / `'/'` |
| `GEMINI_API_KEY` / `GEMINI_MODEL` | `load_dotenv(BASE_DIR / '.env')` 후 `gemini-api-key`(우선) 또는 `GEMINI_API_KEY` 로드, 모델 기본값 `'gemini-helium'` (`thinking_level=low`, `GEMINI_MODEL` 오버라이드 지원) |
| `STREAM_API_KEY` | 방송 신청곡 쓰기·상태 변경 API용 `X-API-Key` 인증 키 (`.env` / 환경 변수) |

### 운영 전용 보안 옵션 (`if not DEBUG:`)

`DJANGO_DEBUG=False`로 실행되면 아래 HTTPS·쿠키·헤더 보안 설정이 자동 활성화됩니다.

- `SESSION_COOKIE_SECURE = True`, `CSRF_COOKIE_SECURE = True`, `SESSION_COOKIE_HTTPONLY = True`
- `SECURE_CONTENT_TYPE_NOSNIFF = True`, `SECURE_BROWSER_XSS_FILTER = True`
- `X_FRAME_OPTIONS = 'SAMEORIGIN'` (인라인 PDF 악보 뷰어 유지를 위해 유지; `check --deploy`의 `security.W019`는 의도된 경고)
- `SECURE_SSL_REDIRECT = True`, `SECURE_PROXY_SSL_HEADER = ('HTTP_X_FORWARDED_PROTO', 'https')`
- `SECURE_HSTS_SECONDS = 31536000`, `SECURE_HSTS_INCLUDE_SUBDOMAINS = True`, `SECURE_HSTS_PRELOAD = True`
- 기본 시크릿 키(`django-insecure-...` / 템플릿 플레이스홀더)가 남아 있으면 `DEBUG=False` 기동 시 `ImproperlyConfigured`로 즉시 차단됩니다.
- 추가 하드닝: `SESSION_COOKIE_SAMESITE = 'Lax'`, `CSRF_COOKIE_SAMESITE = 'Lax'`, `SECURE_REFERRER_POLICY = 'same-origin'`, `DATA_UPLOAD_MAX_MEMORY_SIZE = 20MB`, `FILE_UPLOAD_MAX_MEMORY_SIZE = 16MB`, `TRUST_X_FORWARDED_FOR`(기본 `not DEBUG` — 신뢰 프록시가 추가한 우측 유효 IP 사용)
- 애플리케이션 계층 방어: 악보 업로드 확장자 + 15MB + **매직 바이트 시그니처** 검증, `sheet_file` **`MEDIA_ROOT` 경로 탐색(Path Traversal) 차단 + MIME 화이트리스트 + `X-Content-Type-Options: nosniff`**, `@csrf_exempt` 신청곡 API의 세션 호출 시 **CSRF 강제 검증**, `next` 파라미터 오픈 리다이렉트 차단(`url_has_allowed_host_and_scheme`), OBS 오버레이/미리보기 DOM `textContent` 렌더링(XSS 방어), AI 스캔 예외 메시지 마스킹(내부 경로·시크릿 노출 차단)

---

## 9. 로컬 실행, 테스트 및 배포

### 로컬 실행 (Python 3.11 가상환경 기준)

```powershell
# 1. 마이그레이션 적용
python manage.py migrate

# 2. (선택 사항) 샘플 2곡 데이터 적재 (get_or_create 기반 중복 방지, 빈 목록으로 시작하려면 생략 가능)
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

#### 최근 자동화 테스트 검증 결과 (`python manage.py test playlist -v 2`)

| 항목 | 결과 |
| --- | --- |
| 호스트 SQLite 검증 | 총 **46개** — **통과(OK) 46** / 실패 0 / 오류 0 / 스킵 0 (`11.732s`, `check`·`makemigrations --check` 통과) |
| Docker PostgreSQL 16 검증 | 총 **35개** — **통과(OK) 34** / 실패 0 / 오류 0 / 스킵 1 (`6.679s`, `python:3.11-slim` 이미지에 Node.js 미포함으로 `app.js` 테스트 1건만 스킵 — 이전 기준) |
| GitHub Actions 이중 DB CI | `.github/workflows/ci.yml` — `ubuntu-latest` + Node.js 20 환경에서 SQLite·PostgreSQL 16 **모두 46/46 (`skipped=0`)** 및 `check --deploy`(`security.W019`만 허용) 자동 검증 |
| 외부 API 처리 | **실제 외부 호출 없음 (전부 Mock 처리)** — Gemini(`google.genai.Client`, `scan_song_sheet`)와 치지직(`urllib.request.urlopen`) 모두 `unittest.mock.patch`로 격리 |

[tests.py](playlist/tests.py)는 다음 46개 항목을 검증합니다.
1. `seed_songs` 샘플 2곡 적재 및 중복 방지(멱등성)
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
20. OBS 오버레이 커스텀 설정(`OverlaySetting.get_solo()`, `/api/overlay/settings/` 권한·유효성 검증, `/api/requests/queue/` 연동, 미리보기 및 동적 스타일 렌더링) 검증
21. `SiteSetting` 최상위 관리자(`is_superuser`) 전용 사이트 이름 변경 권한(`is_staff` 차단) 및 전역 템플릿 반영 검증
22. 다크/라이트 모드 테마 토글(`pb_theme`, FOUC 방지 인라인 스크립트) 및 OBS 오버레이 투명 배경 격리 검증
23. 신청곡 관리 페이지(`/requests/manage/`) 연결/자유 신청곡 렌더링 및 DB 미마이그레이션 방어 검증
24. 치지직(`CHZZK`) 방송 감지(`OPEN`/`CLOSE`/`URLError` 방어) 및 60초 캐싱 검증
25. 비로그인 곡 신청(오프라인 `403`, 자동 승인 `WAITING` / 수동 승인 `PENDING`, 30초 쿨타임 `429`, 승인 대기열 및 `/api/requests/queue/` 제외) 검증
26. Django Admin 사용자 추가(`302`, `UNIQUE constraint` 500 방지 및 `UserProfile` 자동 생성), 수정 화면 인라인 표시, 프로필 누락 기존 계정 방어, 일괄 악보 승인 액션 및 `is_staff` 비-슈퍼유저의 Admin 접근 차단(`403`) 검증
27. 4단계 권한 매트릭스(최고 관리자/하위 관리자/승인 일반 사용자/미승인·비로그인) 뷰·API·UI 노출 통합 검증
28. 보안 하드닝 통합 테스트(세션 CSRF 강제, 빈 `STREAM_API_KEY` 차단, 비객체 JSON `400`, `sheet_file` 경로 탐색 차단·`nosniff`, 확장자 위조 매직 바이트 거부, `next` 오픈 리다이렉트 방어, `X-Forwarded-For` 레이트 리밋 우회 방어, 오버레이/대시보드 XSS 방어, AI 스캔 예외 메시지 마스킹)
29. 복합 필터(`genre`+다중 `category`+`status`+`has_sheets`+`setlist`)+검색(`q`)+4종 정렬(`number=0` 포함) 및 SSR 활성 칩/정렬/초기화 상태 일치 검증
30. 미분류 장르(`genre=UNSET`) 복합 필터 및 빈 검색 결과(`#playlist-empty` SSR 표시) 검증
31. 다중 파트(`category`) 정규 순서(`PIANO,BAND,VOCAL`)·중복 제거·무효값 필터링 및 `CATEGORY_PARTS_MAP` 정확 매칭 검증
32. 무효한 `genre`/`category`/`status`/`sort` 파라미터 안전 폴백 및 대소문자 무시 정렬(`?sort=TITLE`) 검증
33. `has_sheets=1` 4단계 권한별 은닉/노출 및 다중 악보 곡 `sheet_count` 중복 행 방지 검증
34. Node.js 기반 실제 `app.js` 클라이언트 통합 테스트(복합 필터·검색·정렬·타이브레이커·URL 해시/쿼리 동기화·서버 필터 초기 로드 시 검색어 지우기/300ms 디바운스/`Enter` 재조회·통계 숏컷 검색어 초기화·비로그인 `has_sheets` URL 제거)
35. `/healthz/` 경량 DB 헬스체크(`200 ok` / `503 error`), 싱글톤 Admin(`OverlaySetting`/`SiteSetting`) 2번째 객체 생성 차단, 악보 `order` PostgreSQL 32비트 정수 상한 검증(`0`, `-1`, `2147483648`, `bool` 거부) 및 `transaction.atomic()` savepoint 방어 검증
36. 메인 플레이리스트(`/`, SSR 및 `app.js`)·`/api/songs/search/`·신청곡 매칭의 곡 번호(`Song.number`: `12`, `#12`, `#012`, `0`, `#000`, `# 12`, `12번`) 검색, 정확한 번호 일치 상단 우선 정렬, 숫자 포함 제목·아티스트 `OR` 검색, 정적 파일 `?v=` 캐시 버스터, 없는 번호·비숫자·32비트 초과 정수 안전 빈 결과 및 악보 정보 미노출 검증
37–46. `RequestFeatureTests` (10개): 연주 완료(`DONE`) 시 `play_count`/`last_played_at` 기록 및 `다시 대기` 후 재완료 중복 카운트 방지, 당일 연주 완료 곡 재신청 `409` 차단(쿨타임 미소비), 레거시 `DONE`·로컬 날짜 기준 처리, `/api/songs/random/` 필터 연동·오늘 완료/대기열 우선 제외·폴백·비로그인 악보 은닉, `/api/requests/reorder/` 4단계 권한(`403`)·CSRF 강제·부분 순서 보존 및 OBS `/api/requests/queue/` 반영, 방송 `ON → OFF`(수동 OFF & 치지직 자동 감지 `OPEN → CLOSE`) 최근 처리 내역 자동 리셋(`play_count` 보존) 및 치지직 일시 오류 오리셋 방지, `/api/requests/recent/reset/` 수동 리셋 & `/api/requests/poll/` 폴링, 신규 Studio Clean UI 컨트롤(`랜덤 추천곡`, `오늘 완료`, 알림음 Mute 토글, 드래그 핸들, `내역 리셋`) 렌더링 검증

### PythonAnywhere 배포 (기본 1인 상시 운영 — WSGI + SQLite)
별도 서버 비용 없이 1인 개인 플레이리스트를 상시 운영할 수 있는 기본 호스팅 구성입니다. 상세 배포, 보안 설정 및 재배포 절차는 [DEPLOY_PYTHONANYWHERE.md](DEPLOY_PYTHONANYWHERE.md)를 참고해 주세요.

### Docker Compose & 클라우드 HTTPS 배포 아키텍처 (PostgreSQL 16 + Gunicorn + WhiteNoise + Caddy)

```bash
# 로컬 HTTP 검증용 (기본 포트 8000, Windows 포트 충돌 시 WEB_PORT=8080 등으로 오버라이드 가능)
docker compose up --build -d
# 헬스체크 확인: http://127.0.0.1:8000/healthz/ -> {"status": "ok"}
# 컨테이너 내부 테스트 실행
docker compose exec web python manage.py test playlist -v 2
# 종료
docker compose down

# 운영 HTTPS 배포용 (Caddy 자동 HTTPS + PostgreSQL 16)
# .env에 DOMAIN, POSTGRES_PASSWORD, DJANGO_SECRET_KEY 등을 설정한 뒤 실행
docker compose -f docker-compose.prod.yml up --build -d
```

- **Gunicorn 동시성 설계 (`--workers 1 --threads 4 --timeout 60`):** 현재 애플리케이션은 치지직 60초 상태 캐시와 공개 신청곡 30초 IP 쿨타임(Rate Limit)에 Django 기본 `LocMemCache`(프로세스 로컬 메모리)를 사용합니다. 멀티 워커를 띄우면 워커별 캐시가 분리되어 쿨타임 우회 및 캐시 무효화 불일치가 발생하므로, 단일 워커 + 4스레드로 메모리 정합성을 보장하고 대용량 PDF 업로드·AI 스캔 지연을 고려해 타임아웃을 60초로 설정했습니다. 추후 트래픽 증가로 멀티 워커 확장이 필요해지면 공유 캐시(Redis 등)로 전환한 뒤 워커 수를 확장하면 됩니다.
- **컨테이너·클라우드 HTTPS 배포 설계 특징:**
  - **자동 HTTPS 리버스 프록시:** `Caddy`가 `DOMAIN` 환경 변수 기준으로 Let's Encrypt 자동 TLS/HTTP/2 발급·갱신 및 HTTP→HTTPS 리다이렉트를 처리합니다.
  - **최소 권한 컨테이너 & 영속 볼륨:** `python:3.11-slim` 기반 비루트 사용자(`appuser`)로 실행되며, PostgreSQL(`postgres_data`)과 보호 미디어 스토리지(`media_data`)를 named volume으로 분리해 컨테이너 재기동 시에도 데이터가 유지됩니다. 정적 파일만 `WhiteNoise`로 서빙하고 `/media/` 직접 접근 차단 및 `/sheets/<id>/file/` 보호 스트리밍 원칙을 그대로 유지합니다.
  - **클라우드(AWS EC2 등) 권장 인프라 보안 기본값:** 암호화 `gp3` 볼륨, IMDSv2 필수(`required`, Docker 컨테이너용 `HttpPutResponseHopLimit=2`), 최소 권한 보안 그룹(`80`/`443` 공개, `22` 관리자 IP `/32` 제한, `5432`/`8000` 외부 비노출).

---

## 10. 저작권 및 법적 고지 (악보 사용 권한 안내)

### 1. 저작권 명시 상업용 악보 미사용 원칙
- **본 프로젝트는 악보바다(Akbobada), 마음만은 피아니스트(Mapianist), 뮤직스코어, 정식 출판 악보 등 저작권 및 무단 복제·전송·재배포 금지가 명시된 악보를 일절 사용하지 않습니다.**
- 본 Git 저장소에는 소스 코드와 메타데이터 적재 스크립트만 포함되며, 악보 이미지·PDF 파일(`media/`)은 `.gitignore`를 통해 완전히 제외되어 저장소에 포함되지 않습니다.

### 2. 사용 권장 범위
본 애플리케이션의 악보 관리 기능은 다음과 같이 **적법한 이용 권한이 확보된 자료**에 한해 개인 연습·정리 목적으로 사용할 것을 전제로 합니다.
- 본인이 직접 채보·편곡한 악보, 연주 메모, 코드 진행표
- 저작권 보호기간이 만료된 퍼블릭 도메인(Public Domain) 악보
- 저작권자 또는 권리자로부터 온라인 보관·이용에 대한 명시적 허락을 받은 악보

### 3. 악보 열람 기능의 미승인 영리 활동 이용 금지
권리자(원저작자·편곡자·악보 출판사 등)의 명시적 사전 허락이나 적법한 라이선스 없이, 본 애플리케이션의 악보 열람·다운로드·연주 모드 기능을 아래의 **영리 또는 이에 준하는 수익화 활동**에 이용하는 것을 엄격히 금지합니다.
- **유료 멤버십·구독·후원 대가 제공:** 채널 유료 멤버십, 정기 구독, 후원(도네이션·치즈·슈퍼챗 등) 또는 유료 커뮤니티 가입의 대가로 악보 열람 권한(`UserProfile.is_sheet_approved`)을 부여·판매·대여하는 행위
- **유료 교육·레슨 교재 배포:** 학원, 개인 레슨, 온라인 강의, 클래스 등에서 권리자 허락 없는 악보를 수강생 배포용 교재로 업로드·공유하는 행위
- **영리 방송·공연·행사 무단 이용:** 영리 목적의 라이브 방송, 녹화·VOD 콘텐츠, 공연·행사에서 타인의 저작물 악보를 서버를 통해 공유·재배포하거나 방송 화면에 무단 송출하는 행위
- **수익화 장치 결합:** 광고 수익, 유료 접근 제어(Paywall), 제휴 마케팅 등을 결합하여 악보 열람·다운로드 기능 자체를 수익 창출 수단으로 운영하는 행위
- **2차적 저작물 무단 영리 배포:** 원저작자의 허락 없이 직접 채보·편곡한 2차적 저작물 악보를 유료로 배포·판매하거나 영리 목적으로 공유하는 행위

### 4. 적발 시 법적 리스크 및 관련 법령 조항 (대한민국 저작권법 기준)
미승인 영리 이용 및 저작권 침해가 적발될 경우, 대한민국 「저작권법」 및 관련 법령에 따라 아래와 같은 **형사 처벌 및 민사상 손해배상 책임**을 질 수 있습니다. 특히 **영리 목적의 침해는 피해자 고소 없이도 수사·기소가 가능한 비친고죄**에 해당하며, 고의 침해 시 법정손해배상 한도가 크게 상향됩니다.

| 관련 법령 조항 | 핵심 내용 및 위반 시 법적 리스크 |
| --- | --- |
| **저작권법 제16조·제17조·제18조·제20조·제22조** | 권리자 허락 없는 업로드·공유·전송·변형 시 **복제권·공연권·공중송신권(전송권)·배포권·2차적저작물작성권** 침해에 해당 |
| **저작권법 제30조 (사적이용을 위한 복제)** | 영리 목적 이용이거나 제3자가 온라인으로 열람·다운로드할 수 있도록 제공되는 경우 **사적이용 면책 규정이 적용되지 않음** |
| **저작권법 제136조 제1항 (권리의 침해죄)** | 저작재산권을 침해한 경우 **5년 이하의 징역 또는 5천만 원 이하의 벌금**(병과 가능)에 처해질 수 있음 |
| **저작권법 제140조 제1호 (비친고죄 특례)** | **영리를 목적으로 하거나 상습적으로** 권리를 침해한 경우 **저작권자의 고소 없이도(합의 여부와 무관하게) 수사 및 기소 가능** |
| **저작권법 제141조 (양벌규정)** | 학원·법인·개인사업자의 업무와 관련해 위반 행위가 발생한 경우, 행위자뿐 아니라 **법인 또는 사업주에게도 벌금형** 부과 가능 |
| **저작권법 제123조·제125조·제125조의2 (민사 구제 및 법정손해배상)** | 침해 정지·물건 폐기 청구 및 실손해 배상, 또는 등록 저작물당 **1천만 원 이하**(영리 목적의 **고의 침해 시 저작물당 5천만 원 이하**)의 법정손해배상 청구 가능 |
| **유료 악보 플랫폼 이용약관 및 「부정경쟁방지 및 영업비밀보호에 관한 법률」** | 유료 악보 플랫폼 계정 영구 정지·계약 위반에 따른 손해배상 청구 및 타인의 성과 무단 도용에 따른 금지청구·손해배상 리스크 발생 가능 |

1. **승인제 접근 통제의 법적 한계 (복제권·전송권 리스크)**
   - 본 시스템의 `UserProfile.is_sheet_approved` 승인제 열람 제한, `/media/` 직접 서빙 차단 및 `/sheets/<id>/file/` `404` 은닉은 **기술적 보호 조치**일 뿐, 저작권법상의 법적 면책을 보장하지 않습니다.
   - 구매·소유 중인 악보라 하더라도 제3자(지인, 합주원, 시청자, 수강생 등)에게 온라인 서버를 통해 열람·다운로드할 수 있도록 제공하는 행위는 **저작권법상 복제권 및 공중송신권(전송권) 침해** 소지가 있습니다.
2. **유료 악보 플랫폼 이용약관 위반 리스크**
   - 악보바다 등 유료 악보 플랫폼은 일반적으로 구매자 1인의 사적 이용만 허용하며, 파일의 외부 서버 업로드·공유·재배포를 약관으로 금지합니다. 이를 위반할 경우 계약상·민사상·형사상 책임이 발생할 수 있습니다.
3. **방송·외부 송출 및 외부 AI API 전송 주의**
   - 라이브 방송이나 녹화 영상 화면에 저작권 있는 악보가 노출되지 않도록 주의해 주세요.
   - Gemini AI 악보 스캔 기능은 PDF/이미지 1페이지를 외부 AI API 서버로 전송하므로, 타인의 저작물 악보를 업로드·스캔할 경우 추가적인 복제·전송 및 서비스 약관 위반 리스크가 발생할 수 있습니다.

### 5. 책임의 귀속 및 면책
- 본 프로젝트의 **MIT 라이선스**([LICENSE](LICENSE))는 **애플리케이션 소스 코드에만 적용**되며, 사용자가 별도로 업로드·보관·공유하는 제3자 악보·이미지·파일에 대한 이용 권한을 부여하지 않습니다.
- 본 소프트웨어를 설치·배포·운영하는 사용자(운영자)가 업로드하거나 열람 권한을 부여하는 모든 자료의 저작권 적법성 확인 및 **미승인 영리 이용으로 발생하는 일체의 민·형사·행정상 법적 책임은 전적으로 운영자(및 실제 위반 행위자) 본인에게 있습니다.**
- 본 문서는 일반적인 정보 제공 목적이며 법률 자문이 아닙니다. 실제 공유·합주·방송·영리 활용 시에는 반드시 관련 저작권법, 한국음악저작권협회(KOMCA) 및 각 권리자·플랫폼의 이용약관을 확인하거나 법률 전문가의 자문을 받으시기 바랍니다.

---

## 11. 오픈소스 및 라이선스 (Open Source)

- **오픈소스 소프트웨어:** 본 저장소는 **MIT 라이선스**([LICENSE](LICENSE)) 하에 공개된 **오픈소스(Open Source)** 프로젝트입니다. 누구나 자유롭게 저장소를 클론(Clone)하거나 포크(Fork)하여 개인 연주·합주·라이브 방송 환경에 맞게 수정·확장·자체 호스팅할 수 있습니다.
- **기여 안내 (Contributing):** 버그 리포트, 기능 제안, Pull Request(PR) 기여를 환영합니다. PR이나 포크 시에는 개인 데이터베이스(`db.sqlite3`), 비밀 키가 포함된 `.env` 파일, 저작권이 있는 악보 파일(`media/`)이 절대 커밋되지 않도록 주의해 주세요.
- **무보증 고지 (No Warranty):** 본 소프트웨어는 **"있는 그대로(AS IS)"** 제공되며, 상품성이나 특정 목적 적합성에 대한 명시적·묵시적 보증 없이 배포됩니다.
- **서드파티 구성요소:** 프로젝트에서 사용하는 Django, PDF.js, Pillow, `pypdf`, `python-dotenv`, Google GenAI SDK 및 웹 폰트(Google Fonts, Pretendard)는 각 프로젝트의 오픈소스 라이선스를 따릅니다.
