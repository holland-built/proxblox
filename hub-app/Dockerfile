FROM python:3.13-alpine@sha256:2dafa4c95926379dcc636436837cce19e084c7c42cf65f141e011529febca06e
RUN apk add --no-cache bash curl && adduser -D -u 10001 app && mkdir /data && chown app /data
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY niosx ./
COPY scripts/lib.sh scripts/portal.py scripts/demo-niosx.py scripts/change-niosx.py scripts/site_network.py scripts/site_lists.py scripts/site_retire.py scripts/site_retag.py scripts/site_end.py scripts/demo-template.json scripts/
COPY hub-app/server.py hub-app/practice.py hub-app/icon.svg hub-app/
COPY hub-app/web/ hub-app/web/
USER 10001
EXPOSE 8080
CMD ["python3", "hub-app/server.py"]
