# KIRA admin interface (admin-web) – built by /opt/kira/setup.sh as kira/admin:<hash of this folder>.
# Python packages pinned in requirements.txt (database drivers for the read-only accounts, time zones).
ARG PYTHON_IMAGE=python:3.13-slim-bookworm
FROM ${PYTHON_IMAGE}
COPY requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir --no-deps -r /app/requirements.txt
COPY kiraadmin /app/kiraadmin
# /state (audit log, unlocks) belongs to the service user – the new named volume takes over this owner
RUN useradd --system --uid 10002 --home-dir /state --no-create-home kiraadmin \
 && mkdir -p /state /data && chown 10002:10002 /state \
 && python -m compileall -q /app/kiraadmin
WORKDIR /app
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
USER 10002
CMD ["python", "-m", "kiraadmin.web"]
