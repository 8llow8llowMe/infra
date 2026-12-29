# content-foundry(개인용 영상 제작 도구) Jenkins 배포 잡이 운영 env 를 읽는 정책 (#127)
# API · 화면 잡이 같은 저장소 main 에서 돌고 같은 호스트(.9)의 docker 소켓을 쓰므로 AppRole 하나를 함께 씁니다.
# 읽기만 허용하고 목록 · 쓰기는 주지 않습니다.
path "kv/data/content-foundry/backend/prod/env" {
  capabilities = ["read"]
}

path "kv/data/content-foundry/frontend/prod/env" {
  capabilities = ["read"]
}
