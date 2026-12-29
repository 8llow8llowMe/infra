#!/usr/bin/env sh
# content-foundry 운영 DB 와 계정 두 개를 만든다. 여러 번 실행해도 된다(멱등). (#127)
#   content_foundry_migrator  DB 소유자. 앱이 뜰 때 Flyway migration 만 한다
#   content_foundry_app       앱이 평소 쓰는 계정. 테이블을 만들거나 지울 수 없다
# 계정을 나누므로 소유자 계정 하나를 만드는 create-project-db.sh 를 쓰지 않는다.
#
#   MIGRATOR_PASSWORD, APP_PASSWORD 환경 변수로만 받는다. 이미 있는 계정이면 그 값으로 다시 맞춘다.
set -eu
: "${MIGRATOR_PASSWORD:?}" "${APP_PASSWORD:?}"
export MIGRATOR_PASSWORD APP_PASSWORD

cd "$(dirname "$0")/.."
superuser=postgres
if [ -f .env ]; then
  superuser=$(sed -n 's/^POSTGRES_SUPERUSER=//p' .env | tail -1)
  superuser=${superuser:-postgres}
fi

docker exec -i -e MIGRATOR_PASSWORD -e APP_PASSWORD postgresql \
  psql -q -v ON_ERROR_STOP=1 -U "$superuser" -d postgres <<'SQL'
\getenv migrator_pw MIGRATOR_PASSWORD
\getenv app_pw APP_PASSWORD
SELECT 'CREATE ROLE content_foundry_migrator' WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'content_foundry_migrator') \gexec
SELECT 'CREATE ROLE content_foundry_app' WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'content_foundry_app') \gexec
ALTER ROLE content_foundry_migrator LOGIN PASSWORD :'migrator_pw';
ALTER ROLE content_foundry_app LOGIN CONNECTION LIMIT 23 PASSWORD :'app_pw';
SELECT 'CREATE DATABASE content_foundry_prod OWNER content_foundry_migrator ENCODING ''UTF8'' TEMPLATE template0'
 WHERE NOT EXISTS (SELECT 1 FROM pg_database WHERE datname = 'content_foundry_prod') \gexec
REVOKE ALL ON DATABASE content_foundry_prod FROM PUBLIC;
GRANT CONNECT ON DATABASE content_foundry_prod TO content_foundry_app;
\connect content_foundry_prod
GRANT USAGE ON SCHEMA public TO content_foundry_app;
ALTER DEFAULT PRIVILEGES FOR ROLE content_foundry_migrator IN SCHEMA public
  GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO content_foundry_app;
ALTER DEFAULT PRIVILEGES FOR ROLE content_foundry_migrator IN SCHEMA public
  GRANT USAGE, SELECT ON SEQUENCES TO content_foundry_app;
SQL
echo "완료: content_foundry_prod"
