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

## 3단계. 데이터베이스 마이그레이션, 151곡 적재, 관리자 생성, 정적 파일 수집

같은 Bash 콘솔(`playlist-env` 가상환경이 활성화된 상태, 프로젝트 폴더 안)에서 아래 명령어를 순서대로 실행합니다.

```bash
# 1. 데이터베이스 테이블 생성 (SQLite)
python manage.py migrate

# 2. 초기 151곡 플레이리스트 데이터 적재 (중복 방지 지원)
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
# 보안을 위해 실제 운영 시 아래 시크릿 키를 충분히 긴 랜덤 문자열로 변경하는 것을 권장합니다.
# os.environ['DJANGO_SECRET_KEY'] = '여기에-긴-랜덤-시크릿-키-입력'

from django.core.wsgi import get_wsgi_application
application = get_wsgi_application()
```

### 4-3. Static files 매핑 (2줄 추가)
**Web 탭**을 아래로 내려 **Static files** 섹션에 아래 2줄을 그대로 추가합니다.

| URL | Directory |
| --- | --- |
| `/static/` | `/home/내아이디/내레포이름/staticfiles` |
| `/media/` | `/home/내아이디/내레포이름/media` |

> **중요:** `/media/` 매핑을 등록해야 업로드한 PDF 및 이미지 악보가 웹 페이지의 인라인 뷰어와 라이트박스에서 정상 표시됩니다.

---

## 5단계. Reload 및 서비스 접속 확인

1. **Web 탭** 상단의 초록색 **Reload `내아이디.pythonanywhere.com`** 버튼을 클릭합니다.
2. 아래 URL로 접속해 정상 동작을 확인합니다.
   - **메인 플레이리스트:** `https://내아이디.pythonanywhere.com/`
     - 상단 통계 바에 `전체 곡 수 151` 표시 확인
     - 검색, 필터 칩, 셋리스트 별표 토글 동작 확인
   - **곡 상세 및 악보 업로드 테스트:** `https://내아이디.pythonanywhere.com/song/1/`
     - PDF 또는 이미지 악보 업로드 후 인라인 뷰어·라이트박스·연주 모드 정상 출력 확인
   - **관리자 페이지:** `https://내아이디.pythonanywhere.com/admin/`
     - 3단계에서 만든 관리자 계정으로 로그인 확인

> **오류 발생 시 확인:** Web 탭의 **Log files → Error log**를 클릭하면 실시간 파이썬/Django 에러 원인을 바로 확인할 수 있습니다.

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
