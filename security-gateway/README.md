# Security Gateway

OpenResty와 공식 CrowdSec Bouncer를 사용하는 격리 검증 환경이다. 기존 인그레스·대용량 업로드 설계 및 운영 전환 조건은 [아키텍처](docs/architecture.md)에 있다.

운영 B 단계의 상태, 도메인별 확인과 복구 순서는 [인그레스 전환 체크리스트](docs/ingress-cutover-checklist.md)를 따른다.

## 배치와 실행

- backend-1에서만 초기 검증을 수행한다. Compose 프로젝트는 `infra-security-gateway-lab`이고, 호스트의 `127.0.0.1:8443`에서만 접속한다. CrowdSec LAPI와 AppSec는 프로젝트 네트워크에서 사용한다.
- Compose는 CrowdSec `v1.8.3`과 공식 OpenResty Bouncer `v1.2.5` 이미지를 사용한다. ARM64 매니페스트를 확인했다. CrowdSec는 최대 640 MiB·1 CPU, OpenResty는 최대 192 MiB·0.75 CPU다.
- 운영 설정과 분리된 전용 디렉터리에 이 컴포넌트를 배치한다. 설치는 기존 프로젝트 컨테이너·볼륨·런타임 설정이 발견되거나 가용 메모리가 1.5 GiB 미만이면 중단한다. 기존 서비스 상태와 테스트 포트를 확인한 뒤 실행한다.
- 설치가 만든 단기 테스트 인증서와 Bouncer key는 `.runtime/`에 있다. 테스트 인증서는 테스트 클라이언트에 공개 인증서만 전달해 신뢰시킨다. `.env`와 `.runtime/`은 배포 호스트에서 관리한다.

```sh
bash install-security-gateway.sh
bash scripts/verify-security.sh
```

기존 인그레스의 공개 읽기 전용 경로 하나를 비교하려면 최초 설치에 호스트명, 사설 upstream IPv4, 공개 경로를 전달한다. 예시 주소는 자체 검증 환경의 값으로 바꾼다.

```sh
bash install-security-gateway.sh example.com 192.0.2.1 /
```

같은 호스트명과 URI를 사용해 기존 인그레스와 테스트 게이트웨이의 응답을 비교한다. 테스트 게이트웨이에서 원본 TLS의 인증서와 SNI를 검증하며, 클라이언트가 제공한 프록시 IP 헤더 대신 직접 본 연결 정보를 사용한다.

```sh
curl --connect-to example.com:443:<기존-인그레스>:443 -I https://example.com/
curl --connect-to example.com:443:127.0.0.1:8443 --cacert .runtime/tls.crt -I https://example.com/
```

원격 검증자는 승인된 SSH 계정으로 루프백 포트에 터널을 연결한다. OpenResty의 AppSec 오류 정책은 `deny`로 설정한다. CRS는 out-of-band이며 자체 프로필에서는 이벤트를 관측한다. 검증 스크립트는 격리 LAPI에 2분짜리 결정을 추가해 403을 확인하고 삭제한다. 로그에는 호스트·메서드·상태와 소요 시간을 남긴다.

## 중단과 재개

검증 중 자원 여유 저하, 디스크 부족, TLS 오류, 기존 서비스 오류를 발견하면 격리 프로젝트를 중단한다.

```sh
docker compose -p infra-security-gateway-lab -f docker-compose-security-gateway.yml stop gateway crowdsec
```

재개 전 기존 컨테이너와 볼륨을 확인하고 같은 디렉터리에서 `up -d --wait`를 실행한다. 중단 시 격리 설정과 볼륨을 보존한다. 설치에서 바꾼 기존 운영 파일은 없다. 격리 설정을 재생성하려면 먼저 `.runtime`과 Compose 데이터의 보존 필요 여부를 확인한다.

## 검증 기록

backend-1은 ARM64 4코어이며 사전 조사에서 가용 메모리 약 2.3 GiB, swap 사용량 약 450 MiB, 여유 디스크 약 388 GiB였다. storage의 기존 Nginx 설정 구문은 통과했고, 여러 본문 상한과 스트리밍 경로를 확인했다. MinIO 운영 버전은 Community `RELEASE.2025-06-13T11-33-47Z`였다.

## 멀티파트 전송 검증

