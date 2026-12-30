FROM ghcr.io/home-assistant/base-python:3.14-alpine3.24

WORKDIR /opt/cloudless-bots

COPY cloudless_bots /opt/cloudless-bots/cloudless_bots
COPY custom_components /opt/cloudless-bots/custom_components
COPY certs /opt/cloudless-bots/certs
COPY run.sh /run.sh

RUN chmod 755 /run.sh \
    && chmod 600 /opt/cloudless-bots/certs/server.key

ENV PYTHONPATH=/opt/cloudless-bots
CMD ["/run.sh"]
