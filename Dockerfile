# Team Tasks image. Railway builds it on every deploy and runs it with PORT=8080
# and a volume at /data.
FROM python:3.13-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PORT=8080 \
    DATA_DIR=/data

WORKDIR /app

# Runtime dependencies only (no requirements-dev.txt), in their own layer so a
# code-only change does not reinstall them.
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

# A fixed non-root user. /data is the mount point of the Railway volume; in a
# plain `docker run` it is a folder the app user owns. Railway mounts volumes
# as root, so the Railway service needs RAILWAY_RUN_UID=0 (without it the start
# stops with a line naming it, app/startup.py).
RUN useradd --uid 10001 --user-group --no-create-home --home-dir /app \
        --shell /usr/sbin/nologin app \
    && mkdir -p /data \
    && chown app:app /data

# The app plus what the bot's /agents command ships to the team: cli/, agent-kit/
# and docs/TEAM.md (rendered into the kit's CLAUDE.md, app/bot/kit.py).
COPY app/ app/
COPY scripts/ scripts/
COPY cli/ cli/
COPY agent-kit/ agent-kit/
COPY docs/TEAM.md docs/TEAM.md

USER app

EXPOSE 8080

# Exec form: python is PID 1 and gets Railway's SIGTERM for a clean shutdown.
# The port comes from PORT (app/config.py).
CMD ["python", "-m", "app", "--host", "0.0.0.0"]
