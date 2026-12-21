FROM python:3.12-slim

RUN apt-get update && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends iproute2 tcpdump tshark \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY *.py /app/mailserver/

ENV HOST=0.0.0.0 DATA_DIR=/data PYTHONUNBUFFERED=1
EXPOSE 2525/tcp

CMD ["python", "-m", "mailserver"]
