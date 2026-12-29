# Piano/Band Playlist — PythonAnywhere 무료 호스팅 배포 가이드

이 문서는 **Piano/Band Playlist (`django_project`)**를 PythonAnywhere 무료 플랜(`https://내아이디.pythonanywhere.com`)에 배포하기 위한 단계별 매뉴얼입니다.

> 아래 명령어와 경로에서 `내아이디`는 본인의 PythonAnywhere 계정 아이디로, `내레포이름`은 GitHub 저장소 이름으로 바꿔 입력해 주세요.

---

## 1단계. 로컬 프로젝트를 GitHub에 푸시하기

GitHub에 새 빈 저장소(Repository)를 하나 생성한 뒤, 로컬 프로젝트 폴더(`c:\Users\playdata2\work5`)에서 아래 명령어를 실행합니다.

```powershell
# 1. Git 저장소 초기화 (이미 초기화된 경우 생략)
git init

# 2. 모든 추적 대상 파일 스테이징 (.gitignore에 의해 db.sqlite3, staticfiles/, media/ 등은 자동 제외됨)
git add .

# 3. 커밋 생성
git commit -m "Initial commit: Piano/Band Playlist Django app"

# 4. 기본 브랜치를 main으로 설정하고 GitHub 원격 저장소 연결
git branch -M main
git remote add origin https://github.com/내깃허브아이디/내레포이름.git

# 5. GitHub로 푸시
git push -u origin main
```

---

## 2단계. PythonAnywhere Bash 콘솔에서 코드 복제 및 가상환경 구성

