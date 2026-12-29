#!/bin/sh
set -eu

script_dir=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
script=$script_dir/scan-product-dev-acls.sh
test_dir=$(mktemp -d)
trap 'rm -f "$test_dir"/docker "$test_dir"/plan "$test_dir"/calls "$test_dir"/expected; rmdir "$test_dir"' EXIT

cat > "$test_dir/docker" <<'EOF'
#!/bin/sh
printf '%s\n' "$*" >> "$ACL_TEST_CALLS"
EOF
chmod +x "$test_dir/docker"
export PATH="$test_dir:$PATH"
export ACL_TEST_CALLS="$test_dir/calls"

sh "$script" plan > "$test_dir/plan"
test ! -e "$ACL_TEST_CALLS"
test "$(wc -l < "$test_dir/plan" | tr -d '[:space:]')" -eq 20

product=commerce-foundry.dev.product
result=$product.multipart-upload-scan-result
request=$product.multipart-upload-scan-requested
assert_line() {
    grep -F -- "$1" "$2" > /dev/null
}

sh "$script" grant kafka-1
assert_line "--add --resource-pattern-type literal --allow-principal User:commerce-foundry-dev-product-service --topic $request --operation Describe --operation Write" "$ACL_TEST_CALLS"
assert_line "--topic $result --operation Describe --operation Read" "$ACL_TEST_CALLS"
assert_line "--topic $result.dlt --operation Describe --operation Write" "$ACL_TEST_CALLS"
assert_line "--topic commerce-foundry.dev.order.order-expired --operation Describe --operation Read" "$ACL_TEST_CALLS"
assert_line "--topic commerce-foundry.dev.order.order-canceled.dlt --operation Describe --operation Write" "$ACL_TEST_CALLS"
assert_line "--topic commerce-foundry.dev.auth.member-withdrawn --operation Describe --operation Read" "$ACL_TEST_CALLS"
assert_line "--topic $product.marketing-trigger --operation Describe --operation Write" "$ACL_TEST_CALLS"
if grep -Eq -- ' --deny-principal |commerce-foundry[.-]prod' "$ACL_TEST_CALLS"; then exit 1; fi
sed 's/ --add / --remove --force /' "$ACL_TEST_CALLS" > "$test_dir/expected"
: > "$ACL_TEST_CALLS"
sh "$script" revoke kafka-1
cmp "$test_dir/expected" "$ACL_TEST_CALLS"

: > "$ACL_TEST_CALLS"
sh "$script" enforce kafka-1
test "$(wc -l < "$ACL_TEST_CALLS" | tr -d '[:space:]')" -eq 6
for topic in "$request" "$request.dlt" "$result" "$result.dlt"; do
    assert_line "--deny-principal User:commerce-foundry-dev --deny-host * --topic $topic --operation Read --operation Write" "$ACL_TEST_CALLS"
done
for group in "$product.multipart-scan-worker" "$result"; do
    assert_line "--deny-principal User:commerce-foundry-dev --deny-host * --group $group --operation Read" "$ACL_TEST_CALLS"
done
sed 's/ --add / --remove --force /' "$ACL_TEST_CALLS" > "$test_dir/expected"
: > "$ACL_TEST_CALLS"
sh "$script" relax kafka-1
cmp "$test_dir/expected" "$ACL_TEST_CALLS"

: > "$ACL_TEST_CALLS"
sh "$script" audit kafka-1
test "$(grep -c -- ' --list --resource-pattern-type match ' "$ACL_TEST_CALLS")" -eq 6
if grep -Eq -- ' --(add|remove) ' "$ACL_TEST_CALLS"; then exit 1; fi
: > "$ACL_TEST_CALLS"
if sh "$script" enforce kafka-prod > /dev/null 2>&1; then exit 1; fi
test ! -s "$ACL_TEST_CALLS"

echo '상품 dev ACL의 부여·격리·복구·감사 범위 확인 완료'
