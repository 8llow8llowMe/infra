# Jenkins 운영 가이드

이 디렉터리는 Jenkins controller, builder agent, deploy agent를 역할별 IaC로 분리해서 운영하기 위한 구성입니다.

- `jenkins-controller`: Jenkins Web UI, job 관리, agent 연결 관리
- `jenkins-builder-agent`: Gradle/Node/Docker build 전용 agent
- `jenkins-deploy-agent`: Docker Compose 배포 전용 agent

controller는 Jenkins UI에서 executor 수를 `0`으로 설정하고, 실제 작업은 label이 맞는 agent에서만 실행하는 것을 권장합니다.
`ollama-01`의 builder executor는 `2`로 설정합니다(2026-12-06, #77 — 4개일 때 3Gi 상한에서 동시 Gradle 빌드가 OOM 으로 죽어 2개 · 9Gi 로 조정. product-service CI 빌드 1건이 데몬 2g + 테스트 fork 2개로 ~6GB 를 쓴다). Ollama와 빌드가 겹칠 때의 자원 상한 및 적용 순서는 [ollama-01 안정화 가이드](../ollama/HOST-STABILITY.md)를 참고합니다.

## 권장 구성

```text
ollama-01 / Jenkins 서버
├── jenkins-controller              # Web UI, pipeline 관리
└── ai-host-builder                 # label: builder builder-backend builder-frontend
                                    # 컨테이너명은 jenkins-builder-agent
                                    # (Java 21/Node 24/pnpm 포함 — 프론트 전용 빌더를 따로 두지 않는다)

main-server (dev 배포 대상)
├── backend-dev-agent               # label: deploy-backend-dev
└── frontend-dev-agent              # label: deploy-frontend-dev

backend-1 (dev 배포 대상 2 — 2026-10-01 prod 에서 변경)
├── backend-dev2-agent              # label: deploy-backend-dev2 (2026-11-01 기동 · Connected)
└── frontend-dev2-agent             # label: deploy-frontend-dev2 (2026-10-23 신설, 2026-11-01 기동 · Connected)

backend-server (prod 배포 대상 — 192.168.0.9, 2026-10-10 세팅)
├── backend-prod-agent              # label: deploy-backend-prod (2026-10-10 기동)
└── frontend-prod-agent             # label: deploy-frontend-prod (2026-10-10 기동, 혼디가개 프론트 prod)
```

빌더는 하나를 공유하고(캐시 볼륨 때문), deploy agent 는 backend/frontend 로 나눕니다(담당 분리·executor 경합 방지). 자세한 근거는 아래 "노드/라벨 배치" 절을 참고합니다.

무거운 build/test는 builder agent가 처리하고, deploy agent는 pull/restart/health check 같은 배포 작업만 처리합니다.

## Compose `name` 사용 기준

Compose 파일 최상단의 `name:`은 Docker Compose project name입니다. Docker Compose는 이 값을 기준으로 기본 컨테이너, 네트워크, 볼륨 이름을 묶습니다.

예를 들어:

```yaml
name: backend-dev-agent
```

이면 Compose가 자동 생성하는 리소스가 대체로 `backend-dev-agent_default`, `backend-dev-agent_<volume>`처럼 이 project 아래에 묶입니다.

이 구성에서 `name:`을 쓰는 이유는 같은 서버에서 여러 agent를 동시에 띄울 수 있게 하기 위해서입니다. `backend-dev-agent`, `backend-prod-agent`가 같은 compose 파일을 쓰더라도 project name이 다르면 서로 다른 배포 단위로 관리할 수 있습니다.

현재 배치가 실제로 이 기능을 씁니다. main-server 에 `backend-dev-agent` 와 `frontend-dev-agent` 를 함께 띄우고, prod 미니PC `backend-server` 에는 `backend-prod-agent` 를 띄웠고(2026-10-10), 혼디가개 프론트 prod 도 같은 호스트에 두기로 해(2026-10-10) `frontend-prod-agent` 를 함께 띄웁니다. backend-1 의 `backend-dev2-agent` 도 같은 compose 파일을 다른 env 파일로 씁니다.

주의할 점:

- `container_name`을 직접 지정하면 컨테이너 이름은 project name prefix를 따르지 않습니다.
- 같은 서버에서 여러 agent를 띄울 때는 `name`, `container_name`, `workdir`를 모두 다르게 둡니다.
- `docker compose -p <name>`도 같은 역할을 하지만, 여기서는 `.env`로 관리하려고 compose 파일의 `name:`을 사용합니다.

## 파일 구조

```text
jenkins/
├── docker-compose-jenkins-controller.yml      # controller 전용 compose
├── docker-compose-jenkins-builder-agent.yml   # builder agent 전용 compose
├── docker-compose-jenkins-deploy-agent.yml    # deploy agent 전용 compose
├── docker-compose-jenkins-deploy-agent.trading-desk-fence.yml  # backend-prod-agent 에만 더하는 trading-desk 배포 펜스 마운트(#72)
├── jenkins-controller.Dockerfile              # controller 이미지
├── jenkins-builder-agent.Dockerfile           # builder agent 이미지
├── jenkins-deploy-agent.Dockerfile            # deploy agent 이미지
├── docker-entrypoint-jenkins.sh               # controller 시작 스크립트
├── docker-entrypoint-jenkins-agent.sh         # builder/deploy agent 공통 시작 스크립트
├── install-jenkins.sh                         # controller 실행
├── install-jenkins-builder.sh                 # builder agent 실행
├── install-jenkins-agent.sh                   # deploy agent 실행
├── .env.example                               # 환경변수 예시
└── README.md
```

agent 시작 스크립트는 공통으로 사용합니다. Jenkins inbound agent 실행, Docker socket group 동기화, workdir 권한 정리는 동일하고, 캐시 준비만 `JENKINS_AGENT_CACHE_PROFILE`로 `builder`/`deploy`를 나눕니다.

## 환경변수

실행 전에 `.env`를 준비합니다.

```bash
cd jenkins
cp .env.example .env
```

controller 주요 값:

| 변수 | 설명 | 예시 |
| --- | --- | --- |
| `JENKINS_WEB_PORT` | Jenkins Web UI 외부 포트 | `49999` |
| `JENKINS_AGENT_PORT` | inbound agent 연결 포트 | `50000` |
| `JENKINS_CONTROLLER_PROJECT_NAME` | controller compose project name | `jenkins-controller` |
| `JENKINS_CONTROLLER_IMAGE` | controller 이미지 이름 | `jenkins-controller:latest` |
| `JENKINS_CONTROLLER_CONTAINER_NAME` | controller 컨테이너 이름 | `jenkins-controller` |
| `JENKINS_CONTROLLER_HOME` | Jenkins home bind mount 경로 | `./jenkins-home` |
| `JENKINS_CONTROLLER_JAVA_OPTS` | controller JVM 옵션 | `"-Xms256m -Xmx1536m -Duser.timezone=Asia/Seoul"` |
| `JENKINS_CONTROLLER_MEM_LIMIT` / `JENKINS_CONTROLLER_CPUS` | controller 상한 | `2560m` / `2.0` |

builder 주요 값:

| 변수 | 설명 | 예시 |
| --- | --- | --- |
| `JENKINS_URL` | agent가 접근할 controller 주소 | `http://<controller-private-ip>:49999` |
| `JENKINS_BUILDER_NAME` | Jenkins UI에 등록한 builder **node** 이름 (컨테이너명과 다름) | `ai-host-builder` |
| `JENKINS_BUILDER_SECRET` | Jenkins가 발급한 node secret | Jenkins UI 발급값 |
| `JENKINS_BUILDER_PROJECT_NAME` | builder compose project name | `jenkins-builder-agent` |
| `JENKINS_BUILDER_IMAGE` | builder 이미지 이름 | `jenkins-builder-agent:latest` |
| `JENKINS_BUILDER_CONTAINER_NAME` | builder 컨테이너 이름 | `jenkins-builder-agent` |
| `JENKINS_BUILDER_WORKDIR` | builder 작업공간 | `./jenkins-builder-agent` |
| `JENKINS_BUILDER_MEM_LIMIT` / `JENKINS_BUILDER_CPUS` | 20B API 동거 시 builder 상한 | `3g` / `4.0` |
| `JENKINS_BUILDER_PIDS_LIMIT` | builder 프로세스 상한 | `1024` |
| `JENKINS_BUILDER_GRADLE_OPTS` | Gradle worker와 daemon 제한 | `-Dorg.gradle.workers.max=2 -Dorg.gradle.daemon=false` |

deploy 주요 값:

| 변수 | 설명 | 예시 |
| --- | --- | --- |
| `JENKINS_URL` | agent가 접근할 controller 주소 | `http://<controller-private-ip>:49999` |
| `JENKINS_DEPLOY_AGENT_NAME` | Jenkins UI에 등록한 deploy node 이름 | `backend-dev-agent` |
| `JENKINS_DEPLOY_AGENT_SECRET` | Jenkins가 발급한 node secret | Jenkins UI 발급값 |
| `JENKINS_DEPLOY_AGENT_PROJECT_NAME` | deploy compose project name | `backend-dev-agent` |
| `JENKINS_DEPLOY_AGENT_IMAGE` | deploy 이미지 이름 | `jenkins-deploy-agent:latest` |
| `JENKINS_DEPLOY_AGENT_CONTAINER_NAME` | deploy 컨테이너 이름 | `backend-dev-agent` |
| `JENKINS_DEPLOY_AGENT_WORKDIR` | deploy 작업공간 | `backend-dev-agent` |

`.env`는 secret을 포함하므로 Git에 커밋하지 않습니다. `JENKINS_BUILDER_SECRET`, `JENKINS_DEPLOY_AGENT_SECRET`은 직접 정하는 비밀번호가 아니라 Jenkins UI에서 node 생성 후 표시되는 값입니다.

## 실행

controller:

```bash
cd jenkins
sh install-jenkins.sh
```

직접 실행:

```bash
docker compose --env-file .env -f docker-compose-jenkins-controller.yml up -d --build
```

builder agent:

```bash
cd jenkins
sh install-jenkins-builder.sh
```

직접 실행:

```bash
docker compose --env-file .env -f docker-compose-jenkins-builder-agent.yml up -d --build
```

빌더 이미지의 Compose는 v5.8.1과 아키텍처별 SHA-256으로 고정합니다. 결제 키 검증 테스트는 비어 있는 `DOCKER_CONFIG`로 `docker compose config --no-env-resolution`을 실행하므로, 새 이미지의 시스템 플러그인에서 이 옵션을 사용할 수 있어야 합니다.

빌더 교체 전에 후보 이미지를 Jenkins 사용자로 검사합니다. 진행 중인 빌드가 끝나면 현재 이미지에 롤백용 태그를 붙입니다.

```sh
builder_id=$(docker compose --env-file .env -f docker-compose-jenkins-builder-agent.yml ps -q jenkins-builder-agent)
rollback_image="jenkins-builder-agent:rollback-$(date +%Y%m%d%H%M)"
docker tag "$(docker inspect -f '{{.Image}}' "$builder_id")" "$rollback_image"
```

교체 후 문제가 생기면 동일 프로젝트와 캐시 볼륨을 사용해 복구합니다.

```sh
JENKINS_BUILDER_IMAGE="$rollback_image" docker compose --env-file .env \
  -f docker-compose-jenkins-builder-agent.yml up -d --no-build --pull never jenkins-builder-agent
```

이전 이미지의 Compose 버전이 오래됐으면 복구한 빌더의 시스템 플러그인과 `--no-env-resolution` 지원을 확인한 뒤 결제 잡을 재개합니다. 기존 컨테이너에 수동으로 적용한 플러그인은 이전 이미지 태그에 포함되지 않습니다.

```sh
docker run --rm --network none --user jenkins --entrypoint env <후보-이미지> \
  -i PATH=/usr/local/bin:/usr/bin:/bin DOCKER_CONFIG=/tmp docker compose version
```

deploy agent:

```bash
cd jenkins
sh install-jenkins-agent.sh                    # ./.env 사용
sh install-jenkins-agent.sh .env.frontend-dev  # 한 호스트에 둘 이상 둘 때
```

직접 실행:

```bash
docker compose --env-file .env.frontend-dev -f docker-compose-jenkins-deploy-agent.yml up -d --build
```

`.env` 와 `.env.*` 는 모두 `.gitignore` 에 걸려 있습니다(`.env.example` 만 예외). secret 이 들어가므로 커밋하지 않습니다.

## 노드/라벨 배치

**빌더는 공유하고, deploy agent 는 backend/frontend 로 나눕니다.** 둘의 판단 근거가 다릅니다.

| Jenkins 노드명 | 실제 서버 | Jenkins 라벨 | 역할 | 상태 |
| --- | --- | --- | --- | --- |
| `ai-host-builder` | ollama-01 (`192.168.0.10`) | `builder` `builder-backend` `builder-frontend` | Gradle build/test, Next.js install/build | 기동 중 — **`builder-frontend` 라벨 추가 필요** |
| ~~`backend-1-builder`~~ | backend-1 (`192.168.0.13`, aarch64) | ~~`builder-frontend-arm64`~~ | (내림) commerce-foundry 프론트 dev 빌드는 공용 x86 빌더가 arm64 sharp 를 함께 넣어 만든다(앱 레포 #618 · #619) | **2026-12-06 내림(#58)** — 노드 삭제, 컨테이너 `down`. 노드 설정 백업은 backend-1 `~/infra/jenkins/backend-1-builder.node-config.bak-20261206.xml`, 캐시 볼륨(`backend-1-builder_*`)은 남겨 둠 |
| `backend-dev-agent` | main-server (`192.168.0.11`) | `deploy-backend-dev` | 백엔드 dev compose 배포 | 기동 중 |
| `frontend-dev-agent` | main-server (`192.168.0.11`) | `deploy-frontend-dev` | 프론트 dev compose 배포 | 기동 중 (2026-09-03 `docker ps` 확인) |
| `backend-dev2-agent` | backend-1 (`192.168.0.13`) | `deploy-backend-dev2` | 백엔드 dev 2 compose 배포 | 기동 중 (2026-11-01 `Connected` 확인, commerce-foundry dev) |
| `frontend-dev2-agent` | backend-1 (`192.168.0.13`) | `deploy-frontend-dev2` | 프론트 dev 2 compose 배포 (2026-10-23 신설, commerce-foundry) | 기동 중 (2026-11-01 `Connected` 확인) |
| `backend-prod-agent` | backend-server (`192.168.0.9`) | `deploy-backend-prod` | 백엔드 prod compose 배포 | 기동 중 (2026-10-10 `Connected` 확인) |
| `frontend-prod-agent` | backend-server (`192.168.0.9`) | `deploy-frontend-prod` | 프론트 prod compose 배포 | 기동 중 (2026-10-10 `Connected` 확인) |

2026-10-01 에 backend-1 이 prod 에서 dev 서버 2 로 바뀌었습니다(루트 `README.md` §1). prod agent 두 개는 기동된 적이 없어 옮길 컨테이너는 없고, 띄울 위치만 백엔드 prod 전용으로 새로 들인 미니PC 로 바꿨습니다. 라벨은 그대로입니다. 미니PC 는 2026-10-10 에 `backend-server`(`192.168.0.9`)로 세팅했고 `backend-prod-agent` 를 띄웠습니다. `frontend-prod-agent` 도 같은 호스트에 둡니다(혼디가개 프론트 prod, 2026-10-10 결정).

`backend-dev2-agent` 는 역할 · 호스트 기준 이름이라 특정 프로젝트 전용이 아닙니다. backend-1 에 올리는 dev 백엔드(commerce-foundry · sneezecast)가 함께 쓰고, 프로젝트는 멀티브랜치 잡과 배포 lock 으로 나뉩니다. 프론트 dev 는 commerce-foundry(storefront · admin)가 backend-1 에 올라가 `frontend-dev2-agent`(라벨 `deploy-frontend-dev2`)를 같은 방식으로 더했습니다(2026-10-23).

backend-1 의 `~/infra/jenkins` 는 2026-10-23 에 레포 정본으로 다시 맞췄습니다(이전 사본 `~/infra/jenkins.bak.20261023145133`). 기동 순서: Jenkins UI 에서 노드 `backend-dev2-agent`(라벨 `deploy-backend-dev2`) · `frontend-dev2-agent`(라벨 `deploy-frontend-dev2`) 생성 → 각 secret 을 `.env.backend-dev2` · `.env.frontend-dev2` 의 `JENKINS_DEPLOY_AGENT_SECRET` 에 기입 → `sh install-jenkins-agent.sh .env.backend-dev2` · `sh install-jenkins-agent.sh .env.frontend-dev2`.

노드명은 컨테이너명과 다릅니다. 빌더의 컨테이너명은 `jenkins-builder-agent` 이고 **노드명은 `ai-host-builder`** 입니다(`.env` 의 `JENKINS_BUILDER_NAME`). agent secret 이 노드명으로 발급되므로 이 값을 바꾸면 secret 도 다시 받아야 합니다.

**빌더를 공유하는 이유** — `jenkins-builder-agent.Dockerfile` 에 Java 21, Node.js 24(2026-11-01 22 → 24, #48), `pnpm` 이 모두 들어 있고, Gradle/pnpm 캐시가 named volume 으로 붙어 있습니다. 프론트 전용 빌더를 새로 띄우면 compose project 이름이 달라져 **캐시 볼륨이 분리되고 콜드 빌드가 매번 느려집니다.** 라벨만 추가하는 것으로 충분합니다.

**deploy agent 를 나누는 이유** — 하는 일은 같지만(`tar` 전개 + `docker compose up` + health check) 운영상 분리가 낫습니다.

- 담당이 갈립니다. 백엔드/인프라와 프론트를 다른 사람이 보는 구조에서, 한쪽 agent 를 재시작하거나 조사하는 일이 다른 쪽 배포를 건드리지 않습니다.
- executor 경합이 없습니다. 노드를 공유하면 executor 를 2 이상으로 올려야 백엔드·프론트 배포가 서로 기다리지 않습니다.
- 로그가 섞이지 않아 "어느 배포가 실패했는지" 추적이 쉽습니다.
- 비용은 컨테이너당 약 150MB 입니다. main-server 는 available 4.7Gi, backend-1 은 6.4Gi 라 부담이 없습니다.

한 호스트에 deploy agent 를 둘 이상 두므로 **env 파일을 나눠서 관리합니다.** `install-jenkins-agent.sh` 에 env 파일 경로를 인수로 넘길 수 있습니다.

```bash
# main-server 에서
sh install-jenkins-agent.sh .env.backend-dev
sh install-jenkins-agent.sh .env.frontend-dev

# backend-1(192.168.0.13) 에서
sh install-jenkins-agent.sh .env.backend-dev2

# backend-server(192.168.0.9) 에서 — 2026-10-10 기동
sh install-jenkins-agent.sh .env.backend-prod
sh install-jenkins-agent.sh .env.frontend-prod
```

env 파일마다 `JENKINS_DEPLOY_AGENT_NAME` / `_PROJECT_NAME` / `_CONTAINER_NAME` / `_WORKDIR` 를 서로 다르게 둬야 컨테이너와 작업 디렉터리가 충돌하지 않습니다.

**혼디가개(hondigagae) 잡은 이 agent 들을 그대로 공유합니다.** 새 agent 를 띄우지 않고 멀티브랜치 잡
`hondigagae-{service-discovery,api-gateway,auth-service,tour-service,plan-service,ai-service,batch-service}` 와
`hondigagae-frontend-web` 을 만들 때 노드 라벨은 BossPickSeoul 과 같게 두고, credential 만
`hondigagae-vault-role-id` / `hondigagae-vault-secret-id` 로 바꿉니다 (`vault/README.md` 혼디가개 절).
배포 lock 은 `hondigagae-backend-deploy` / `hondigagae-frontend-deploy` 로 분리되어 BossPickSeoul 배포와 서로 막지 않습니다.

deploy agent 컨테이너 안의 `$HOME` 은 `/home/jenkins` 입니다. 파이프라인이 만드는 배포 디렉터리는 그 안에 생기지만,
compose 의 **바인드 마운트**(혼디가개 batch 의 `BATCH_DATA_DIR` 등)는 `/var/run/docker.sock` 을 통해 호스트 데몬이
해석하므로 Vault 에는 **호스트 경로**를 적어야 합니다.

> **아키텍처 주의** — 빌더가 도는 ollama-01 은 x86_64(Ryzen 7 8845HS)이고, 배포 대상 main-server / backend-1 / storage 는 모두 aarch64 입니다(prod 용 미니PC `backend-server` 는 빌더와 같은 x86_64 입니다). 백엔드는 JAR 이라 무관하지만, 프론트는 빌더에서 만든 `.next/standalone` 을 arm64 호스트에서 실행합니다. 네이티브 모듈(commerce-foundry 의 sharp)은 빌더가 배포 호스트 아키텍처용 바이너리를 함께 설치하고(`pnpm install --cpu=x64 --cpu=arm64`), 배포 단계가 "배포 호스트용 sharp 바이너리가 묶음에 있는가"를 검사합니다(앱 레포 #618). 그래서 arm64 전용 빌더는 두지 않습니다(2026-12-06 `backend-1-builder` 내림, #58).

### IaC 로 관리되는 범위

이 디렉터리가 커버하는 것과 그렇지 않은 것이 나뉩니다. 헷갈리면 "왜 코드에 라벨이 없지" 하고 찾게 됩니다.

| 항목 | 관리 방식 |
| --- | --- |
| agent 컨테이너(이미지·볼륨·환경변수·실행) | **IaC** — `docker-compose-jenkins-*.yml` + `.env` + `install-*.sh` |
| agent 이름 / 워크디렉터리 / compose project 이름 | **IaC** — `.env` 의 `JENKINS_*` 값 |
| Jenkins **노드 생성** | Jenkins UI 수작업 |
| Jenkins **노드 라벨** | Jenkins UI 수작업 |
| 노드 secret | Jenkins UI 에서 노드 생성 후 발급된 값을 `.env` 에 붙여넣기 |
| 잡(멀티브랜치 파이프라인) 정의 | 애플리케이션 레포의 `Jenkinsfile-*` (파라미터·게이트는 코드) |
| 잡 생성 자체 | Jenkins UI 수작업 |

inbound agent 방식이라 **컨트롤러에 노드가 먼저 있어야 컨테이너가 접속할 수 있습니다.** 그래서 순서는 항상 `Jenkins UI 에서 노드 생성(라벨 지정) → secret 복사 → .env 기입 → install 스크립트`입니다. `backend-dev2-agent` 도 같습니다 — 노드 `backend-dev2-agent` 를 라벨 `deploy-backend-dev2` 로 만들고, backend-1 에서 `.env.deploy-agent.example` 을 `.env.backend-dev2` 로 복사해 이름 4개와 secret 을 채운 뒤 `sh install-jenkins-agent.sh .env.backend-dev2` 를 실행합니다.

노드와 잡까지 코드로 관리하려면 `configuration-as-code`(JCasC) + `job-dsl` 플러그인을 도입해 컨트롤러에 `CASC_JENKINS_CONFIG` 를 주입하는 방식이 있습니다. 지금은 도입하지 않았습니다(controller Dockerfile 에 플러그인 설치 단계가 없습니다). 노드가 3개뿐이라 관리 비용보다 도입 비용이 큽니다. **그래서 위 노드/라벨 표가 사실상의 정본입니다 — 라벨을 바꾸면 이 표를 함께 갱신합니다.**

같은 deploy compose를 여러 번 쓰려면 각 agent별 `.env`에서 아래 값을 다르게 둡니다.

```env
JENKINS_DEPLOY_AGENT_NAME=backend-prod-agent
JENKINS_DEPLOY_AGENT_PROJECT_NAME=backend-prod-agent
JENKINS_DEPLOY_AGENT_CONTAINER_NAME=backend-prod-agent
JENKINS_DEPLOY_AGENT_WORKDIR=backend-prod-agent
```

## Pipeline 예시

```groovy
pipeline {
  agent none

  stages {
    stage('Backend Build') {
      agent { label 'builder-backend' }
      steps {
        sh './gradlew clean test bootJar'
      }
    }

    stage('Backend Dev Deploy') {
      agent { label 'deploy-backend-dev' }
      steps {
        sh 'docker compose pull'
        sh 'docker compose up -d'
      }
    }
  }
}
```

## 점검

Compose 문법 확인:

```bash
docker compose --env-file .env -f docker-compose-jenkins-controller.yml config
docker compose --env-file .env -f docker-compose-jenkins-builder-agent.yml config
docker compose --env-file .env -f docker-compose-jenkins-deploy-agent.yml config
```

로그 확인:

```bash
docker logs -f jenkins-controller
docker logs -f jenkins-builder-agent
docker logs -f backend-dev-agent
```

Docker socket 권한 확인:

```bash
docker exec jenkins-builder-agent id
docker exec jenkins-builder-agent docker ps
```

PID 1 과 프로세스 수 확인:

```bash
docker exec jenkins-builder-agent cat /proc/1/comm        # tini 여야 합니다
docker stats --no-stream jenkins-builder-agent            # PIDS 가 수만 단위로 늘어 있으면 누수
docker exec jenkins-builder-agent sh -c 'cat /sys/fs/cgroup/pids.max /sys/fs/cgroup/pids.current'
```

## 장애 기록

### checkout 이 `.git` 손상 + `unable to create native thread` 로 실패 (2026-09-28)

증상: 모든 잡이 `checkout scm` 에서 `Workspace has a .git repository, but it appears to be corrupt`
와 `java.lang.OutOfMemoryError: unable to create native thread` 로 실패합니다.
`.git` 은 멀쩡합니다. git 프로세스를 띄우지 못해 Jenkins 가 손상으로 오판한 것입니다.

원인: agent 이미지에 `tini` 가 설치돼 있었지만 `ENTRYPOINT` 에서 쓰지 않았습니다. entrypoint 가
`jenkins-agent`(java) 로 `exec` 하므로 java 가 PID 1 이 되었고, 빌드가 남긴 고아 프로세스를
아무도 거두지 않았습니다. 3개월 무중단 운영 끝에 `pids.current 37586 / pids.max 37590` 에 닿았습니다.
메모리는 여유가 있었습니다(에이전트 1.7GiB, 호스트 available 23GiB).

조치: 두 agent Dockerfile 의 `ENTRYPOINT` 를 controller 와 같이 `/usr/bin/tini --` 로 감쌌습니다.
이미지를 다시 빌드해야 반영됩니다.

```bash
# 진행 중인 빌드가 없는지 Jenkins UI 에서 확인한 뒤
sh install-jenkins-builder.sh    # = compose up -d --build
docker exec jenkins-builder-agent cat /proc/1/comm   # tini
```

deploy agent 도 각 서버에서 같은 방식으로 다시 빌드합니다.

## commerce-foundry 잡 (2026-11-01)

- 폴더 `commerce-foundry` 아래 멀티브랜치 잡 9개 — 백엔드 `commerce-foundry-{service-discovery,api-gateway,auth-service,product-service,order-service,payment-service,delivery-service}`,
  프론트 `commerce-foundry-{storefront,admin}`. Script Path 는 `Jenkinsfile-<module>`. operations-service 잡은 앱 레포 #212 뒤에 더합니다.
- 소스 설정은 앱 레포 `backend/docs/jenkins-cicd-guide.md` §3 을 따릅니다 — 모든 브랜치 발견, origin PR(merge) 발견, **fork PR 발견 없음**(공개 저장소),
  `main develop PR-*` 만, **Suppress automatic SCM triggering**(첫 인덱싱이 브랜치마다 빌드를 띄우지 않게), GitHub App `github-app-followfollowme-jenkins`.
- Vault credential 은 폴더 범위(`vault/README.md` commerce-foundry 절). 전역 env `VAULT_ADDR` 를 이 프로젝트 때문에 추가했습니다.
- 첫 배포는 이전 성공 빌드가 없어 자동 배포하지 않습니다 — 잡의 `develop` 에서 **Build with Parameters → `FORCE_DEPLOY=true`** 로
  service-discovery → api-gateway → auth → product · delivery → order · payment → storefront · admin 순서로 실행합니다.

## trading-desk 잡 (#70, 2026-11-20 문서 — 잡 등록 전)

- 개인 도구 trading-desk(앱 레포 `shindonggeun/trading-desk`, **공개**)도 위 agent 를 그대로 공유합니다. 새 agent 를 띄우지 않습니다.
  - CI 대기: `builder` 라벨(ai-host-builder). 배포: 백엔드 `deploy-backend-prod`(backend-prod-agent), 웹 `deploy-frontend-prod`(frontend-prod-agent) — 둘 다 backend-server `.9`.
  - 이미지는 deploy agent 가 그 호스트에서 빌드합니다(레지스트리 없음, 다른 프로젝트와 같음). 배포 lock 은 `trading-desk-prod-deploy` 하나(백엔드 · 웹이 차례로).
- 폴더 `trading-desk` 아래 멀티브랜치 잡 2개 — `trading-desk-backend`(Script Path `Jenkinsfile-backend`) · `trading-desk-web`(Script Path `Jenkinsfile-web`).
  - **develop 만**(Filter by name `develop`), **PR 발견 없음**(origin · fork 모두) — 공개 저장소라 fork 의 Jenkinsfile 이 운영 agent(docker 소켓)에서 돌면 안 됩니다.
  - develop push 가 빌드를 띄워야 자동 배포가 됩니다. "Suppress automatic SCM triggering" 은 켜지 않습니다(켜야 하면 인덱싱에만). webhook 이 안 닿으면 주기 스캔 2분.
  - 파이프라인이 GitHub Actions `ci` 성공을 기다린 뒤에만 배포하고, 확인이 실패하면 직전 이미지로 되돌립니다(앱 레포 `docs/deploy.md` 2절).
- credential 은 폴더 범위 — `trading-desk-vault-role-id` · `trading-desk-vault-secret-id`(Secret text, `vault/README.md` trading-desk 절),
  `trading-desk-github`(Username with password: fine-grained PAT, 그 저장소 Contents · Actions · Metadata 읽기만. 홈랩 GitHub App 을 설치할 수 있으면 그 App credential).
  전역 env `VAULT_ADDR` 를 씁니다(commerce-foundry 때 추가).
- 첫 배포는 develop 에서 **Build with Parameters → `FORCE_DEPLOY=true`** 로 백엔드 → 웹. 그다음 `ROLLBACK_DRILL=true` 로 되돌림을 한 번 시험합니다.

### trading-desk 배포 펜스 (#72, 2026-12-02)

trading-desk 백엔드 역할별 배포(api · collector · analyst 중 바뀐 것만 교체)는 Jenkins 잡과 손 배포(ssh)가 backend-server 의
`/var/lib/trading-desk/deploy-fence` 를 **같은 경로 · 같은 UID** 로 `flock` 해 서로를 직렬화합니다. agent 안의 Jenkins 프로세스는
`jenkins`(uid 1000)로 돌고, 호스트 ssh 계정 `followfollowme` 도 uid 1000 이라 둘이 같은 소유자입니다.

1. 호스트에 디렉터리를 만듭니다(배포 계정에 비밀번호 없는 sudo 가 없어 docker 로 만듭니다).

   ```bash
   docker run --rm --entrypoint sh -v /var/lib:/host-var-lib jenkins-deploy-agent:latest -c \
     'mkdir -p /host-var-lib/trading-desk/deploy-fence && chown 1000:1000 /host-var-lib/trading-desk/deploy-fence && chmod 700 /host-var-lib/trading-desk/deploy-fence'
   ```

2. `backend-prod-agent` 만 override 를 더해 다시 띄웁니다. 다른 agent 는 기본 compose 그대로입니다. 실행 중인 빌드가 없을 때 합니다.

   ```bash
   cd ~/infra/jenkins
   docker compose --env-file .env.backend-prod -f docker-compose-jenkins-deploy-agent.yml \
     -f docker-compose-jenkins-deploy-agent.trading-desk-fence.yml config -q
   docker compose --env-file .env.backend-prod -f docker-compose-jenkins-deploy-agent.yml \
     -f docker-compose-jenkins-deploy-agent.trading-desk-fence.yml up -d
   ```

3. 확인: `docker exec -u jenkins backend-prod-agent stat -c '%a %u' /var/lib/trading-desk/deploy-fence` → `700 1000`, Jenkins 노드 Connected.

되돌리기: override 없이 기본 compose 로 `up -d` 하면 마운트가 빠집니다. 그 전에 Jenkins 전역 env `TD_SPLIT_JOBS_ENABLED` 를 지우고
펜스 아래 `active` 인계가 없는지 확인합니다(앱 레포 `deploy/jenkins/README.md` "중단된 릴리스").

## content-foundry 잡 (#127)

- 앱 레포 `shindonggeun/content-foundry`(**공개**). trading-desk 와 같은 agent 를 함께 쓴다 — API `deploy-backend-prod`, 화면 `deploy-frontend-prod`, CI 확인 `builder`.
- 폴더 `content-foundry` 아래 멀티브랜치 잡 2개 — `content-foundry-api`(Script Path `Jenkinsfile-api`) · `content-foundry-web`(Script Path `Jenkinsfile-web`).
  - 소스는 **GitHub Branch Source**의 원본 저장소 `shindonggeun/content-foundry`다. **`main`만** 발견하며 PR·포크·태그 발견은 사용하지 않는다.
  - 원본 저장소의 push webhook은 HTTPS와 SHA-256 서명 검증을 사용한다. `CF_AUTO_DEPLOY=true`이면 `main`의 push 이벤트가 자동 배포를 시작한다. 인덱싱만 시작 원인인 실행은 `NOT_BUILT`로 끝난다.
  - 최신 `main`과 CI 결과를 확인하고, lock 안에서 적용 예정 SHA를 다시 대조한다. 배포 대상 변경이 없거나 이미 적용한 SHA는 교체를 생략한다.
- Vault credential은 폴더 범위의 `content-foundry-vault-role-id`와 `content-foundry-vault-secret-id`다. 웹훅 서명용 값은 Jenkins Credentials에 두고, 배포 lock은 `content-foundry-prod-deploy`를 사용한다.
- 공유 컨트롤러의 **GitHub API usage**는 한도에 가까울 때 대기하는 `ThrottleOnOver`다. 이전 정책으로 되돌릴 때는 `ThrottleForNormalize`를 선택한다.
- 자동 배포를 멈추려면 `CF_AUTO_DEPLOY`를 해제하고 해당 작업의 대기열을 확인한다. 이미 교체를 시작한 빌드는 기동 확인과 복귀까지 마치게 한다. 버전 간 호환이 필요한 수동 배포는 API → 화면 순서로 진행하며, `ROLLBACK_DRILL`로 복귀를 시험할 수 있다.
- 운영 검증은 [Content Foundry #350](https://github.com/shindonggeun/content-foundry/issues/350)과 [배포 절차](https://github.com/shindonggeun/content-foundry/blob/main/docs/infra-integration.md#jenkins로-배포)에 기록한다.
