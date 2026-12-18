FROM python:3.12-slim

RUN apt-get update \
    && apt-get install -y --no-install-recommends sudo \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --create-home --uid 10001 harness \
    && useradd --create-home --uid 10002 examiner \
    && printf 'harness ALL=(examiner) NOPASSWD: /usr/local/bin/python, /usr/local/bin/python3, /usr/local/bin/python3.12\n' > /etc/sudoers.d/examiner \
    && chmod 440 /etc/sudoers.d/examiner

WORKDIR /app
COPY pyproject.toml README.md ./
COPY src ./src
COPY templates ./templates
COPY checks-private ./checks-private
COPY scripts ./scripts
COPY docs ./docs

RUN pip install --no-cache-dir . \
    && chown -R examiner:examiner /app/checks-private \
    && chmod 700 /app/checks-private \
    && mkdir -p /data/work \
    && chown harness:harness /data/work

ENV PORT=8080 \
    SIMHOURS_MODEL_OPENAI_BASE_URL= \
    SIMHOURS_MODEL_ANTHROPIC_BASE_URL= \
    SIMHOURS_MODEL_API_KEY= \
    SIMHOURS_BUDGET_USD=2 \
    SIMHOURS_GIT_REMOTE= \
    SIMHOURS_WORKDIR=/data/work \
    HARNESS_EXAMINER_USER=examiner

EXPOSE 8080
USER harness
CMD ["python", "-m", "harness"]
