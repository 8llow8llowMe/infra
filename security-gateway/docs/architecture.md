# 보안 게이트웨이와 대용량 업로드 결정 기록

![Security Gateway 단계별 전환](security-gateway-architecture.png)

![대용량 파일 업로드 보안 흐름](multipart-upload-security-flow.png)

## 단계별 경로

| 단계 | 요청 경로 | 확인 사항 |
| --- | --- | --- |
| A 격리 | 외부 사용자는 기존 storage Nginx 경로를 사용한다. 내부 검증자는 SSH로 backend-1 OpenResty에 접속한다. OpenResty에서 기존 Nginx의 지정된 읽기 경로를 대조할 수 있다. | 테스트 TLS와 upstream SNI 검증, OpenResty Bouncer 실제 차단, AppSec 룰 로딩, 자원 경합 확인 |
| B 전환 | 공유기 → OpenResty → 기존 Nginx → 앱 또는 MinIO | 운영자 승인, 기존 사이트 기능과 인증서 갱신 검증, 원본 접근과 IPv6 우회 검증, 즉시 복구 준비 |
| C 통합 | 공유기 → OpenResty → 앱 또는 사설 MinIO | 기존 라우팅 기능을 도메인별로 옮긴다. 이전 Nginx를 복구 기간 동안 보존한다. |

storage의 MinIO는 현재 Nginx와 같은 Docker 네트워크를 사용한다. 원격 게이트웨이는 컨테이너 내부 이름을 공유하지 않는다. 최종 연결에는 별도 사설 주소와 제한된 접근 정책을 준비하고, 그전에는 기존 Nginx를 거치는 연결을 검증한다. 단일 게이트웨이와 단일 회선의 장애 위험은 남는다.

## 보안 검사와 대용량 경로

일반 웹·API는 CrowdSec의 IP 차단과 AppSec 검사를 거친다. Virtual Patching은 in-band, OWASP CRS 버전 모음은 out-of-band부터 검증한다. 테스트 프로필에서는 관측 결과로 자동 결정을 생성하지 않는다. 오류 경로나 스로틀링도 운영 전환 전 서비스별로 검증한다.

1. 브라우저는 파일의 메타데이터로 세션을 시작한다. 앱이 인증, 테넌트, 크기 한도, 계정별 quota와 동시 세션 수를 검증한다. 앱이 생성한 객체 키로 비공개 격리 버킷의 멀티파트를 시작한다.
2. 세션 소유자만 만료 시간이 짧은 UploadPart URL을 받는다. 발급 범위는 버킷·키·업로드 ID·part 번호에 묶는다. 서명된 Content-Length 동작은 사용하는 SDK와 MinIO 조합에서 검증한다.
3. 브라우저는 기본 32 MiB 단위로 바이너리 PUT을 하고 실패한 part만 재시도한다. 초기 클라이언트 동시성은 2다. 이미지 800 MiB는 25개, 영상 1 GiB는 32개 part에 해당한다. 최대 파일 크기, part 크기, 발급 만료와 동시성은 서비스 설정으로 둔다.
4. 전용 경로에서 메서드·Host·버킷·경로·multipart 쿼리를 검증하고 IP 차단, 요청 제한, 동시성, 바이트 한도를 유지한다. OpenResty는 2 MiB 일반 API 상한을 유지한다. 바이너리만 전용 location에서 스트리밍하며 서명된 Host·path·query와 헤더를 보존한다. 바이너리 본문에 대한 AppSec 예외는 전용 location과 후속 격리 검사에 한정한다.
5. 완료 요청은 앱이 검증한다. 서버가 ListParts에서 번호·실제 크기·ETag·체크섬과 합계를 확인해 중복 완료를 멱등하게 처리한다. 완료 후 HEAD 결과를 검증하고 격리 상태에서 Worker로 전달한다.
6. 상태는 `INITIATED → UPLOADING → UPLOADED → SCANNING → READY` 순서로 관리한다. 만료·정책 위반·검사 실패는 `EXPIRED`·`REJECTED`·`FAILED`에 기록한다. 불완전한 작업과 격리 객체를 멱등하게 회수한다.

Worker는 별도 프로세스의 메모리·CPU·시간 상한을 사용한다. 파일 실제 유형·크기·디코딩과 악성코드를 검사하고, 스캐너가 처리할 수 있는 최대 크기와 시간 제한을 실제로 확인한 뒤 배치한다. `READY`의 객체만 정책에 맞게 제공한다. 상태 전이와 스캔 작업은 세션 단위로 중복을 방지하고 기존 메시징·실패 큐를 재사용하는 방향을 검토한다. 이 동작은 앱 저장소의 API·브라우저 UI·Worker 개발에 의존한다. 해당 변경 경계와 시험은 Infra #84에서 추적한다.

## 애플리케이션 연동 초안

