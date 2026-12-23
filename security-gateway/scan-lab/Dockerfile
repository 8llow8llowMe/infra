ARG CLAMAV_IMAGE
FROM ${CLAMAV_IMAGE}

USER root
RUN apk add --no-cache ffmpeg file python3
COPY probe.py /opt/scan-lab/probe.py
ENTRYPOINT ["/usr/bin/python3", "-u", "/opt/scan-lab/probe.py"]