격리 프로젝트에만 임시 MinIO를 추가한다. 실제 배포와 같은 MinIO 릴리스를 선택하고 실습 호스트 아키텍처에 맞는 로컬 이미지 ID를 확인한다. 호스트에 Python, Boto3와 OpenSSL 3가 필요하다. 서비스 포트 8444와 MinIO 제어 포트 19090은 호스트 루프백에 한정되며 테스트 데이터는 실행마다 생성하는 비공개 버킷에 쓴다.

```sh
GATEWAY_FIXTURE_BROWSER_ORIGIN=https://admin.gateway.test \
  bash scripts/run-multipart-test.sh '<확인한 로컬 MinIO 이미지 ID>'
```

호출부는 Boto3로 길이와 SHA-256을 포함한 UploadPart URL을 발급한다. 게이트웨이는 테스트 버킷과 기존 합성 키, 앱이 사용하는 `quarantine/<UUID>` 경로에서 PUT과 사전 요청만 받는다. 쿼리 형태와 32 MiB 상한을 검사하고 CrowdSec IP 차단을 유지한다. 이 리스너의 바이너리 본문은 AppSec에 전달하지 않는다. 로그에는 서명 URL을 남기지 않는다.

`GATEWAY_FIXTURE_BROWSER_ORIGIN`에는 경로 없는 HTTPS Origin 하나를 지정한다. 기본값은 `https://admin.gateway.test`다. 게이트웨이는 이 Origin의 PUT 사전 요청에 응답하고 PUT 응답에서 `ETag`를 노출한다. Origin에 따른 응답은 `Vary: Origin`을 사용하고 쿠키 권한은 허용하지 않는다. 요청의 업로드 권한은 MinIO가 SigV4 서명으로 확인한다. [브라우저 CORS 규칙](https://developer.mozilla.org/en-US/docs/Web/HTTP/Guides/CORS) · [S3 UploadPart](https://docs.aws.amazon.com/AmazonS3/latest/API/API_UploadPart.html)

검증기는 허용·비허용 Origin의 사전 요청, 실제 PUT 응답 헤더, 원격 조각의 번호·ETag·체크섬과 조립 크기를 확인한다. 게이트웨이는 임시 CA로 MinIO의 인증서 체인과 `minio.fixture.test` SNI를 검증한다. MinIO에는 클라이언트가 서명한 `gateway.test:8444` HTTP Host와 원본 경로·쿼리를 전달한다. 검증기는 사설 인증서의 정상 이름·불일치·미신뢰 CA도 확인한다.

`GATEWAY_FIXTURE_VERSIONED=1`을 추가하면 새 비공개 버킷에 버저닝을 켠다. 두 크기의 완료 응답에서 `VersionId`를 받아 해당 버전의 HEAD와 바이트 수를 확인한다. 시험이 만든 버전만 지운 뒤 버전·삭제 표시·미완료 업로드가 0건인지 확인한다. 기본값 `0`은 기존 미버전 시험이다. 파일은 전송용 합성 바이트이며, 실제 미디어의 검사와 공유 dev 계정 quota는 개발 앱에서 따로 검증한다. [S3 완료 응답](https://docs.aws.amazon.com/AmazonS3/latest/API/API_CompleteMultipartUpload.html) · [버전 지정 삭제](https://docs.aws.amazon.com/AmazonS3/latest/API/API_DeleteObject.html)

2026-12-31에 backend-1 루프백에서 storage와 동일한 ARM64 MinIO 이미지로 두 모드를 검증했다. 버저닝 모드의 800 MiB(25조각)는 PUT 합계 12.10초, 1 GiB(32조각)는 15.38초였다. 미버전 모드의 PUT 합계는 각각 12.43초와 15.79초였다. 두 모드 모두 중단된 조각의 재전송, CORS·ETag, 비공개 조회, 조각 한도 및 시험 데이터 정리를 확인했다.

실행마다 새 테스트 볼륨과 이틀 유효한 실습 CA·서버 인증서를 만든다. CA 서명 키는 인증서 생성 직후 제거한다. 기본 lab 리스너를 복구한 뒤 성공한 실행의 테스트 볼륨과 임시 MinIO, 인증서와 비밀 파일을 정리한다. 실패한 실행의 볼륨 이름은 `.runtime/minio/volume`에서 확인할 수 있다. 개발 배치와 복구 순서는 [멀티파트 개발 연결 절차](docs/multipart-rollout.md)를 따른다.

## 실측 기록

2026-12-17에 backend-1의 격리 스택에서 기본 TLS, 정책에 맞는 JSON, 잘못된 Host와 메서드 거부, CrowdSec 수동 결정 적용·해제를 확인했다. AppSec의 처리 건수와 Virtual Patching·Generic Rules·CRS 4.31 로딩을 확인했다. 일반 JSON 요청은 CrowdSec 정지 중 503을 반환했고, CrowdSec 복구 후 200을 반환했다. 검증 종료 후 격리 컨테이너의 유휴 메모리는 OpenResty 약 6.3 MiB, CrowdSec 약 132 MiB였고 OOM이나 재시작은 관측되지 않았다.

| 기존 공개 읽기 경로 HEAD, HTTP/1.1 | 표본 | p50 | p95 | p99 |
| --- | ---: | ---: | ---: | ---: |
| backend-1 → 기존 Nginx | 15 | 30.34 ms | 39.09 ms | 39.09 ms |
| backend-1 → 격리 OpenResty → 기존 Nginx | 15 | 22.55 ms | 35.65 ms | 35.65 ms |

양쪽 모두 HTTP 307과 동일한 이동 위치를 반환했다. 각 표본에 새 TLS 연결을 사용한 LAN 측정이며, 요청 15건으로 운영 처리량, 오류율, 피크 지연시간과 C 단계 성능은 판단할 수 없다.

| 격리 MinIO 합성 바이트 | part 수 | PUT 합계 | 전송량 |
| --- | ---: | ---: | ---: |
| 800 MiB | 25 | 11.92초 | 67.14 MiB/s |
| 1 GiB | 32 | 11.83초 | 86.59 MiB/s |

같은 part의 중단 후 재전송, 서명된 길이 변경, 크기 초과, 만료, 다른 키·유효하지 않은 part 번호, 익명 조회 거부를 검증했다. 실제 이미지·영상 디코딩 시험은 별도다. 운영 MinIO와 동일한 이미지에 Boto3 1.37.9를 사용해 시험했다. 테스트 게이트웨이 로그에서 서명 쿼리 문자열을 확인하는 검사도 통과했다.

기존 storage의 Nginx·MinIO·Certbot이 계속 실행 중이었고 backend-1의 Commerce Foundry 컨테이너 11개가 healthy였다. .14의 Prometheus·Grafana·Loki 헬스가 모두 응답했다. 다른 LAN 호스트에서 8443·8444·19090 포트로 접근할 수 없음을 확인했다.

2026-12-21에 같은 ARM64 MinIO 이미지의 별도 테스트 볼륨에서 앱의 UUID 키 형식, 길이·SHA-256 서명, 브라우저 사전 요청과 PUT 응답의 ETag 노출을 확인했다. 허용 Origin의 PUT 사전 요청은 204, 허용되지 않은 Origin과 POST 사전 요청은 403이었다. 서명 URL은 게이트웨이 로그 검사에서 발견되지 않았다.

2026-12-22에 backend-1의 루프백 실습 환경에서 MinIO 앞단까지 TLS를 적용해 다시 시험했다. 800 MiB(25조각)는 PUT 합계 12.60초, 1 GiB(32조각)는 15.76초에 전송됐다. 두 시험 모두 전송 중단 뒤 같은 조각의 재전송, 조립된 크기, CORS와 ETag, 32 MiB 초과 거부를 확인했다. 업스트림 인증서 이름 불일치와 미신뢰 CA는 거부됐고, 포트가 빠진 클라이언트 Host는 421을 반환했다. 실습 종료 후 8444와 19090은 닫혔고 기본 8443 HTTPS 헬스는 204였다. 수치는 동일 호스트에서 합성 바이트로 측정했다.

| 앱 키 경로의 합성 전송 | 조각 수 | PUT 합계 | 전송량 |
| --- | ---: | ---: | ---: |
| 800 MiB | 25 | 11.44초 | 69.92 MiB/s |
| 1 GiB | 32 | 13.90초 | 73.66 MiB/s |

두 크기 모두 중단한 조각을 재전송한 뒤 조각별 체크섬과 전체 길이를 대조하고 조립했다. 사전 요청과 응답 헤더는 TLS를 검증하는 HTTP 클라이언트에서 확인했다. 실제 어드민 브라우저 연동과 정상 미디어 전송은 개발 활성화 단계에서 확인한다.
