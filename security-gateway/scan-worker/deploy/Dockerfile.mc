FROM docker.io/library/golang@sha256:8bee1901f1e530bfb4a7850aa7a479d17ae3a18beb6e09064ed54cfd245b7191 AS build

ENV CGO_ENABLED=0 GOTOOLCHAIN=local GOFLAGS=-p=2 GOMAXPROCS=2
ADD --checksum=sha256:29db22500374169a43951c7cef09daf19e7291ea5ba00ac10f321371b0a35b32 https://codeload.github.com/minio/mc/tar.gz/refs/tags/RELEASE.2025-08-13T08-35-41Z /tmp/mc.tar.gz
RUN mkdir /src && tar -xzf /tmp/mc.tar.gz --strip-components=1 -C /src
WORKDIR /src
RUN go build -trimpath -o /mc .

FROM docker.io/library/alpine@sha256:469c9ea410b9215eaee7976ba6c0639039b444be8e5d638f7abbada189971eb2
COPY --from=build /mc /usr/local/bin/mc
RUN test -s /etc/ssl/certs/ca-certificates.crt
ENTRYPOINT ["/usr/local/bin/mc"]
