# localauth

[English](README.md) | 한국어

> 이 문서는 영어 README를 한국어로 옮긴 문서입니다. 내용이 다르면 [영어 README](README.md)를 기준으로 합니다.

`localauth`는 외부 ID 제공자(IdP) 없이 FastMCP 서버에 인증을 적용할 수 있는 Python 패키지입니다. 고정 Bearer 토큰과 패스프레이즈 기반 OAuth 2.1을 지원합니다.

## 목차

- [인증 방식](#인증-방식)
- [설치](#설치)
- [사용 방법](#사용-방법)
- [OAuth 인증 흐름](#oauth-인증-흐름)
- [보안](#보안)
- [점검](#점검)

## 인증 방식

| 항목 | `StaticBearerVerifier` | `PassphraseOAuthProvider` |
| --- | --- | --- |
| 인증 방식 | 고정 Bearer 토큰 | OAuth 2.1, 패스프레이즈 |
| 토큰 유효 기간 | 직접 교체할 때까지 | 액세스 토큰 8시간, 리프레시 토큰 30일 (기본값) |
| 토큰 갱신 | 직접 교체 | 리프레시 토큰 사용 시 교체 |
| 사용 환경 | 요청 헤더를 설정할 수 있는 클라이언트 | OAuth 인증이 필요한 클라이언트 |

두 인증 방식을 함께 사용할 수도 있습니다.

## 설치

`localauth`는 PyPI에 게시하지 않았습니다. Git 저장소에서 직접 설치합니다.

```bash
uv add "localauth @ git+https://github.com/GiGong/gg-mcp-servers#subdirectory=packages/localauth"
pip install "localauth @ git+https://github.com/GiGong/gg-mcp-servers#subdirectory=packages/localauth"
```

특정 커밋으로 고정하려면 `#subdirectory` 앞에 `@<commit>`을 추가합니다.

## 사용 방법

### 고정 Bearer 토큰

`StaticBearerVerifier`에 사용할 토큰을 지정합니다. 토큰은 32자 이상이어야 합니다.

```python
import os

from fastmcp import FastMCP
from localauth import StaticBearerVerifier

auth = StaticBearerVerifier(token=os.environ["MCP_BEARER_TOKEN"])
mcp = FastMCP("your-server", auth=auth)
mcp.run(transport="http", host="127.0.0.1", port=8000, path="/mcp")
```

MCP 클라이언트에서 다음 요청 헤더를 설정합니다.

```http
Authorization: Bearer <token>
```

### 패스프레이즈 기반 OAuth

`PassphraseOAuthProvider`를 사용하면 외부 ID 제공자 없이 OAuth 2.1 인가 서버를 구성할 수 있습니다. 패스프레이즈(`passphrase`)와 서명 키(`signing_secret`)는 16자 이상이어야 합니다.

```python
import os
from pathlib import Path

from fastmcp import FastMCP
from localauth import PassphraseOAuthProvider

auth = PassphraseOAuthProvider(
    base_url="https://your-server.example.com",  # 클라이언트가 접근하는 서버의 기준 URL
    passphrase=os.environ["OAUTH_PASSPHRASE"],
    signing_secret=os.environ["OAUTH_SIGNING_SECRET"],
    store_path=Path("~/.cache/your-server/oauth.json").expanduser(),
    server_label="Your service",                 # 로그인 페이지에 표시
)

mcp = FastMCP("your-server", auth=auth)
mcp.run(transport="http", host="127.0.0.1", port=8000, path="/mcp")
```

`base_url`에는 클라이언트가 실제로 접근할 수 있는 서버의 기준 URL을 지정합니다.

### 두 인증 방식 함께 사용하기

`PassphraseOAuthProvider`의 `static_bearer_token`에 고정 토큰을 지정하면 OAuth 토큰과 고정 Bearer 토큰을 함께 사용할 수 있습니다.

## OAuth 인증 흐름

클라이언트가 동적 클라이언트 등록(DCR)을 수행한 뒤, 사용자가 브라우저에서 패스프레이즈를 입력합니다. 패스프레이즈가 일치하면 인가 코드를 발급하고, 클라이언트는 이를 토큰으로 교환해 MCP 서버에 요청합니다.

```mermaid
sequenceDiagram
    autonumber
    participant C as MCP 클라이언트
    participant B as 사용자 브라우저
    participant S as MCP 서버 (localauth)

    C->>S: POST /register (DCR)
    S-->>C: 클라이언트 등록
    C->>B: 인가 시작
    B->>S: GET /authorize (PKCE S256)
    S-->>B: 로그인 페이지로 이동 (/auth/login)
    B->>S: 패스프레이즈 입력
    S-->>B: 등록된 redirect_uri로 리디렉션 (인가 코드)
    B-->>C: 인가 코드 전달
    C->>S: POST /token (code + verifier)
    S-->>C: 액세스 토큰 + 리프레시 토큰
    C->>S: POST /mcp (Authorization: Bearer …)
```

## 보안

패스프레이즈 기반 OAuth에는 다음과 같은 보안 관련 동작을 적용합니다.

- 패스프레이즈 확인 후 인가 코드 발급
- 토큰 원문 대신 HMAC-SHA256 다이제스트 저장
- `hmac.compare_digest`를 사용한 패스프레이즈 비교
- 로그인 실패 시 단계별 응답 지연
- 로그인 시도의 순차 확인
- 로그인 화면에 요청 클라이언트와 승인 후 이동할 주소 표시
- PKCE S256 필수 적용 및 인가 코드 재사용 방지
- 리프레시 토큰 사용 시 교체
- 상태 파일의 원자적 교체 및 파일 권한 `0600` 설정

로그인에 실패하면 실패 횟수에 따라 응답을 지연합니다. 로그인에 성공하면 실패 횟수가 초기화됩니다.

| 실패 횟수 | 1회 | 2회 | 3회 | 4회 | 5회 | 6회 이상 |
| --- | --- | --- | --- | --- | --- | --- |
| 응답 지연 | 없음 | 1초 | 3초 | 10초 | 30초 | 60초 |

로그인 시도는 한 번에 하나씩 확인합니다. 요청을 동시에 보내도 지연을 건너뛸 수 없습니다. 대기열은 10건, 대기 시간은 60초까지이고, 넘으면 `429`를 돌려줍니다. 기다리다 연결을 끊은 요청은 확인하지 않고 건너뜁니다. 그래서 틀린 패스프레이즈가 계속 들어오는 동안에는 정상 로그인도 차례를 기다리거나 `429`를 받습니다. Bearer 토큰과 이미 발급된 토큰은 영향을 받지 않습니다.

로그인 화면의 클라이언트 이름은 클라이언트가 등록할 때 스스로 정한 값입니다. 승인 후 이동할 주소가 사용 중인 클라이언트의 주소인지 확인한 뒤 패스프레이즈를 입력합니다. 사용자 정보(`user@host`)가 들어간 리디렉션 주소는 등록 단계에서 거부합니다.

외부 보안 검토는 받지 않았습니다. 중요한 서비스에 적용하기 전에는 코드를 직접 검토하는 것이 좋습니다.

## 점검

GG-MCP-Servers 저장소 루트에서 다음 명령어로 OAuth 인증 흐름과 보안 관련 동작을 점검할 수 있습니다.

```bash
uv run python packages/localauth/tests/check_oauth.py
uv run python packages/localauth/tests/check_security.py
```
