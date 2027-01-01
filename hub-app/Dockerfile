# tofu's Infoblox provider is put in the image, so that starting a service downloads nothing.
# tofu itself checks it against the lock file each time it runs.
FROM --platform=$BUILDPLATFORM python:3.13-alpine@sha256:2dafa4c95926379dcc636436837cce19e084c7c42cf65f141e011529febca06e AS provider
ARG TARGETARCH
RUN apk add --no-cache opentofu
WORKDIR /src
COPY terraform/versions.tf terraform/.terraform.lock.hcl ./
RUN tofu providers mirror -platform=linux_$TARGETARCH /mirror \
 && name=$(cd /mirror && ls -d */*/*) \
 && file=$(ls /mirror/$name/*.zip) \
 && version=$(basename "$file" | cut -d_ -f2) \
 && out=/tofu/providers/$name/$version/linux_$TARGETARCH \
 && mkdir -p "$out" && unzip -q "$file" -d "$out" && chmod -R a+rX /tofu

FROM python:3.13-alpine@sha256:2dafa4c95926379dcc636436837cce19e084c7c42cf65f141e011529febca06e
RUN apk add --no-cache bash curl openssh-client-default openssh-keygen opentofu && adduser -D -u 10001 app && mkdir /data && chown app /data
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 TF_DATA_DIR=/opt/tofu
COPY --from=provider /tofu /opt/tofu
WORKDIR /app
COPY niosx ./
COPY terraform/ terraform/
COPY scripts/deploy-niosx.sh scripts/check-niosx.sh scripts/add-services.sh scripts/teardown-niosx.sh scripts/list-niosx.sh scripts/probe-niosx.sh scripts/lib.sh scripts/old-niosx.py scripts/portal.py scripts/demo-niosx.py scripts/change-niosx.py scripts/site_network.py scripts/site_office.py scripts/site_check.py scripts/site_lists.py scripts/site_retire.py scripts/site_retag.py scripts/site_end.py scripts/site_move.py scripts/move_ha_group.py scripts/demo-template.json scripts/
COPY hub-app/server.py hub-app/hosts.py hub-app/practice.py hub-app/practice_host.py hub-app/icon.svg hub-app/
COPY hub-app/web/ hub-app/web/
COPY hub-app/bin/ hub-app/bin/
COPY hub-app/practice-bin/ hub-app/practice-bin/
USER 10001
EXPOSE 8080
CMD ["python3", "hub-app/server.py"]
