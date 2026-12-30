# 작업 순서와 규칙

`main`에 직접 푸시하지 않습니다. 모든 작업은 **이슈 → 브랜치 → PR → 리뷰 → 머지** 순서로 진행합니다.

## 작업 순서

아래는 #7 작업의 예시입니다.

**1. 최신 `main`에서 브랜치 만들기**

```bash
git switch main
git pull
uv sync
git switch -c feat/7-parser-compare
```

**2. 작업하고 커밋하기**

```bash
git status
git add 파일경로
git commit -m "feat: 08번 공고 표 추출 비교 (#7)"
```

`git add .`은 필요 없는 파일까지 올릴 수 있으니 파일을 직접 지정합니다.

**3. 코드 검사하기**

```bash
uv run ruff check --fix .
uv run ruff format .
```

바뀐 파일이 있으면 다시 커밋합니다.

**4. 푸시하고 PR 만들기**

```bash
git push -u origin feat/7-parser-compare
```

GitHub 저장소에 나타나는 **Compare & pull request** 버튼을 누릅니다. 본문에는 다음을 적습니다.

- 무엇을 왜 바꿨는지
- 어떻게 확인했는지
- 이 PR로 이슈가 끝나면 `Closes #번호`, 일부만 했다면 `Refs #번호`

**5. 리뷰 후 머지하기**

팀원 1명이 승인하면 작성자가 머지합니다. 끝나면 `git switch main`과 `git pull`로 돌아옵니다.

## 이름 규칙

| 종류 | 용도 | 브랜치 예시 |
|---|---|---|
| `feat` | 기능 추가 | `feat/7-parser-compare` |
| `fix` | 오류 수정 | `fix/12-merged-cell` |
| `data` | 데이터 추가, 수정 | `data/10-lh-tables` |
| `docs` | 문서 | `docs/8-project-setup` |

### 커밋에 이슈 번호 연결하기

모든 커밋은 `종류: 한글 설명 (#이슈번호)`로 씁니다. 푸시하면 GitHub가 `#번호`를 이슈 링크로 바꾸고, 해당 이슈에도 커밋 기록을 남깁니다.

```text
feat: 08번 공고 표 추출 비교 (#7)
```

- 이슈가 없으면 커밋하기 전에 먼저 만듭니다.
- 번호는 PR이 아니라 이슈 번호를 씁니다.
- 한 브랜치에서 여러 이슈를 다루면 커밋마다 해당하는 이슈 번호를 씁니다. 한 커밋이 여러 이슈에 걸치면 `(#12, #13)`으로 씁니다.
- 이슈를 닫는 `Closes #번호`는 커밋이 아니라 PR 본문에 씁니다.
- 번호를 빠뜨렸다면 푸시하기 전에 `git commit --amend`로 마지막 커밋 메시지를 고칩니다.

## 코드 규칙

- 함께 쓰는 코드는 `src/`에, 개인 실험은 `notebooks/`에 둡니다.
- 노트북 이름은 `아이디_공고번호_내용.ipynb`로 짓습니다.
- 노트북은 커밋 전에 출력을 지웁니다.

  ```bash
  uv run jupyter nbconvert --clear-output --inplace notebooks/파일.ipynb
  ```

- Mac과 Windows에서 모두 동작하도록 경로는 `pathlib`으로 만들고, 텍스트 파일은 `encoding="utf-8"`로 엽니다.

  ```python
  from pathlib import Path

  path = Path("data") / "metadata.jsonl"
  text = path.read_text(encoding="utf-8")
  ```

- API 키는 `.env`에만 적고 커밋하지 않습니다.

## 어디에 기록할까

| 내용 | 위치 |
|---|---|
| 할 일, 논의, 진행 상황 | GitHub 이슈 |
| 확정된 형식과 규칙 | `docs/` |
| 무엇을 왜 골랐는지 | `docs/decisions/` |
