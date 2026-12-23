# 개발 검사 Worker용 ClamAV 서명 스냅샷

FreshClam이 갱신하는 DB와 검사 프로세스가 쓰는 DB를 분리한다. 갱신에 성공하면 필수 DB 세트와 daily 작성 시각을 확인하고, 읽기 전용 마운트에서 무해한 파일의 검사까지 통과한 후보를 `current`로 연결한다. 새 후보가 검증을 통과할 때까지 이전 연결을 유지한다. [ClamAV 공식 서명 갱신 절차](https://docs.clamav.net/manual/Usage/SignatureManagement.html)

## 개발 호스트

Docker와 Python 3.10 이상이 있는 Linux에서 전용 계정으로 실행한다. 루트 디렉터리는 권한 0700으로 만든다. 스크립트가 사용하는 공식 이미지는 [자원 실측](../scan-lab/README.md)과 같은 다이제스트다.

```bash
docker pull docker.io/clamav/clamav@sha256:46eb6eaa5c37f92e472b9347090a5bb09f6d2ed57a0fce36af0843ddea98eddd
root="$HOME/.local/share/multipart-scanner-db"
mkdir -m 700 "$root"
python3 security-gateway/scanner-signatures/snapshot.py refresh "$root"
python3 security-gateway/scanner-signatures/snapshot.py check "$root"
```

- `updater/`는 FreshClam 전용 쓰기 경로다. 공식 이미지에서 초기 DB를 복사한 뒤 FreshClam이 관리한다. 갱신 간격과 CDN 백오프에 쓰는 상태 파일을 유지한다. 갱신 인스턴스는 잠금으로 하나만 실행한다. [FreshClam 갱신·오류 대응](https://docs.clamav.net/faq/faq-freshclam.html)
- `snapshots/db-*/`는 검사 전용 사본이다. 검사 프로세스는 매 작업 직전에 `check`가 반환한 JSON의 `path`를 읽기 전용으로 마운트한다. 경로를 한 번 결정하고 같은 작업에서 계속 사용한다. 서명 확인과 파일 검사는 네트워크가 차단된 컨테이너에서 실행한다.
- `check`는 daily, main, bytecode 중 하나라도 없거나 daily의 작성 시각이 유효 기간을 넘기면 실패한다. 개발 초기 유효 기간은 48시간이며 `--max-age-hours`를 갱신과 검사 양쪽에 같은 값으로 전달할 수 있다. 실패 시 검사 작업은 격리에 남기고 상태를 통과로 기록하지 않는다. 후보를 검증할 때는 ClamAV가 세 DB를 실제로 로딩하는지도 확인한다.
- 갱신 실패 시 마지막 연결을 보존하고 경보를 올린다. 동일한 DB는 기존 스냅샷을 재사용한다. 이전 스냅샷은 해당 경로를 사용하는 작업이 끝난 뒤 정리한다. 자동 정리를 켜기 전에는 스냅샷 저장 공간을 관측한다.

## 2026-12-23 격리 시험

x86 백엔드의 임시 디렉터리와 CPU 1개·메모리 3072 MiB 제한을 사용했다. FreshClam이 공식 배포처에서 daily DB를 `28210 → 28219`로 갱신했다. 후보를 적용할 당시 daily DB 작성 후 18.78시간이 지났고, 읽기 전용 DB를 사용한 무해한 파일 검사가 통과했다.

- 스냅샷이 없거나 시험 유효 기간 1시간을 넘긴 스냅샷은 거부했다. 잘못된 갱신 설정으로 실패를 유도한 뒤에도 검증된 이전 연결을 유지했다.
- 추가 네트워크 갱신 없이 앞서 받은 DB로 같은 버전의 스냅샷 재사용을 확인했다. 시험용 스냅샷의 main DB를 빠뜨린 경우 접근을 거부했고, 새 후보를 검증해 연결을 복구했다.
- 기존 컨테이너 16개의 실행 상태를 시험 전후 대조했다. 시험 디렉터리와 서명 복사본은 정리했다.

이번 시험의 연결 대상은 ClamAV 서명 배포처다. Kafka 검사 요청, MinIO 객체 처리, 앱 상태 전이와 상시 갱신 스케줄은 [Worker 계약](../docs/multipart-application-contract.md)과 [상위 이슈 #84](https://github.com/8llow8llowMe/infra/issues/84)에 남아 있다.
