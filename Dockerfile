# syntax=docker/dockerfile:1
FROM python:3.13-slim AS build
WORKDIR /src
COPY pyproject.toml LICENSE ./
COPY myplace ./myplace
COPY skills ./skills
COPY examples ./examples
COPY packages ./packages
COPY plugins ./plugins
COPY static ./static
RUN python -m pip wheel --no-cache-dir --wheel-dir /wheels .

FROM python:3.13-slim
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 MYPLACE_DATA_DIR=/data
RUN groupadd --system --gid 10001 myplace \
    && useradd --system --uid 10001 --gid 10001 --home-dir /data myplace \
    && install -d -o 10001 -g 10001 -m 0700 /data
RUN --mount=type=bind,from=build,source=/wheels,target=/wheels \
    python -m pip install --no-cache-dir --no-index --find-links=/wheels myplace
USER 10001:10001
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=5s \
  CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/tabs', timeout=3).close()"]
ENTRYPOINT ["myplace", "--host", "0.0.0.0"]