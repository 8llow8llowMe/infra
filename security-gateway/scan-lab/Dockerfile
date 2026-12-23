ARG CLAMAV_IMAGE
FROM ${CLAMAV_IMAGE}

USER root
RUN apk add --no-cache ffmpeg file python3
RUN install -d -m 0755 /opt/scan-lab
COPY --chmod=0644 probe.py kafka_handoff.py /opt/scan-lab/
ENTRYPOINT ["/usr/bin/python3", "-u", "/opt/scan-lab/probe.py"]
