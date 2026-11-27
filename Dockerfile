FROM python:3.12-slim AS builder

ENV PIP_ROOT_USER_ACTION=ignore \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /build
COPY pyproject.toml README.md LICENSE NOTICE ./
COPY src ./src

RUN pip install --no-cache-dir --upgrade pip build \
    && python -m build --wheel --outdir /dist


FROM python:3.12-slim

ENV PIP_ROOT_USER_ACTION=ignore \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

LABEL org.opencontainers.image.title="omop2healthdcat" \
      org.opencontainers.image.description="Privacy-preserving OMOP CDM / Achilles / ARES to EHDS HealthDCAT-AP Release 8 compiler and offline SHACL validator" \
      org.opencontainers.image.licenses="Apache-2.0" \
      org.opencontainers.image.source="https://github.com/antomgarre/omop2healthdcat"

RUN groupadd --gid 10001 omop \
    && useradd --uid 10001 --gid 10001 --create-home --shell /usr/sbin/nologin omop

COPY --from=builder /dist/*.whl /tmp/
RUN pip install --no-cache-dir "$(ls /tmp/*.whl)[postgres]" \
    && rm -rf /tmp/*.whl

USER omop
WORKDIR /work
ENTRYPOINT ["omop2healthdcat"]
CMD ["--help"]
