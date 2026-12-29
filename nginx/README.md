# Nginx 운영 가이드

이 디렉터리는 인프라 프로젝트에서 사용하는 Nginx 리버스 프록시 구성을 관리합니다.

주요 역할은 다음과 같습니다.

- 도메인별 가상 호스트 라우팅
- HTTP -> HTTPS 리다이렉트
- Certbot HTTP-01 인증 경로 제공
- 백엔드 애플리케이션, Jenkins, MinIO 등으로 프록시 전달
- 로그 파일 생성 및 외부 보안/로그 수집 도구와의 연계

---

## 디렉터리 구조

```text
nginx/
├── .env.example                # 환경변수 예시
├── .gitignore                  # 런타임 파일 제외
├── conf.d/                    # 도메인별 서버 블록 설정
├── docker-compose-nginx.yml   # Nginx 컨테이너 실행 정의
├── entrypoint.sh              # 컨테이너 시작 시 실행되는 엔트리포인트
├── install-nginx.sh           # Nginx 실행 스크립트
├── nginx.conf                 # Nginx 전역 설정
├── nginx.Dockerfile           # Nginx 커스텀 이미지 빌드 파일
└── README.md                  # 이 문서
```

---

## 구성 개요

현재 Nginx는 다음 흐름으로 동작합니다.

1. 클라이언트 요청이 `80`, `443` 포트로 Nginx에 도착합니다.
2. `conf.d/*.conf` 의 도메인 설정에 따라 요청을 분기합니다.
3. 정적 리다이렉트는 Nginx가 직접 처리합니다.
4. 동적 요청은 내부 컨테이너 또는 사설망 백엔드 서버로 프록시합니다.
5. 로그는 `/var/log/nginx` 에 파일로 남기고, 일부는 컨테이너 stdout 으로도 노출합니다.

---

## 주요 파일 설명

### nginx.conf

Nginx 전역 설정 파일입니다.

주요 내용:

- worker 프로세스 수 자동 설정
- 공통 access log 포맷 정의
- `/var/log/nginx/access.log` 파일 기록
- gzip 압축 설정
- `conf.d/*.conf` 포함

### docker-compose-nginx.yml

Nginx 컨테이너 실행 정의 파일입니다.

주요 내용:

- `80`, `443` 포트 바인딩
- `nginx.conf`, `conf.d`, `logs` 디렉터리 마운트
- Certbot 인증서 디렉터리 공유
- Docker 로그 롤링 정책 설정

### nginx.Dockerfile

커스텀 Nginx 이미지를 빌드합니다.

주요 내용:

- `nginx:alpine` 기반
- 로그 파일 사전 생성
- 설정 파일 복사
- 커스텀 `entrypoint.sh` 실행

### entrypoint.sh

컨테이너 시작 시 실행되는 스크립트입니다.

주요 역할:

- Nginx 실행
- `access.log` 를 `tail -F` 로 stdout 에 연결
- 종료 시 Nginx/tail 프로세스 정리

이 구조는 다음 도구와 함께 운영하기 좋습니다.

- Docker 로그 드라이버
- Filebeat
- Fail2Ban
- logrotate

---

## 가상 호스트 정책

`conf.d` 아래 각 파일은 하나 이상의 도메인 서버 블록을 포함합니다.

현재 공통 패턴은 다음과 같습니다.

### 1. HTTP -> HTTPS 강제 전환

대부분의 도메인은 `listen 80` 서버 블록에서 HTTPS 주소로 리다이렉트합니다.

예시:

```nginx
location / {
    return 301 https://example.com$request_uri;
}
```

### 2. ACME 챌린지 경로 유지

Let's Encrypt 인증서 갱신을 위해 아래 경로를 예외 처리합니다.

```nginx
location /.well-known/acme-challenge/ {
    root /var/www/certbot;
}
```

### 3. 정규 도메인으로 통일

`www` 또는 non-`www` 중 하나를 기준 도메인으로 정하고, 나머지는 301 리다이렉트로 정리합니다.

### 4. 백엔드 프록시

동적 요청은 아래 대상 중 하나로 전달됩니다.

- Docker 네트워크 내부 컨테이너
- 같은 서버의 다른 서비스
- 사설 IP 기반 백엔드 서버

---

## 현재 설정 파일 설명

### conf.d/jamjamnow.conf

- 정적 파일은 MinIO에서 제공
- `/api` 는 `jamjamnow-backend:8080` 으로 프록시
- `index.html` 캐시 비활성화

### conf.d/jenkins.conf

