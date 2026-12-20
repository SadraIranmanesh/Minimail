FROM python:3.12-slim
WORKDIR /app
COPY nameserver/*.py /app/nameserver/
COPY mailserver/dns_wire.py /app/mailserver/dns_wire.py
COPY mailserver/__init__.py /app/mailserver/__init__.py
COPY zones.txt /app/zones.txt
ENV PYTHONUNBUFFERED=1 HOST=0.0.0.0 PORT=53 ZONE_FILE=/app/zones.txt
EXPOSE 53/udp
CMD ["python", "-m", "nameserver"]
