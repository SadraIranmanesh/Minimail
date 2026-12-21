FROM python:3.12-slim
WORKDIR /app
COPY client/*.py /app/client/
COPY mailserver/__init__.py mailserver/protocol.py mailserver/attachments.py /app/mailserver/
ENV PYTHONUNBUFFERED=1
ENTRYPOINT ["python", "-m", "client"]