- Jenkins API/Webhook 도메인과 콘솔 도메인 분리
- WebSocket 연결 지원
- 장시간 응답을 고려한 timeout 설정 포함

### conf.d/minio.conf

- MinIO API와 MinIO Console 도메인 분리
- 브라우저 기반 접근을 위한 CORS 헤더 포함
- Console 접속 시 WebSocket 업그레이드 지원
- `^~ /commerce-foundry-dev/`(#77): 어드민의 서명된 PUT 직접 업로드용. 본문 110m · 요청 버퍼링 끔, CORS 는
  `00-commerce-foundry.conf` 의 `$cf_media_cors_origin` 에 있는 origin 에만 `GET, HEAD, PUT` 을 답합니다.
  MinIO(RELEASE.2025-06)가 버킷 CORS 를 지원하지 않아 nginx 가 대신 답합니다. 운영 버킷을 열 때 같은 위치와 origin 을 더합니다.

### conf.d/kafka-ui.conf

- `kafka-ui.8llow8llowme.com` 을 ollama-01의 Kafka UI(`192.168.0.10:18080`)로 프록시
- 토픽 메시지 실시간 조회(SSE/WebSocket) 지원
- nginx basic auth를 두지 않습니다. 인증은 **Kafka UI 자체 로그인 폼**(`AUTH_TYPE=LOGIN_FORM`)이
  담당하며, 계정은 `kafka/.env` 의 `KAFKA_UI_AUTH_USERNAME` / `KAFKA_UI_AUTH_PASSWORD` 로 설정합니다.
  값이 비면 `install-kafka.sh` 가 기동을 막습니다.

Kafka UI는 호스트 포트(`18080`)로도 열려 있어 nginx basic auth로는 그 경로를 막을 수 없습니다.
애플리케이션 계층 인증이 두 경로를 모두 덮으므로 그쪽을 방어선으로 씁니다. 접근 범위까지 좁히려면
conf 안의 `allow 192.168.0.0/24; deny all;` 주석을 함께 풀면 됩니다.

---

## 실행 방법

실행 전 `.env`를 준비합니다.

```bash
cd nginx
cp .env.example .env
```

필수 값:

| 변수 | 설명 | 예시 |
| --- | --- | --- |
| `TZ` | 컨테이너 타임존 | `Asia/Seoul` |

### 스크립트 실행

```bash
cd nginx
sh install-nginx.sh
```

### 직접 실행

```bash
cd nginx
docker compose --env-file .env -f docker-compose-nginx.yml up -d --build
```

### 상태 확인

```bash
docker compose --env-file .env -f docker-compose-nginx.yml ps
docker logs -f nginx
```

### 설정 반영

설정 파일만 변경한 경우에는 컨테이너를 재시작하거나 reload 할 수 있습니다.

```bash
docker exec nginx nginx -t
docker exec nginx nginx -s reload
```

이미지 변경이 포함되면 재빌드가 필요합니다.

```bash
docker compose --env-file .env -f docker-compose-nginx.yml up -d --build
```

---

## 신규 SSL 도메인 추가 절차

인증서가 아직 없는 도메인은 HTTPS 설정을 바로 추가하면 Nginx가 인증서 파일을 찾지 못해 reload에 실패할 수 있습니다.

먼저 HTTP-only bootstrap 설정을 생성해 Let's Encrypt HTTP-01 challenge가 통과할 수 있게 합니다.

non-www 단일 도메인:

```bash
cd ~/infra/nginx
sh create-ssl-bootstrap-conf.sh grafana.8llow8llowme.com non-www grafana
docker exec nginx nginx -t
docker exec nginx nginx -s reload

cd ~/infra/certbot
./init-cert-non-www.sh grafana.8llow8llowme.com
```

www 포함 도메인:

```bash
cd ~/infra/nginx
sh create-ssl-bootstrap-conf.sh example.com with-www example
docker exec nginx nginx -t
docker exec nginx nginx -s reload

cd ~/infra/certbot
./init-cert-with-www.sh example.com
```

인증서 발급 후에는 `conf.d/*.bootstrap.conf`를 제거하거나 실제 HTTPS conf로 교체하고 Nginx를 reload합니다.

```bash
docker exec nginx nginx -t
docker exec nginx nginx -s reload
```

Grafana처럼 서비스별 HTTPS 템플릿이 있는 경우:

```bash
cp templates/services/grafana.ssl.conf.template conf.d/grafana.conf
docker exec nginx nginx -t
docker exec nginx nginx -s reload
```

---

## 로그 운영

로그는 두 방향으로 사용됩니다.

### 파일 로그

경로:

- `/var/log/nginx/access.log`
- `/var/log/nginx/error.log`

용도:

- 운영 점검
- Fail2Ban 분석
- logrotate 관리
- Filebeat 수집

### 프로젝트별 JSON 접근 로그 (#35)

프로젝트 도메인은 공용 `access.log`(`main`) 와 별도로 **`<project>_<site>[_dev]_access.json.log`** 를 `loki_json` 포맷으로 남깁니다. `site`는 `api`, `web`, `admin`, `storefront`입니다. 이 형식으로 확인한 파일은 `_dev`가 있으면 dev, 없으면 prod입니다.

| 파일 | 도메인 |
| --- | --- |
| `hondigagae_api_access.json.log` / `hondigagae_api_dev_access.json.log` | `api.` / `api-dev.hondigagae.com` |
| `hondigagae_web_access.json.log` / `hondigagae_web_dev_access.json.log` | `www.` / `dev.hondigagae.com` |
| `bosspickseoul_api_dev_access.json.log` | `api-dev.bosspickseoul.com` (#35 전 이름 `bosspickseoul_dev_access.log`) |
| `bosspickseoul_web_access.json.log` / `bosspickseoul_web_dev_access.json.log` | `bosspickseoul.com` / `dev.bosspickseoul.com` |

- 필드: `time`(ISO8601) · `server_name` · `scheme` · `remote_addr` · `xff` · `cf_ip` · `method` · `path`(`$uri`) · `protocol` · `status` · `bytes` · `request_time` · `upstream_addr` · `upstream_status` · `upstream_response_time` · `referer` · `ua`
- **쿼리스트링은 남기지 않습니다.** 혼디가개 API 는 `lat`/`lng` 같은 사용자 위치를 쿼리로 받으므로 중앙 로그(Loki)로 퍼지지 않게 합니다. 공용 `access.log` 는 fail2ban 때문에 지금처럼 `$request` 전체를 남깁니다.
- **fail2ban 은 `access.log` 만 읽습니다**(#37 부터 `error.log` 는 읽지 않음). 그래서 프로젝트별 파일은 포맷을 바꿔도 필터에 영향이 없고, 반대로 `main` 포맷은 바꾸지 않습니다.
- storage의 [Alloy 파일 프로필](../monitoring/alloy/README.md)이 `*_access.json.log` 를 읽어 Loki 로 보냅니다. 파일명에서 `project` · `site` · `env` 라벨을 뽑으므로 **새 프로젝트 도메인도 이 이름 규칙만 지키면 자동으로 수집됩니다.**
- logrotate 가 매일 돌리고 7일 보관합니다. #35 이전의 `*_access.log`(main) 파일은 더 쓰이지 않으며 같은 규칙으로 정리됩니다.

### 스캐너 경로 444 (#37)

`nginx.conf` 의 `map $uri $scanner_probe` 가 우리 서비스에 없는 경로를 판별하고, **모든 server 블록**의 `server_name` 바로 아래 한 줄이 응답 없이 연결을 끊습니다.

```nginx
if ($scanner_probe) { return 444; }  # 스캐너 경로는 응답 없이 끊는다 (#37, nginx.conf map)
```

- 대상: 루트 dotfile(`/.env` · `/.git/config` · `/.aws/credentials`, `/.well-known/` 은 제외), 어디든 `/.env` · `/.git` 같은 비밀 dotfile, `*.php` · `*.asp(x)` · `*.jsp` · `*.cgi` · `*.pl`, `wp-*` · `xmlrpc` · `phpmyadmin` · `cgi-bin` 등
- 2026-09-28~10-12 `access.log` 26만 줄에 대 보니 5.6만 줄(21%)이 여기에 걸렸고, 2xx/3xx 로 정상 응답한 서비스 경로는 없었습니다. `ai.8llow8llowme.com` 은 `/.env` 에도 SPA 화면을 200 으로 주고 있었습니다.
- **새 server 블록을 만들면 이 한 줄도 넣습니다.** 빠지면 그 도메인은 스캐너 요청을 백엔드까지 넘기고, fail2ban 도 444 가 없어 세지 못합니다.
- 444 는 이 규칙만 씁니다. fail2ban `nginx-scanner` jail 이 상태 코드 444 로 판정하므로 다른 용도로 444 를 쓰지 않습니다. 차단 규칙은 [`fail2ban/README.md`](../fail2ban/README.md).

### 컨테이너 로그

`entrypoint.sh` 에서 `access.log` 를 stdout 으로 전달하므로 `docker logs nginx` 로도 일부 접근 로그를 확인할 수 있습니다.

---

## 인증서 연동

Certbot 관련 마운트 경로는 다음과 같습니다.

- `../certbot/webroot:/var/www/certbot`
- `../certbot/letsencrypt:/etc/letsencrypt`

즉, Nginx는 Certbot이 발급한 인증서를 직접 참조하며, HTTP-01 챌린지 파일도 같은 경로를 공유합니다.

---

## 운영 시 주의사항

- `conf.d` 안의 도메인 설정은 인증서 경로와 `server_name` 이 정확히 일치해야 합니다.
- 사설 IP로 프록시하는 설정은 대상 서버 IP 변경 시 함께 수정해야 합니다.
- WebSocket 또는 SSE를 쓰는 서비스는 `proxy_http_version`, `Upgrade`, `Connection`, timeout 설정을 확인해야 합니다.
- `bosspickseoul` 관련 설정처럼 작업 중인 파일이 있을 수 있으므로, 운영 전 `git status` 로 로컬 변경사항을 먼저 확인하는 것이 좋습니다.

---

## 점검 명령어

### 설정 문법 테스트

```bash
docker exec nginx nginx -t
```

### 액세스 로그 확인

```bash
docker exec nginx tail -f /var/log/nginx/access.log
```

### 에러 로그 확인

```bash
docker exec nginx tail -f /var/log/nginx/error.log
```

### 컨테이너 로그 확인

```bash
docker logs -f nginx
```

---

## 개선 포인트 메모

현재 구성은 실무적으로 충분히 동작할 수 있지만, 장기적으로는 아래 개선을 고려할 수 있습니다.

- 공통 프록시 헤더를 `include` 스니펫으로 분리
- 공통 SSL 설정을 스니펫으로 정리
- 도메인별 네이밍 규칙 일관화
- 운영/개발 환경 분리
- 설정 검증 자동화(`nginx -t`)를 CI에 추가

---

## BossPickSeoul 도메인 맵

| 도메인 | 대상 | 호스트 | 설정 파일 |
| --- | --- | --- | --- |
| `https://www.bosspickseoul.com` | 운영 웹 (Next.js SSR) | backend-1 `192.168.0.13:9300` | `conf.d/bosspickseoul.conf` |
| `https://dev.bosspickseoul.com` | 개발 웹 (Next.js SSR) | main-server `192.168.0.11:6300` | `conf.d/dev.bosspickseoul.conf` |
| `https://api.bosspickseoul.com` | 운영 API 게이트웨이 | backend-1 `192.168.0.13:9000` | `conf.d/api.bosspickseoul.conf` |
| `https://api-dev.bosspickseoul.com` | 개발 API 게이트웨이 | main-server `192.168.0.11:6000` | `conf.d/api-dev.bosspickseoul.conf` |

FE/BE 모두 **컨테이너명이 아니라 사설 IP로 프록시**합니다. `8llow8llowme-net` 은 호스트별 브리지라 storage(`192.168.0.12`)에서 도는 nginx 는 다른 호스트의 컨테이너명을 해석하지 못합니다. 과거 `web-ssr:3000` 으로 프록시하던 시절에는 같은 호스트의 tripmarble 컨테이너가 BossPickSeoul 요청에 응답하는 사고가 있었으므로, 공유 컨테이너명으로는 되돌리지 않습니다.

`api` / `api-dev` 도메인은 tripmarble과 동일한 구조로, auth-service 단독 호출과 api-gateway 경유 호출을 분리하고, Swagger는 api-gateway가 auth 포함 서비스 문서를 집계해 제공합니다. 자세한 라우팅은 `conf.d/api.bosspickseoul.conf`, `conf.d/api-dev.bosspickseoul.conf`를 참고합니다.

### DNS 체크리스트

- `bosspickseoul.com` A/AAAA -> 공개 Nginx 호스트
- `www.bosspickseoul.com` A/AAAA 또는 CNAME -> 공개 Nginx 호스트
- `dev.bosspickseoul.com` A/AAAA 또는 CNAME -> 공개 Nginx 호스트
- `api.bosspickseoul.com` A/AAAA 또는 CNAME -> 공개 Nginx 호스트
- `api-dev.bosspickseoul.com` A/AAAA 또는 CNAME -> 공개 Nginx 호스트

### Certbot 체크리스트

- `bosspickseoul.com` 인증서는 `bosspickseoul.com`과 `www.bosspickseoul.com`을 포함합니다
- `dev.bosspickseoul.com`은 별도 인증서가 필요합니다
- `api.bosspickseoul.com`은 별도 인증서가 필요합니다
- `api-dev.bosspickseoul.com`은 별도 인증서가 필요합니다

`conf.d/dev.bosspickseoul.conf` 는 **HTTPS 블록이 주석 처리된 상태로 커밋**되어 있습니다. `ssl_certificate` 파일이 없으면 nginx 가 기동조차 못 하고, 이 nginx 는 전 도메인의 단일 인그레스라 다른 서비스까지 함께 내려갑니다. 인증서를 발급한 뒤 주석을 풀고 `nginx -t && nginx -s reload` 하십시오.

예시 명령어:

```bash
cd ~/infra/nginx
sh create-ssl-bootstrap-conf.sh api-dev.bosspickseoul.com non-www api-dev-bosspickseoul
docker exec nginx nginx -t
docker exec nginx nginx -s reload

cd ~/infra/certbot
./init-cert-non-www.sh api-dev.bosspickseoul.com
```

### 개발 access 로그

- 전용 로그 파일: `/var/log/nginx/bosspickseoul_dev_access.log`
- `docker exec nginx tail -f /var/log/nginx/bosspickseoul_dev_access.log`로 확인합니다
- 개발 API 서버도 전역 `/var/log/nginx/access.log`에 계속 기록합니다

---

## 혼디가개 도메인 맵

| 도메인 | 대상 | 호스트 | 설정 파일 |
| --- | --- | --- | --- |
| `https://www.hondigagae.com` | 운영 웹 (Next.js SSR) | backend-1 `192.168.0.13:5300` | `conf.d/hondigagae.conf` |
| `https://dev.hondigagae.com` | 개발 웹 (Next.js SSR) | main-server `192.168.0.11:7300` | `conf.d/dev.hondigagae.conf` |
| `https://api.hondigagae.com` | 운영 API 게이트웨이 | backend-1 `192.168.0.13:5000` | `conf.d/api.hondigagae.conf` |
| `https://api-dev.hondigagae.com` | 개발 API 게이트웨이 | main-server `192.168.0.11:7000` | `conf.d/api-dev.hondigagae.conf` |

auth-service 는 게이트웨이를 거치지 않고 직결한다 (prod `5081`, dev `7081`).
BossPickSeoul·tripmarble 과 동일한 구조로, Swagger 는 api-gateway 가 auth 포함 4개 서비스 문서를
집계해 제공한다. 자세한 라우팅은 각 conf 파일을 참고한다.

### 포트 대역이 BossPickSeoul 과 다른 이유

혼디가개는 dev `7XXX` / prod `5XXX` 를 쓴다. BossPickSeoul 이 dev `6XXX` / prod `9XXX` 를
이미 점유하고 있어, 같은 호스트(dev `.11` / prod `.13`)에 올리면 둘 다 auth 가 6081 을 원해
포트 바인딩이 실패하기 때문이다. (README §4 배치 원칙 5번)

FE/BE 모두 **컨테이너명이 아니라 사설 IP로 프록시**한다. `8llow8llowme-net` 은 호스트별
브리지라 storage(`192.168.0.12`)에서 도는 nginx 는 다른 호스트의 컨테이너명을 해석하지 못한다.

### ⚠️ 네 파일 모두 HTTPS 블록이 주석 처리된 상태로 커밋되어 있다

`ssl_certificate` 파일이 없으면 nginx 가 기동조차 못 하고, 이 nginx 는 전 도메인의 단일
인그레스라 다른 서비스까지 함께 내려간다. 인증서를 발급한 뒤 주석을 풀고
`nginx -t && nginx -s reload` 한다.

적용 순서:

```bash
# 1) conf 4개를 배치하고 HTTP 블록만 살린 채 reload
cd ~/infra && git pull
docker exec nginx nginx -t && docker exec nginx nginx -s reload

# 2) 인증서 발급 (apex 는 www 를 함께 담는다)
cd ~/infra/certbot
./init-cert-with-www.sh hondigagae.com
./init-cert-non-www.sh dev.hondigagae.com
./init-cert-non-www.sh api.hondigagae.com
./init-cert-non-www.sh api-dev.hondigagae.com

# 3) 각 conf 의 HTTPS 블록 주석 해제 후 다시 reload
docker exec nginx nginx -t && docker exec nginx nginx -s reload
```

각 conf 의 `listen 80` 블록이 HTTP-01 챌린지 경로(`/.well-known/acme-challenge/`)를 이미
열어 주므로 `create-ssl-bootstrap-conf.sh` 로 별도 bootstrap conf 를 만들 필요가 없다.

### DNS 체크리스트

- `hondigagae.com` A/AAAA -> 공개 Nginx 호스트
- `www.hondigagae.com` A/AAAA 또는 CNAME -> 공개 Nginx 호스트
- `dev.hondigagae.com` A/AAAA 또는 CNAME -> 공개 Nginx 호스트
- `api.hondigagae.com` A/AAAA 또는 CNAME -> 공개 Nginx 호스트
- `api-dev.hondigagae.com` A/AAAA 또는 CNAME -> 공개 Nginx 호스트

### Certbot 체크리스트

- `hondigagae.com` 인증서는 `hondigagae.com` 과 `www.hondigagae.com` 을 포함한다
- `dev.hondigagae.com` / `api.hondigagae.com` / `api-dev.hondigagae.com` 은 각각 별도 인증서가 필요하다

### 개발 access 로그

- API: `/var/log/nginx/hondigagae_api_dev_access.log`
- 웹: `/var/log/nginx/hondigagae_web_dev_access.log`
- 운영도 각각 `hondigagae_api_access.log`, `hondigagae_web_access.log` 에 따로 남는다
- 전역 `/var/log/nginx/access.log` 에도 계속 기록된다

---

## commerce-foundry(MOKOYURI) 도메인 맵

`mokoyuri.shop` 은 임시 도메인이다(2026-10-30 구매). dev · prod 를 모두 여기서 운영하다가 운영이 안정되면
카페24 가 쓰는 `mokoyuri.com` 으로 이관한다. 이관 때는 conf 의 `server_name` · 인증서 경로만 바꾸도록
파일명에 TLD 를 넣지 않았다(`dev.mokoyuri.conf`).

| 도메인 | 대상 | 호스트 | 설정 파일 |
| --- | --- | --- | --- |
| `https://dev.mokoyuri.shop` | 개발 스토어프론트(국문 `/ko` · 영문 `/en`) | backend-1 `192.168.0.13:2300` | `conf.d/dev.mokoyuri.conf` |
| `https://admin-dev.mokoyuri.shop` | 개발 어드민 | backend-1 `192.168.0.13:2301` | `conf.d/admin-dev.mokoyuri.conf` |

- 언어는 경로로 나눈다(앱의 경로 방식 i18n). 언어별 도메인을 따로 두지 않는다.
- API 도메인은 열지 않는다. storefront · admin 이 BFF 로 같은 docker 네트워크의 게이트웨이를 부른다.
  토스 웹훅(앱 레포 #15)이 생기면 `api-dev` 를 연다.
- 운영 · API (2026-11-01, #51):

| 도메인 | 대상 | 설정 파일 | 지금 |
| --- | --- | --- | --- |
| `https://mokoyuri.shop` (대표, `www` → 301) | 운영 스토어프론트 backend-server `192.168.0.9:1300` | `conf.d/mokoyuri.conf` | 배포 전 — 점검 안내 503 |
| `https://admin.mokoyuri.shop` | 운영 어드민 `192.168.0.9:1301` | `conf.d/admin.mokoyuri.conf` | 배포 전 — 점검 안내 503 |
| `https://api.mokoyuri.shop` · `https://api-dev.mokoyuri.shop` | 없음(닫힘) | `conf.d/api.mokoyuri.conf` | 모든 경로 404 |

- 운영 conf 는 앱 호스트에 닿지 못할 때(502 · 504)만 `@cf_maintenance` 점검 안내(503, noindex, Retry-After)를 보여 준다. 운영을 배포하면 별도 작업 없이 실제 응답으로 넘어간다.
  운영 배포 때 Vault `STOREFRONT_BIND_PROD` · `ADMIN_BIND_PROD` 를 `192.168.0.9` 로 둬야 이 nginx 가 닿는다(기본 루프백).
- API 도메인은 인증서만 준비했다. 브라우저는 BFF 를 거치므로 게이트웨이를 외부에 열지 않는다. 토스 웹훅(앱 레포 #15) 경로만 그때 연다.

적용 순서는 sneezecast 절과 같다 — DNS 전파 확인 → conf 배치(HTTP 블록만) · reload →
`./init-cert-non-www.sh dev.mokoyuri.shop` · `./init-cert-non-www.sh admin-dev.mokoyuri.shop` → HTTPS 블록 주석 해제 · reload.

### DNS 체크리스트

- apex · `www` · `admin` · `admin-dev` · `dev` · `api` · `api-dev` A -> 공개 Nginx 호스트 (가비아, 2026-11-01 모두 등록)

### 캐시 · 연결 (2026-11-01)

공용 정의는 `conf.d/00-commerce-foundry.conf` 에 있다(이름은 `cf_` 접두어 — 다른 프로젝트 conf 와 안 겹치게). prod conf 도 같은 것을 쓴다.

| 대상 | 처리 | 이유 |
| --- | --- | --- |
| `/_next/static/` | nginx 디스크 캐시 `cf_static`(키 10m · 본문 최대 1g · 7일), `X-Cache-Status` 헤더 | 파일명에 콘텐츠 해시가 붙어 불변 — 반복 요청이 앱 호스트까지 가지 않는다 |
| `/_next/static/` 의 `Cache-Control` | **add_header 하지 않는다** — Next 의 `public, max-age=31536000, immutable` 그대로 | 덧붙이면 헤더가 두 줄 나간다(혼디가개 #21과 같은 문제, 2026-11-01 수정) |
| HTML(SSR) | 캐시하지 않는다(Next 가 `no-store`), `proxy_buffering off` | 개인화 · 스트리밍 |
| upstream | `keepalive 16` + `Connection $cf_connection_upgrade` | 웹소켓일 때만 upgrade, 나머지는 .12 → 앱 호스트 TCP 연결 재사용 |

확인: `curl -sI https://dev.mokoyuri.shop/_next/static/<파일>` 두 번 — `X-Cache-Status: MISS` → `HIT`, `Cache-Control` 한 줄.

### 개발 access 로그

- `/var/log/nginx/commerce_storefront_dev_access.json.log` · `commerce_admin_dev_access.json.log`

---

## sneezecast 도메인 맵

| 도메인 | 대상 | 호스트 | 설정 파일 |
| --- | --- | --- | --- |
| `https://api-dev.sneezecast.com` | 개발 API 게이트웨이 | backend-1(dev 서버 2) `192.168.0.13:3000` | `conf.d/api-dev.sneezecast.conf` |

이번에는 `api-dev` 하나만 만든다. 나머지는 대상이 정해지면 추가한다.

| 도메인 | 상태 | 필요한 것 |
| --- | --- | --- |
| `dev.sneezecast.com` | 미작성 | 프론트(PWA) 호스트 결정. dev 포트는 `3300` 예정 |
| `api.sneezecast.com` | 미작성 | 백엔드 prod 미니PC IP. 게이트웨이 `4000` 예정 |
| `www.sneezecast.com` (+ apex) | 미작성 | 프론트 prod 호스트 결정. `4300` 예정, apex 는 `init-cert-with-www.sh` 로 www 와 함께 발급 |

### auth-service 직결 라우트를 두지 않는다

BossPickSeoul·혼디가개 conf 는 `/api/v1/auth`, `/api/v1/members`, `/auth-service/` 를 게이트웨이를
거치지 않고 auth 포트(`x081`)로 보낸다. sneezecast 는 **모든 REST 를 게이트웨이(`3000`) 하나로만**
보내고, auth(`3081`) · surveillance(`3082`) · batch(`3080`) · discovery(`3761`) 포트는 nginx 가 보지 않는다.

- 서비스 actuator(`health`, `info`, `prometheus`)가 인증 없이 열려 있다. sneezecast 는
  "서비스 포트를 외부에 노출하지 않는다" 를 배포 전제로 두고 있어(앱 레포 `backend/docs/modules.md`),
  직결 location 하나가 그 전제를 깬다.
- access token 블랙리스트 확인, 클라이언트가 보낸 회원 헤더 제거, 업스트림 타임아웃은 게이트웨이가
  맡는다. 직결하면 이 검사를 건너뛴다.
- 같은 이유로 혼디가개의 `/api-gateway/` prefix 직결도 두지 않는다. 그 location 은 게이트웨이의
  `/actuator/**` 까지 그대로 연다. `/api/` 밖의 경로는 전부 404 다.

Swagger 집계 라우트도 없다. 게이트웨이에 아직 집계가 없어서다 — 생기면 혼디가개 conf 의 `[A]` 블록을 옮긴다.

### ⚠️ HTTPS 블록이 주석 처리된 상태로 커밋되어 있다

혼디가개와 같다. `ssl_certificate` 파일이 없으면 `nginx -t` 가 실패하고, 이 nginx 는 전 도메인의 단일
인그레스라 다른 프로젝트 도메인까지 함께 내려간다. `listen 80` 블록이 HTTP-01 챌린지 경로를 이미 열어
주므로 `create-ssl-bootstrap-conf.sh` 로 bootstrap conf 를 만들 필요는 없다.

적용 순서:

```bash
# 0) DNS: api-dev.sneezecast.com A 레코드 -> 공개 Nginx 호스트. 전파 확인 후 진행한다
#    (전파 전에 발급하면 HTTP-01 검증이 실패하고, 실패가 쌓이면 Let's Encrypt rate limit 에 걸린다)
dig +short api-dev.sneezecast.com

# 1) conf 를 배치하고 HTTP 블록만 살린 채 reload
cd ~/infra && git pull
docker exec nginx nginx -t && docker exec nginx nginx -s reload

# 2) 인증서 발급
cd ~/infra/certbot
./init-cert-non-www.sh api-dev.sneezecast.com

# 3) conf 의 HTTPS 블록 주석 해제 후 다시 reload
docker exec nginx nginx -t && docker exec nginx nginx -s reload
```

3) 을 하기 전에는 `https://api-dev.sneezecast.com` 이 열리지 않는다(HTTP 는 HTTPS 로 301). 게이트웨이가
`.13` 에 아직 배포되지 않았다면 3) 뒤에도 502 가 나는 것이 정상이다.

### DNS 체크리스트

- `api-dev.sneezecast.com` A/AAAA 또는 CNAME -> 공개 Nginx 호스트

### Certbot 체크리스트

- `api-dev.sneezecast.com` 은 별도 인증서(`/etc/letsencrypt/live/api-dev.sneezecast.com/`)를 쓴다

### 개발 access 로그

- API: `/var/log/nginx/sneezecast_api_dev_access.log`
- 전역 `/var/log/nginx/access.log` 에도 계속 기록된다

## trading.8llow8llowme.com (trading-desk, #68)

개인 도구. upstream 은 backend-server 웹 컨테이너 `192.168.0.9:10088` 하나다. SSE 를 쓰므로 `proxy_buffering off` · `proxy_read_timeout 1h`.
웹 컨테이너가 이 호스트의 `X-Real-IP` 만 클라이언트 주소로 믿으므로 헤더를 빼지 않는다(앱 로그인 시도 제한이 IP 단위다).

인증서는 2026-11-04 발급했고(Let's Encrypt, 만료 2027-02-02 — certbot 갱신 루프가 연장) HTTPS 블록을 풀었다. 처음 적용할 때의 순서(기록):

```bash
cd ~/infra && git pull
docker exec nginx nginx -t && docker exec nginx nginx -s reload      # HTTP 블록(챌린지 경로)만 살아 있다
cd ~/infra/certbot && ./init-cert-non-www.sh trading.8llow8llowme.com
# conf 의 HTTPS 블록 주석 해제(후속 커밋) → git pull
docker exec nginx nginx -t && docker exec nginx nginx -s reload
```

fail2ban `nginx-trading-login`(로그인 401 · 429 반복)은 설정이 이미지에 COPY 되므로
`cd ~/infra/fail2ban && docker compose -f docker-compose-fail2ban.yml up -d --build` 로 반영한다.

### DNS 체크리스트

- `trading` A -> 공개 Nginx 호스트 (가비아, 2026-11-04 등록)

## studio.8llow8llowme.com (content-foundry, #127)

개인용 영상 제작 도구. upstream 은 backend-server 화면 컨테이너 `192.168.0.9:10089` 하나다. 앱이 `X-Forwarded-For` 로 로그인 시도를 세므로 `$remote_addr` 로 덮어쓰는 설정을 바꾸지 않는다.

HTTPS 블록은 주석 상태로 커밋한다. 인증서 파일이 없으면 `nginx -t` 가 실패하고 다른 도메인까지 함께 내려가기 때문이다.

1. DNS A 레코드 `studio.8llow8llowme.com` 을 등록하고 전파를 확인한다.
2. `git pull` 뒤 `docker exec nginx nginx -t && docker exec nginx nginx -s reload`
3. `cd ~/infra/certbot && ./init-cert-non-www.sh studio.8llow8llowme.com`
4. 앱을 배포하고 SSH 터널로 관리자 계정과 2단계 인증 등록을 마친다. **그 전에는 다음으로 가지 않는다.**
5. HTTPS 블록의 주석을 풀고 2번을 다시 한다. fail2ban 도 reload 해 jail `nginx-studio-login` 을 켠다.
