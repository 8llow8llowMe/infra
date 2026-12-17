# MySQL Workbench 원격 접속

외부에서 MySQL을 확인할 때는 Workbench의 SSH 터널을 사용한다. SSH 접속 주소로 관리용 DNS 이름을 사용할 수 있다.

## Workbench 연결 설정

Workbench에서 새 연결을 만들고 다음 항목을 설정한다. MySQL이 SSH 서버와 같은 호스트에서 TCP 3306을 사용하는 구성을 기준으로 한다.

| 항목 | 설정 |
| --- | --- |
| Connection Method | `Standard TCP/IP over SSH` |
| SSH Hostname | `<SSH 호스트명>:<SSH 포트>` |
| SSH Username | 관리용 SSH 계정 |
| SSH Key File | 로컬에 보관한 SSH 개인키 파일 |
| MySQL Hostname | `127.0.0.1` |
| MySQL Server Port | `3306` |
| Username | MySQL 계정. 조회 용도에는 필요한 스키마에 한정된 읽기 전용 계정을 사용한다. |

`127.0.0.1`은 SSH 서버 기준이다. 처음 접속할 때는 SSH 서버 키 지문을 확인하고, Workbench의 `Test Connection`으로 접속과 MySQL 인증을 확인한다.

SSH 연결과 필요한 조회가 확인되면 공유기의 외부 MySQL 포트포워딩을 제거한다. 외부 네트워크에서 Workbench 접속이 계속 되는지 다시 확인한다.

## Nginx TCP 프록시

MySQL은 Nginx의 `stream`으로 TCP 포워딩할 수 있다. 외부에 해당 TCP 포트를 열면 그 포트로 MySQL에 접근할 수 있으므로, 개인 관리용 접속은 위 SSH 터널을 사용한다.

- [MySQL Workbench의 SSH 연결 설정](https://dev.mysql.com/doc/workbench/en/wb-mysql-connections-methods-ssh.html)
- [Nginx TCP 프록시 문서](https://nginx.org/en/docs/stream/ngx_stream_proxy_module.html)
