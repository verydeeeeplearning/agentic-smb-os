FROM python:3.12-slim-bookworm@sha256:935c3c5b12357a7e10caa9c1e6ca5692344d97cf229832ef584be2cec9fc03df
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential libpq-dev libldap2-dev libsasl2-dev libmagic1 fonts-dejavu-core \
    && rm -rf /var/lib/apt/lists/*
COPY requirements.txt /build/requirements.txt
COPY dev/smb_os/requirements-addon.lock /build/requirements-addon.lock
RUN pip install --no-cache-dir -r /build/requirements.txt \
    && pip install --no-cache-dir --require-hashes -r /build/requirements-addon.lock \
    && pip check \
    && useradd --uid 1000 --create-home smb \
    && mkdir -p /var/lib/odoo /out && chown smb:smb /var/lib/odoo /out
USER smb
WORKDIR /workspace
CMD ["python", "odoo-bin", "--version"]
