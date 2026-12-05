# One image for every node of the topology (routers, client, load balancers, backends).
# Build from the repository root:  docker build -t cnlb-node -f topology/Dockerfile .
FROM python:3.12-slim

RUN apt-get update \
 && apt-get install -y --no-install-recommends \
        iproute2 iputils-ping traceroute tcpdump curl procps haproxy wrk \
 && rm -rf /var/lib/apt/lists/*

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONPATH=/app

WORKDIR /app
COPY topology/node-entrypoint.sh /usr/local/bin/node-entrypoint
COPY topology/haproxy.cfg /etc/haproxy/haproxy.cfg
COPY lb ./lb
COPY backend ./backend
COPY loadgen ./loadgen
RUN chmod +x /usr/local/bin/node-entrypoint

ENTRYPOINT ["node-entrypoint"]
CMD ["sleep", "infinity"]
