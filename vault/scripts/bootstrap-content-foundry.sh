#!/usr/bin/env sh
# content-foundry 용 Vault 정책과 AppRole 을 구성합니다. 여러 번 실행해도 됩니다(멱등). (#127)
# kv 값은 만들지 않습니다 — kv put 은 secret 전체를 덮어씁니다. 앱은 Vault 를 직접 읽지 않습니다(env 로만 받음).
#
# 사용 (root 토큰을 명령 인자 · 셸 history 에 남기지 않습니다):
#   read -rs VAULT_TOKEN && export VAULT_TOKEN
#   docker exec -e VAULT_TOKEN -e VAULT_UI_USERNAME=<UI 계정> vault sh /vault/scripts/bootstrap-content-foundry.sh
#   unset VAULT_TOKEN

set -eu

if ! vault token lookup >/dev/null 2>&1; then
  echo "ERROR: Vault token 이 없거나 유효하지 않습니다. VAULT_TOKEN 을 넘기세요." >&2
  exit 1
fi

if ! vault token capabilities sys/policies/acl/jenkins-content-foundry 2>/dev/null | grep -Eq '(^| )sudo( |$)|(^| )update( |$)|root'; then
  echo "ERROR: 현재 token 에는 policy 를 갱신할 권한이 없습니다. root 또는 관리자 token 으로 실행하세요." >&2
  exit 1
fi

vault policy write jenkins-content-foundry /vault/policies/jenkins-content-foundry.hcl
vault policy write ui-content-foundry /vault/policies/ui-content-foundry.hcl

# 파이프라인은 env 를 한 번 읽고 바로 토큰을 폐기합니다
vault write auth/approle/role/jenkins-content-foundry \
  token_policies="jenkins-content-foundry" \
  token_ttl="10m" \
  token_max_ttl="30m" \
  secret_id_ttl="0" \
  secret_id_num_uses="0"

# 기존 UI 계정에 정책을 더합니다. 기존 정책과 비밀번호는 그대로 둡니다
if [ -n "${VAULT_UI_USERNAME:-}" ]; then
  current="$(vault read -field=token_policies "auth/userpass/users/${VAULT_UI_USERNAME}" | tr -d '[]' | tr ' ' ',')"
  case ",${current}," in
    *,ui-content-foundry,*) echo "UI 계정에 이미 ui-content-foundry 가 있습니다." ;;
    *) vault write "auth/userpass/users/${VAULT_UI_USERNAME}/policies" policies="${current:+${current},}ui-content-foundry" ;;
  esac
fi

echo "content-foundry Vault 구성이 완료되었습니다."
