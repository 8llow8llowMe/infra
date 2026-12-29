ARG SCAN_LAB_IMAGE

FROM docker.io/library/golang@sha256:8bee1901f1e530bfb4a7850aa7a479d17ae3a18beb6e09064ed54cfd245b7191 AS png-validator
ENV CGO_ENABLED=0 GOTOOLCHAIN=local GO111MODULE=off GOFLAGS=-p=2 GOMAXPROCS=2
WORKDIR /src
COPY png-validator/ ./
RUN go test ./... && go build -trimpath -o /png-validator .

FROM ${SCAN_LAB_IMAGE}

COPY --chmod=0644 scan_object.py /opt/scan-lab/scan_object.py
COPY --from=png-validator /png-validator /opt/scan-lab/png-validator
