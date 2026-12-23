# GG-MCP-Servers

[English](README.md) | 한국어

> 이 문서는 영어 README를 한국어로 옮긴 문서입니다. 내용이 다르면 [영어 README](README.md)를 기준으로 합니다.

GG-MCP-Servers는 개인용 MCP 서버와 공통 모듈을 모아 둔 저장소입니다.

각 서버는 직접 발급받은 API 키로 실행합니다.

## 목차

- [구성](#구성)
- [설치 및 실행](#설치-및-실행)
- [MCP 클라이언트 연결](#mcp-클라이언트-연결)
- [인증 모듈](#인증-모듈)
- [점검](#점검)
- [서버 추가하기](#서버-추가하기)
- [라이선스](#라이선스)

## 구성

### 동작 방식

```mermaid
flowchart LR
    C["MCP 클라이언트<br/>(AI 앱)"] -->|"HTTP + 인증"| S
    subgraph REPO["GG-MCP-Servers"]
        A["localauth<br/>공통 인증 모듈"]
        S["MCP 서버<br/>stocks · lostark"]
        A -.-> S
    end
    S --> API["외부 API<br/>KIS · 로스트아크"]
```

### MCP 서버

현재 포함된 MCP 서버는 다음과 같습니다.

| 경로 | 설명 |
| --- | --- |
| [`servers/stocks/`](servers/stocks/) | 한국투자증권(KIS) Open API 기반 국내·해외 주식 시장 데이터 조회 |
| [`servers/lostark/`](servers/lostark/) | 로스트아크 Open API 기반 게임 데이터 조회 |

### 공통 구성 요소

| 경로 | 역할 |
| --- | --- |
| [`packages/localauth/`](packages/localauth/) | 외부 ID 제공자(IdP) 없이 고정 Bearer 토큰과 패스프레이즈 기반 OAuth 2.1을 지원하는 FastMCP용 인증 모듈 |
| [`packages/mcp-common/`](packages/mcp-common/) | 이 저장소의 서버에서 공통으로 사용하는 설정, 인증(`localauth`), 로그 마스킹, `/healthz`, 서버 실행 코드 |
| [`scripts/`](scripts/) | 서버 생성 스크립트(`add_server.py`)와 실행 중인 서버의 연결 점검 스크립트(`check_public.py`) |
| [`tests/`](tests/) | 전체 점검 실행 스크립트(`run_all.py`)와 점검 항목 안내 |
| [`deploy/`](deploy/) | `launchd`·`systemd` 서비스 등록 템플릿과 설치 스크립트, push 전 점검용 Git `pre-push` 훅 |
| [`Dockerfile`](Dockerfile), [`docker/`](docker/) | 모든 서버를 포함하는 Docker 이미지의 빌드 설정과 사용 안내 |

## 설치 및 실행

Python 3.14 이상과 [uv](https://docs.astral.sh/uv/)가 필요합니다. 저장소 루트에서 다음 명령어로 uv 워크스페이스의 의존성을 설치합니다.

```bash
uv sync
```

### 환경 변수 설정

서버별로 `.env.example`을 복사한 뒤 API 키와 인증 토큰을 입력합니다. 다음은 `stocks`의 설정 예시입니다.

```bash
cp servers/stocks/.env.example servers/stocks/.env
chmod 600 servers/stocks/.env
```

| 서버 | 기본 포트 | 환경 변수 파일 |
| --- | --- | --- |
| `stocks` | `8000` | `servers/stocks/.env` |
| `lostark` | `8001` | `servers/lostark/.env` |

포트는 서버별로 다르게 설정해야 합니다.

예시 설정의 인증 방식은 고정 Bearer 토큰(`AUTH_MODE=bearer`)입니다. 다음 명령어로 32자 이상의 토큰을 생성하고 `MCP_BEARER_TOKEN`에 입력합니다.

```bash
python3 -c "import secrets; print(secrets.token_urlsafe(32))"
```

예시 설정의 로그 경로는 저장소 루트 기준 `logs/gg-mcp-<서버>.log`입니다. `LOG_FILE`을 비워 두면 터미널에만 출력합니다.

API 키 발급 방법과 세부 설정은 각 서버의 README와 `.env.example`을 참고해 주세요.

### 직접 실행

저장소 루트에서 사용할 서버를 실행합니다.

```bash
uv run gg-mcp-stocks
uv run gg-mcp-lostark
```

다음 명령어로 서버가 정상적으로 실행 중인지 확인합니다.

```bash
curl http://127.0.0.1:8000/healthz
```

응답으로 `{"status":"ok"}`가 나오면 서버가 정상적으로 실행 중입니다.

### 서비스로 실행

- **launchd / systemd:** `./deploy/install.sh stocks`로 서비스를 등록하면 로그인할 때 서버가 시작되고, 비정상 종료 시 다시 실행됩니다. 운영체제에 맞는 방식은 스크립트가 선택합니다. 로그 경로는 다음과 같습니다.
  - 서버 로그(예시 설정 기준): `logs/gg-mcp-<서버>.log` (저장소 루트 기준)
  - 서버가 시작되지 않거나 비정상 종료될 때: macOS는 `logs/gg-mcp-<서버>.launchd.log`, Linux는 `journalctl --user -u gg-mcp-<서버>`에서 오류를 확인합니다.

  등록을 해제하려면 `./deploy/install.sh --uninstall stocks`를 실행합니다.
- **Docker:** 모든 서버를 포함하는 이미지에서 서버별로 컨테이너를 실행합니다. 빌드 및 실행 방법은 [`docker/README.md`](docker/README.md)를 참고해 주세요.

## MCP 클라이언트 연결

MCP 클라이언트에서 HTTP 서버를 추가하고 다음 주소를 입력합니다.

| 서버 | 로컬 MCP 주소 |
| --- | --- |
| `stocks` | `http://127.0.0.1:8000/mcp` |
| `lostark` | `http://127.0.0.1:8001/mcp` |

고정 Bearer 토큰을 사용하는 경우 다음 요청 헤더를 설정합니다.

```http
Authorization: Bearer <token>
```

OAuth 방식(`AUTH_MODE=oauth` 또는 `both`)을 사용하려면 `.env`에 `MCP_PUBLIC_URL`도 설정합니다.

원격 MCP 클라이언트 연결 방법은 각 서비스의 공식 문서를 참고해 주세요.

- [Claude: 원격 MCP 커스텀 커넥터](https://support.claude.com/en/articles/11175166-get-started-with-custom-connectors-using-remote-mcp)
- [ChatGPT: 커스텀 MCP 서버 연결](https://developers.openai.com/api/docs/guides/custom-mcp-server)

## 인증 모듈

`localauth`는 이 저장소 외의 FastMCP 서버에서도 사용할 수 있습니다. 인증 방식과 사용 방법은 [`localauth` 문서](packages/localauth/README.ko.md)를 참고해 주세요.

## 점검

다음 명령어로 전체 점검을 실행할 수 있습니다. API 키나 네트워크 연결은 필요하지 않습니다.

```bash
uv run python tests/run_all.py
```

OAuth 인증 흐름, 인증 서버에 대한 공격, 서버 설정, 서버별 응답 처리를 검증합니다. 항목별 설명은 [`tests/README.md`](tests/README.md)를 참고해 주세요.

실행 중인 서버의 요청·응답은 [`scripts/check_public.py`](scripts/check_public.py)로 점검합니다. 접속 가능한 서버 주소와 설정이 필요합니다.

외부 보안 검토는 받지 않았습니다. 중요한 서비스에 적용하기 전에는 코드를 직접 검토하는 것이 좋습니다.

## 서버 추가하기

새 서버를 추가하려면 저장소 루트에서 다음 명령어를 실행합니다.

```bash
uv run python scripts/add_server.py <이름>
```

이름에는 영문 소문자, 숫자, 하이픈(`-`)만 사용할 수 있습니다.

필요에 따라 다음 옵션을 사용할 수 있습니다.

| 옵션 | 설명 |
| --- | --- |
| `--display-name` | 서버 표시 이름 지정 |
| `--description` | 서버 설명 지정 |
| `--port` | 포트 직접 지정 |
| `--dry-run` | 파일을 변경하지 않고 변경 사항 확인 |

스크립트는 `servers/<이름>/`에 서버 기본 구조(설정, 실행 코드, 예시 도구 `echo`, `.env.example`, README)를 생성합니다. 포트를 생략하면 기존 서버 다음 포트를 지정합니다. 저장소 루트의 `pyproject.toml`, `Dockerfile`, `.dockerignore`에도 새 서버를 등록합니다.

새 서버를 추가한 뒤에는 `uv sync`로 의존성을 설치합니다. 다음 항목은 직접 수정해야 합니다.

- 이 문서의 서버 목록과 포트 표에 새 서버를 추가합니다.
- 자격 증명 없이 실행할 수 있는 점검 스크립트가 있다면 `servers/<이름>/check_*.py`로 저장합니다. [`tests/run_all.py`](tests/run_all.py)와 CI가 자동으로 실행합니다.

## 라이선스

[MIT](LICENSE) 라이선스를 사용합니다.

AI와 함께 만들었습니다.
