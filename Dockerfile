FROM python:3.12-slim AS base

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

ARG INSTALL_BIGQUERY=false

COPY requirements.txt requirements-bigquery.txt ./
RUN pip install -r requirements.txt \
    && if [ "$INSTALL_BIGQUERY" = "true" ]; then pip install -r requirements-bigquery.txt; fi

RUN groupadd --gid 1000 app && useradd --uid 1000 --gid app --home /app --no-create-home app

COPY --chown=app:app sql ./sql
COPY --chown=app:app src ./src
COPY --chown=app:app dashboard ./dashboard
COPY --chown=app:app data/sample ./data/sample
COPY --chown=app:app scripts ./scripts
COPY --chown=app:app .streamlit ./.streamlit

RUN mkdir -p /app/exports /app/.cache /app/data/warehouse /data/input \
    && chown -R app:app /app/exports /app/.cache /app/data/warehouse

FROM base AS test

COPY requirements-dev.txt pyproject.toml ./
COPY tests ./tests
RUN pip install -r requirements-dev.txt
USER app
CMD ["python", "-m", "pytest", "-p", "no:cacheprovider"]

FROM base AS runtime

USER app
CMD ["python", "-m", "src.pipeline"]
