FROM python:3.12-slim
WORKDIR /app
COPY pyproject.toml README.md ./
COPY analyst ./analyst
COPY data ./data
COPY config.example.yaml ./
RUN pip install --no-cache-dir ".[serve]" && useradd -m analyst && mkdir -p /app/runs && chown analyst /app/runs
USER analyst
ENV ANALYST_STATE_DIR=/app/runs
EXPOSE 8080
CMD ["uvicorn", "analyst.api.main:create_app", "--factory", "--host", "0.0.0.0", "--port", "8080"]
