FROM python:3.12-slim

COPY --from=ghcr.io/astral-sh/uv:0.13.9 /uv /bin/uv
WORKDIR /app
ENV UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never
COPY pyproject.toml uv.lock .python-version ./
RUN --mount=type=secret,id=build_ca \
    if [ -f /run/secrets/build_ca ]; then export SSL_CERT_FILE=/run/secrets/build_ca; fi && \
    uv sync --locked --no-dev
COPY --chown=10001:10001 app ./app
COPY --chown=10001:10001 assistant.example.json ./
RUN useradd --system --uid 10001 assistant && mkdir /app/data && chown assistant /app/data
USER assistant
EXPOSE 3000
CMD ["/app/.venv/bin/uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "3000", "--no-access-log"]
