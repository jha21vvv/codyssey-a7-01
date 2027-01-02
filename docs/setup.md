# 개발 환경 가이드

Windows는 **PowerShell**, Mac은 **터미널**에서 실행합니다. Python은 따로 설치하지 않아도 uv가 3.12를 준비합니다.

## 1. Git 설치

**Windows**

```powershell
winget install --id Git.Git -e
```

설치 후 PowerShell을 새로 열고, 긴 한글 파일 이름을 받을 수 있게 설정합니다.

```powershell
git config --global core.longpaths true
```

**Mac:** `git --version`을 실행하면 설치 여부를 확인할 수 있습니다. 없으면 설치 창이 나옵니다.

**공통:** 이름과 이메일을 설정합니다. GitHub 계정의 이메일을 써야 커밋이 내 기여로 표시됩니다.

```bash
git config --global user.name "GitHub 아이디"
git config --global user.email "GitHub 이메일"
```

## 2. uv 설치

**Windows**

```powershell
powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
```

**Mac**

```bash
curl -LsSf https://astral.sh/uv/install.sh | sh
```

터미널을 새로 열고 `uv --version`이 나오는지 확인합니다.

## 3. 프로젝트 받기

Windows에서는 `C:\dev`처럼 **짧은 영문 경로**에 받는 것을 권합니다. 한글 경로에서 오류가 나는 라이브러리가 있습니다.

```bash
git clone https://github.com/jha21vvv/codyssey-a7-01.git
cd codyssey-a7-01
uv sync
```

`uv sync`는 `.venv` 폴더를 만들고 같은 버전의 패키지를 설치합니다. Docling 때문에 용량이 커서 처음에는 오래 걸릴 수 있습니다.

## 4. 확인

```bash
uv run python -c "import pymupdf, pdfplumber, docling; print('OK')"
```

`OK`가 나오면 끝입니다. 다음은 [작업 순서](workflow.md)를 읽어 주세요.

## 자주 쓰는 명령어

| 할 일 | 명령어 |
|---|---|
| 주피터 실행 | `uv run jupyter lab` |
| 파이썬 파일 실행 | `uv run python 파일.py` |
| 패키지 추가 | `uv add 패키지명` |
| `main`을 받은 뒤 패키지 맞추기 | `uv sync` |

`pip install`은 쓰지 않습니다. 다른 팀원의 환경에 반영되지 않기 때문입니다.

VS Code를 쓴다면 Python 인터프리터와 노트북 커널로 이 프로젝트의 `.venv`를 선택합니다.

## 문제가 생기면

| 증상 | 해결 |
|---|---|
| `uv`를 찾을 수 없음 | 터미널을 모두 닫고 새로 열기 |
| `Filename too long` | 1번의 `core.longpaths` 설정 후 다시 clone |
| `UnicodeDecodeError: 'cp949'` | 파일을 열 때 `encoding="utf-8"` 추가 |
| Excel에서 CSV 한글이 깨짐 | VS Code로 열기 (Excel로 저장하지 않기) |
| `uv sync`가 `invalid peer certificate: UnknownIssuer`로 멈춤 | `uv sync --system-certs`로 실행 (PC에 등록된 인증서를 씁니다) |
| 맥에서 `doesn't have a … wheel for the current platform` | macOS를 Apple 칩은 14, Intel은 13 이상으로 올리기 |
| `ModuleNotFoundError` | `uv sync` 후 `uv run`으로 실행했는지 확인 |

해결되지 않으면 명령어와 오류 전체를 작업 중인 이슈에 댓글로 남겨 주세요.