1. [PythonAnywhere](https://www.pythonanywhere.com/)에 로그인합니다.
2. 상단 메뉴 **Consoles** → **Bash**를 클릭해 새 Bash 콘솔을 엽니다.
3. 아래 명령어를 순서대로 실행합니다.

```bash
# 1. GitHub 저장소 클론
git clone https://github.com/내깃허브아이디/내레포이름.git
cd 내레포이름

# 2. Python 3.11 가상환경 생성 및 활성화
# (PythonAnywhere 시스템 이미지에 따라 python3.11 경로가 /usr/local/bin/python3.11일 수 있으므로 built-in venv 사용 권장)
python3.11 -m venv ~/.virtualenvs/playlist-env
source ~/.virtualenvs/playlist-env/bin/activate

# 3. 필수 패키지 설치
pip install --upgrade pip
pip install -r requirements.txt
```

> 참고: 나중에 새 Bash 콘솔을 열었을 때 가상환경을 다시 활성화하려면 `source ~/.virtualenvs/playlist-env/bin/activate` (또는 `workon playlist-env`)를 입력하면 됩니다.

---

## 3단계. 데이터베이스 마이그레이션, 샘플 2곡 적재, 관리자 생성, 정적 파일 수집

같은 Bash 콘솔(`playlist-env` 가상환경이 활성화된 상태, 프로젝트 폴더 안)에서 아래 명령어를 순서대로 실행합니다.

```bash
# 1. 데이터베이스 테이블 생성 (SQLite)
python manage.py migrate

# 2. (선택 사항) 샘플 2곡 플레이리스트 데이터 적재 (중복 방지 지원, 빈 목록으로 시작하려면 생략 가능)
python manage.py seed_songs

# 3. 관리자(/admin/) 계정 생성 (아이디, 이메일, 비밀번호 입력)
python manage.py createsuperuser

# 4. 정적 파일(CSS/JS/Admin)을 staticfiles/ 폴더로 수집
python manage.py collectstatic --noinput

# 5. 악보 업로드용 media 폴더 미리 생성
mkdir -p media

# 6. 설정 점검
python manage.py check
```

---

## 4단계. PythonAnywhere **Web 탭** 설정

상단 메뉴 **Web** 탭으로 이동한 뒤 **Add a new web app** 버튼을 클릭합니다.
- 도메인 확인 (`내아이디.pythonanywhere.com`) → **Next**
- 프레임워크 선택 화면에서 **Manual configuration** 선택 (Django 자동 생성이 아니라 기존 코드를 연결) → **Python 3.11** 선택 → **Next**

웹 앱이 생성되면 **Web 탭** 화면에서 아래 3곳을 설정합니다.

### 4-1. Code & Virtualenv 경로 설정
- **Source code:**
  ```text
  /home/내아이디/내레포이름
  ```
- **Working directory:**
  ```text
  /home/내아이디/내레포이름
  ```
- **Virtualenv:**
  ```text
  /home/내아이디/.virtualenvs/playlist-env
  ```

### 4-2. WSGI configuration file 수정
**Code** 섹션의 **WSGI configuration file** 링크(예: `/var/www/내아이디_pythonanywhere_com_wsgi.py`)를 클릭해 기존 내용을 모두 지우고 아래 코드로 교체한 뒤 **Save** 합니다.

```python
import os
import sys

# 프로젝트 루트 경로 등록 (manage.py가 위치한 폴더)
path = '/home/내아이디/내레포이름'
if path not in sys.path:
    sys.path.insert(0, path)

# Django 설정 모듈 및 배포 환경 변수 지정
os.environ['DJANGO_SETTINGS_MODULE'] = 'django_project.settings'
os.environ['DJANGO_DEBUG'] = 'False'
os.environ['DJANGO_ALLOWED_HOSTS'] = '내아이디.pythonanywhere.com'
os.environ['DJANGO_SECRET_KEY'] = '여기에-새로-생성한-긴-랜덤-시크릿-키-입력'
os.environ['DJANGO_ADMIN_URL'] = '나만의-숨긴-관리자-경로/'

from django.core.wsgi import get_wsgi_application
application = get_wsgi_application()
```

### 4-3. Static files 매핑 (1줄만 추가 — `/media/`는 절대 추가하지 말 것!)
**Web 탭**을 아래로 내려 **Static files** 섹션에 아래 **1줄만** 추가합니다.

| URL | Directory |
| --- | --- |
| `/static/` | `/home/내아이디/내레포이름/staticfiles` |

> **보안 중요:** 악보 파일은 승인된 사용자 전용 스트리밍 엔드포인트(`/sheets/<sheet_id>/file/`)로만 제공됩니다. `/media/` 매핑을 등록하면 미승인 사용자가 파일 URL로 우회 접근할 수 있으므로 **반드시 `/media/` 매핑을 제거**해 주세요.

---

## 5단계. Reload 및 서비스 접속 확인

1. **Web 탭** 상단의 초록색 **Reload `내아이디.pythonanywhere.com`** 버튼을 클릭합니다.
2. 아래 URL로 접속해 정상 동작을 확인합니다.
   - **메인 플레이리스트:** `https://내아이디.pythonanywhere.com/`
     - `seed_songs`를 실행한 경우 상단 통계 바에 `전체 곡 수 2` 표시 확인 (생략한 경우 `0`)
     - 검색, 필터 칩, 셋리스트 별표 토글 동작 확인
   - **곡 상세 및 악보 업로드 테스트:** `https://내아이디.pythonanywhere.com/song/1/`
     - PDF 또는 이미지 악보 업로드 후 인라인 뷰어·라이트박스·연주 모드 정상 출력 확인
   - **관리자 페이지:** `https://내아이디.pythonanywhere.com/나만의-숨긴-관리자-경로/`
     - 보안을 위해 기본 `/admin/` 경로는 비활성화되어 있습니다(404). WSGI 파일에 지정한 `DJANGO_ADMIN_URL` 경로로 접속해 3단계에서 만든 관리자 계정으로 로그인합니다.

> **오류 발생 시 확인:** Web 탭의 **Log files → Error log**를 클릭하면 실시간 파이썬/Django 에러 원인을 바로 확인할 수 있습니다.

---

## 보안 설정 적용 방법 (필수 체크리스트)

운영 배포 시 아래 3가지를 반드시 적용해 주세요. (`DEBUG=False`일 때 HTTPS/보안 쿠키/헤더 옵션이 `settings.py`에서 자동 활성화됩니다.)

### 1. 새 `SECRET_KEY` 생성하기
PythonAnywhere Bash 콘솔(`playlist-env` 활성화 상태)에서 아래 한 줄 명령어를 실행해 출력된 문자열을 복사합니다.

```bash
python -c "from django.core.management.utils import get_random_secret_key; print(get_random_secret_key())"
```

### 2. WSGI 파일 상단에 환경 변수 등록
**Web 탭 → Code → WSGI configuration file**을 열고, `get_wsgi_application()` 호출 **이전(상단)**에 아래 4개 환경 변수를 설정한 뒤 저장합니다. (전체 예시는 위 4-2절 참고, 템플릿은 루트의 `.env.example` 참고)

```python
os.environ['DJANGO_DEBUG'] = 'False'
os.environ['DJANGO_SECRET_KEY'] = '1번에서-복사한-시크릿-키'
os.environ['DJANGO_ALLOWED_HOSTS'] = '내아이디.pythonanywhere.com'
os.environ['DJANGO_ADMIN_URL'] = '나만의-숨긴-관리자-경로/'  # 끝에 슬래시 / 포함 권장
os.environ['STREAM_API_KEY'] = '긴-랜덤-방송용-API-키'  # 외부 봇/스크립트 X-API-Key 인증용
```

- `DJANGO_DEBUG = 'False'`로 설정하면 `SESSION_COOKIE_SECURE`, `CSRF_COOKIE_SECURE`, `SESSION_COOKIE_HTTPONLY`, `SECURE_CONTENT_TYPE_NOSNIFF`, `SECURE_BROWSER_XSS_FILTER`, `SECURE_SSL_REDIRECT`, `SECURE_PROXY_SSL_HEADER`, HSTS 옵션이 자동 적용됩니다.
- PDF 악보 인라인 임베드 뷰어가 정상 동작하도록 `X_FRAME_OPTIONS = 'SAMEORIGIN'`은 유지됩니다.
- 기존 `/admin/` 경로는 자동 차단(404)되어 봇의 무차별 대입 공격을 줄여 줍니다.

### 3. PythonAnywhere Web 탭에서 `Force HTTPS` 활성화
1. **Web 탭**을 아래로 내려 **Security** 섹션을 찾습니다.
2. **Force HTTPS** 토글 스위치를 **Enabled(켜짐)**로 변경합니다.
3. 페이지 상단의 초록색 **Reload `내아이디.pythonanywhere.com`** 버튼을 클릭해 설정을 반영합니다.

---

## Gemini AI 악보 스캔 기능 배포 설정

악보 PDF/이미지 1페이지에서 BPM·키를 자동 추출하는 기능을 온라인 서버에서 사용하려면 아래 설정을 추가로 진행합니다.

### 1. 패키지 설치 및 마이그레이션 적용
PythonAnywhere Bash 콘솔(`playlist-env` 활성화 상태)에서 실행합니다.

```bash
cd ~/내레포이름
source ~/.virtualenvs/playlist-env/bin/activate
pip install -r requirements.txt
python manage.py migrate
python manage.py collectstatic --noinput
```

> 초경량 순수 파이썬 라이브러리인 **`pypdf`**로 PDF 1페이지만 메모리에서 추출해 Gemini에 직접 전달하므로, PythonAnywhere 무료(512MB) 디스크 용량에서도 가볍게 설치·동작하며 `poppler` 같은 외부 프로그램이 필요 없습니다.

### 2. Gemini API 키 등록 (택 1)
- **방법 A: 프로젝트 루트에 `.env` 파일 생성 (권장 — `settings.py`가 `load_dotenv`로 자동 로드)**
  ```bash
  cat << 'EOF' > ~/내레포이름/.env
  gemini-api-key=여기에_본인_API_키_입력
  # GEMINI_MODEL=gemini-helium
  EOF
  chmod 600 ~/내레포이름/.env
  ```
- **방법 B: WSGI 파일에 직접 등록**
  ```python
  os.environ['gemini-api-key'] = '여기에_본인_API_키_입력'
  # os.environ['GEMINI_MODEL'] = 'gemini-helium'
  ```

설정 후 **Web 탭 → Reload** 버튼을 클릭해 반영합니다. (무료/API 비용 보호를 위해 곡당 1회만 스캔할 수 있으며, 악보를 교체해 재스캔이 필요한 경우 숨겨진 관리자 페이지의 곡 목록에서 `AI 스캔 완료 여부` 체크를 해제하면 됩니다.)

---

## 부록: 추후 코드를 수정해 재배포할 때

로컬에서 수정 후 GitHub에 `git push` 했다면, PythonAnywhere Bash 콘솔에서 아래 명령만 실행한 뒤 Web 탭에서 **Reload** 버튼을 누르면 됩니다.

```bash
cd ~/내레포이름
workon playlist-env
git pull origin main
pip install -r requirements.txt
python manage.py migrate
python manage.py collectstatic --noinput
```