| 호출 | 권한과 검증 |
| --- | --- |
| 세션 생성 `POST /uploads` | 인증된 사용자와 테넌트 권한, 예상 총 바이트, 유형, 동시 세션·quota 확인. 앱이 업로드 ID와 객체 키를 보관한다. |
| part URL 발행 `POST /uploads/{id}/parts` | 본인 세션에 한해 part 번호·예정 크기·발급 횟수를 확인한다. 승인된 배치만 짧게 재발급한다. |
| 상태 조회 `GET /uploads/{id}` | 세션 소유자 확인 후 서버가 확인한 완료 part와 검사 상태를 반환한다. |
| 완료 `POST /uploads/{id}/complete` | 세션 소유자와 Idempotency-Key를 확인하고, ListParts 검증을 통과하면 서버 계정으로 조립한다. |
| 취소 `DELETE /uploads/{id}` | 소유자만 요청할 수 있다. 상태 확인 후 미완료 업로드를 여러 번 요청해도 안전하게 종료한다. |

기존 Commerce Foundry의 저장소 코드는 AWS SDK for Java v2 `2.55.11`로 단일 PUT을 서명한다. 운영 애플리케이션에서 SDK의 UploadPart 서명·길이 검증, 브라우저 Origin/CORS와 ETag 노출을 별도로 확인한다. 전환 중 기존 단일 PUT을 지원하고, 실패한 업로드 및 완료 응답의 재시도를 합성·통합 테스트에 포함한다. 앱과 검사 Worker의 상태·권한·검증 기준은 [멀티파트 업로드 앱·검사 Worker 계약](multipart-application-contract.md)을 따른다.

초기 객체 상한은 이미지 838,860,800바이트·영상 1,073,741,824바이트, part는 33,554,432바이트다. S3 호환 모드에서 마지막 part를 제외한 각 최소 단위를 확인한다. 세션 TTL, URL TTL, 사용자별 동시 세션과 바이트 quota, 검사 시간 및 동시성 한도를 환경 설정으로 운영한다. 배포 전 예약량·저장량 산정을 검증하고, 새 한도는 처리량과 스캐너 제약을 재측정한 뒤 조정한다.

## 배포 승인과 복구

- B와 C는 `CROSS_HOST / INGRESS / RECREATE`, 위험 등급 R3다. 공용 운영 인그레스, DNS/NAT, 인증서, 서명 업로드와 저장소에 영향이 있다. 전환 승인에는 도메인별 비교 결과, 백업, 영향 시간과 복구 리허설이 필요하다.
- storage Nginx 설정과 인증서 갱신 구성, MinIO ACL, DNS/라우터 상태를 권한 제한된 백업으로 남긴다. 인증서 키는 기존 관리 경로에서만 취급한다. 운영 Bouncer 키와 LAPI 자격증명은 기존 Vault 정책의 승인된 경로에 보관한다. 전환 후 복구가 필요하면 이전 DNS·포트포워딩·방화벽·라우팅을 복원하고 `nginx -t`를 통과한 설정을 적용한다. 저장된 객체와 진행 중 업로드의 상태를 보존한다.
- 검증은 로그인, 인증서, 리다이렉트, API 오류 응답, WebSocket·SSE, CORS, ACME, 캐시, 기존 단일 PUT과 대용량 업로드를 포함한다. 같은 클라이언트와 조건에서 p50/p95/p99, 성공률과 처리량, CPU·메모리·swap·디스크를 기록한다. 수치는 재현 가능한 비교를 마친 뒤 운영 승인 자료에 반영한다.
- 기존 deploy 모니터링을 사용한다. 차단·오류·응답 시간과 LAPI/AppSec 상태, 업로드 재시도, 격리 검사 대기열을 단계별로 추가한다. 서명 쿼리, 인증·쿠키 헤더, 본문은 수집하지 않는다.

## 무료 구성과 제약

초기 구성은 OpenResty 및 CrowdSec Community 구성요소를 사용하며 Cloudflare 연결 없이 동작한다. Cloudflare를 선택할 때는 Free 플랜의 프록시 요청당 100 MB 제한, Full DNS의 인증서 범위 및 대용량 파일 약관을 검증한다. DNS-only 주소와 프록시 주소가 공인 회선을 공유할 때 원본 노출 및 회선 과부하 위험을 고려한다.

- [CrowdSec OpenResty Bouncer](https://docs.crowdsec.net/docs/bouncers/openresty/)
- [CrowdSec의 AppSec 배포 방식](https://docs.crowdsec.net/docs/appsec/advanced_deployments/)
- [S3 멀티파트 제한](https://docs.aws.amazon.com/AmazonS3/latest/userguide/qfacts.html)
- [Cloudflare 요청 본문 제한](https://developers.cloudflare.com/support/troubleshooting/http-status-codes/4xx-client-error/error-413/)
- [Cloudflare Universal SSL 범위](https://developers.cloudflare.com/ssl/edge-certificates/universal-ssl/limitations/)
- [Cloudflare 애플리케이션 서비스 약관](https://www.cloudflare.com/service-specific-terms-application-services/)
