FROM python:3.12-slim

WORKDIR /app
COPY *.py /app/mailserver/

ENV HOST=0.0.0.0 DATA_DIR=/data PYTHONUNBUFFERED=1
EXPOSE 2525/tcp

CMD ["python", "-m", "mailserver"]
