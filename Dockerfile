FROM python:3.15-slim-trixie

# Install minimal CLI tools for ICMP (ping) and DNS (dig), and create unprivileged user 10001.
RUN apt-get update \
    && apt-get install -y --no-install-recommends iputils-ping bind9-dnsutils \
    && rm -rf /var/lib/apt/lists/* \
    && groupadd -r -g 10001 monitor \
    && useradd -r -u 10001 -g monitor -d /data -s /usr/sbin/nologin monitor \
    && mkdir -p /data /app \
    && chown -R 10001:10001 /data /app

WORKDIR /app
COPY --chown=10001:10001 monitor.py index.html ./

ENV DB=/data/monitor.db \
    BIND=0.0.0.0 \
    PORT=8787 \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

USER 10001:10001
EXPOSE 8787
CMD ["python", "-u", "monitor.py"]
