# OTLP 백엔드 Grafana 대시보드 템플릿

다른 프로젝트에서도 백엔드 개요, Loki 로그, JPA·DB 연결 풀, HTTP 성능, JVM, Executor, Nginx 접근 로그를 같은 구성으로 만들 수 있습니다. 파일 순서는 기존 Spring Docker 템플릿과 맞추고, 마지막에 지표 읽는 법을 배치합니다. Grafana `ⓘ`에서 각 패널의 의미와 확인 방법을 볼 수 있습니다.

| 경로 | 역할 |
| --- | --- |
| `*.template.json` | Grafana 패널, 쿼리, 변수와 화면 링크의 원본 |
| `commerce-foundry.json` | Commerce Foundry (mokoyuri)에서 사용하는 프로젝트 프로필 |
| [지표 읽는 법](../metrics-guide.md) | Grafana 안내 화면에 삽입되는 공통 해석 가이드 |
| `../../dashboards/<folder>/` | Grafana 파일 프로비저닝이 읽는 생성 결과 |

## 기존 프로젝트 다시 생성

Python 3.10 이상을 사용합니다. `monitoring/grafana`에서 실행합니다.

```sh
python3 render-otlp-dashboards.py dashboard-templates/otlp-docker/commerce-foundry.json
python3 render-otlp-dashboards.py dashboard-templates/otlp-docker/commerce-foundry.json --check
```

같은 프로필은 같은 Grafana UID로 같은 파일을 생성합니다. 템플릿이나 프로필을 고쳤으면 생성 결과도 함께 커밋합니다. `--check`는 파일을 쓰지 않고 누락 및 차이를 검사합니다. 기존 UID와 Grafana의 데이터소스 UID인 `prometheus`, `loki`는 유지합니다.

## 새 프로젝트 추가

`commerce-foundry.json`을 새 프로젝트 파일로 복사한 뒤 값을 바꿉니다.

```json
{
  "project": "sample-shop",
  "folder": "SampleShop",
  "title": "Sample Shop",
  "navigation_title": "Sample Shop 화면",
  "prometheus_job": "sample-shop-metrics",
  "default_environment": "dev",
  "backend_container_regex": "sample-(gateway|orders)-dev",
  "nginx_server_name_regex": "([A-Za-z0-9-]+\\.)*example\\.test"
}
```

| 설정 | 맞춰야 하는 값 |
| --- | --- |
| `project`, `folder` | 서로 다른 프로젝트에 고유한 UID 접두사와 폴더를 지정합니다. 폴더는 영문·숫자·하이픈, UID 접두사는 소문자·숫자·하이픈을 사용합니다. 각 최종 UID는 최대 40자입니다. |
| `title`, `navigation_title` | Grafana 화면 제목과 화면 이동 메뉴의 표시 이름입니다. |
| `prometheus_job`, `default_environment` | 실제 OTLP 수집기가 노출하는 Prometheus job 이름과 기본 `env` 라벨입니다. 메트릭의 서비스 라벨은 `service_name`을 사용합니다. |
| `backend_container_regex` | 백엔드만 고르는 Loki `container` 라벨용 RE2 정규식입니다. 로그 그룹은 `service_group=cloud` 또는 `service`를 사용합니다. |
| `nginx_server_name_regex` | 접근 로그의 `server_name`을 고르는 RE2 정규식입니다. `job=nginx`와 JSON 필드 `method`, `status`, `request_time`, `upstream_response_time`을 사용합니다. |

```sh
python3 render-otlp-dashboards.py dashboard-templates/otlp-docker/sample-shop.json
```

미리보기나 검증용 파일은 `--output-root <디렉터리>`로 별도 경로에 생성할 수 있습니다. 생성기는 기존 파일이 다른 대시보드에 속하거나 다른 폴더에서 UID가 이미 사용 중이면 중단합니다.

## 배포 및 확인

1. 로컬에서 렌더링과 `--check`를 실행하고 JSON 변경을 검토합니다.
2. Grafana 서버의 대상 폴더를 백업한 뒤 생성된 JSON 폴더를 기존 `dashboards/<folder>/` 경로에 반영합니다. 이름을 바꾼 파일이 있으면 이전 이름의 동일 UID 파일을 남기지 않도록 대상 폴더 단위로 교체합니다. 원본 템플릿과 프로필은 배포 폴더 밖에 둡니다.
3. 프로비저닝 갱신 후 개요의 화면 링크를 열고 메트릭과 로그를 따로 확인합니다. JVM과 HTTP에는 앱의 메트릭 송신이 필요하며, Loki 로그는 별도 수집 경로를 사용합니다.
4. 쿼리에 데이터가 없으면 Prometheus의 job·환경·서비스 라벨과 Loki의 컨테이너·도메인 라벨부터 확인합니다. GC p95에는 선택 구간의 GC 정지가, Executor 화면에는 등록된 Executor 메트릭이 있어야 값이 나옵니다.
5. 문제가 생기면 기존 파일은 백업본으로 복구하고 새 폴더는 프로비저닝 경로에서 제거합니다. 기존 Grafana 데이터 볼륨과 데이터소스 설정은 보존합니다.

## 다른 프로젝트의 보완 순서

1. 기존 Spring Docker 프로젝트도 개요 → 로그 → JPA → HTTP → JVM → Executor → Nginx 순서와 단위 표기를 사용합니다. [공통 지표 가이드](../metrics-guide.md)의 설명을 각 패널에 추가하되 기존 UID와 프로젝트별 필터는 유지합니다.
2. 각 프로젝트의 실제 Prometheus·Loki 라벨과 수집 여부를 먼저 확인합니다. OTLP의 `service_name`과 직접 스크레이프의 `service`처럼 서로 다른 라벨은 해당 템플릿에서 매핑합니다. JVM·Executor·Nginx 데이터 없음과 0을 구분합니다.
3. 이후 확장 시 Nginx·앱 로그의 요청 상관 ID 연결, DB 서버 지표와 앱 연결 풀 비교, 실제 메트릭을 내는 서비스의 수집 커버리지부터 보완합니다. 경보 기준은 각 서비스의 목표와 관측 기준선에 맞춰 별도로 설정합니다.

직접 Spring Actuator를 스크레이프하는 프로젝트는 [Spring Docker 템플릿](../spring-docker/README.md)과 기존 `render-dashboards.sh` 명령을 사용합니다.
