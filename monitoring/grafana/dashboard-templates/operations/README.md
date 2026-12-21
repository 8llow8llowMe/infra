# Grafana 운영 현황 공용 템플릿

Prometheus에서 수집 중인 서버와 미들웨어를 한 화면에서 봅니다. 수집 성공·실패, 서버 CPU·메모리·루트 디스크 사용률을 보여 주고, 상세 대시보드와 관리 도구로 이동합니다. `up=0`은 스크레이프 실패입니다. 수집 시계열이 없는 대상은 상태 표에 표시되지 않으며, 수집 성공이 앱 자체의 헬스 체크를 대신하지 않습니다.

## 설치와 프로젝트 추가

Grafana의 기존 파일 프로비저닝을 재사용합니다. deploy 호스트에서 프로젝트·환경에 맞는 입력 파일을 Git 밖에 보관합니다. 아래 절차는 Grafana를 재시작하거나 기본 홈 대시보드를 바꾸지 않고 별도 화면을 추가합니다.

```sh
cd ~/infra/monitoring/grafana
profile="$HOME/.config/infra-grafana/operations.json"
install -d -m 0700 "$(dirname "$profile")"
test -e "$profile" || install -m 0600 dashboard-templates/operations/profile.example.json "$profile"
# profile의 태그, 수집 작업, 도구 링크를 현재 환경의 값으로 편집합니다.
dashboard="dashboards/Infra/04-operations-console.local.json"
python3 render-operations-dashboard.py "$profile" --output "$dashboard"
python3 render-operations-dashboard.py "$profile" --output "$dashboard" --check
```

- `uid`는 Grafana 대시보드별로 고유하게 정합니다. 기존 UID를 보존하면 재생성 후에도 링크를 계속 쓸 수 있습니다. 다른 UID가 들어 있는 출력 파일은 덮어쓰지 않습니다.
- `prometheus_uid`는 실제 datasource UID이고, `node_jobs`와 `scrape_jobs`는 수집 설정의 `job` 라벨입니다. `host_label`은 각 서버를 구분하는 라벨입니다. `host`가 없는 환경은 기본 예시의 `instance`를 사용합니다.
- `dashboard_groups`에 제목과 Grafana 태그를 추가하면 해당 태그의 대시보드 목록이 자동으로 나옵니다. 공통으로 쓰는 시간 범위는 전달하며, 프로젝트마다 의미가 다른 대시보드 변수는 대상 화면의 기본값으로 시작합니다.
- `tool_links`에는 제목과 HTTPS 주소 또는 같은 Grafana의 절대 경로를 넣습니다. 예를 들어 프로젝트 팀의 로그 화면, 인증된 Kafka UI, Jenkins 개발 뷰 등입니다. URL에 로그인 정보나 토큰을 넣지 않습니다. 각 링크의 접근 권한은 연결된 도구에서 판단합니다.
- 같은 화면에 프로젝트를 보태려면 태그·수집 작업·도구 링크만 추가합니다. 화면을 분리하려면 별도 프로필과 UID로 다른 `*.local.json`을 렌더링합니다. 파일은 Grafana 프로비저닝 경로 하위에 두고, Git에는 공용 템플릿과 예시를 저장합니다.

생성한 JSON은 기존 파일 제공자가 읽습니다. 폴더에서 UID로 대시보드를 찾고 프로젝트 드롭다운과 도구 링크, 수집 정상·실패, 호스트 선택에 따른 자원 그래프를 확인합니다. 적용을 되돌릴 때는 이전 로컬 JSON을 복원하거나 해당 파일을 제거합니다. 기존 대시보드 파일과 Grafana 데이터는 그대로 둡니다.
