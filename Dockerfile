FROM ghcr.io/astral-sh/uv:0.11.31 AS uv

FROM node:26-bookworm-slim AS web
WORKDIR /build
COPY package.json package-lock.json ./
RUN npm ci
COPY astro.config.mjs ./
COPY src/ src/
COPY public/ public/
RUN ASTRO_TELEMETRY_DISABLED=1 npm run build

FROM scratch AS font
ADD https://raw.githubusercontent.com/google/fonts/295d98a7a0c17c68f1341eaeea354e7960ea70d3/ofl/notosansjp/NotoSansJP%5Bwght%5D.ttf /NotoSansJP.ttf
ADD https://raw.githubusercontent.com/google/fonts/295d98a7a0c17c68f1341eaeea354e7960ea70d3/ofl/notosansjp/OFL.txt /OFL.txt

FROM python:3.12-slim-bookworm AS core
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 HOME=/home/titan
RUN useradd --create-home --uid 10001 titan
WORKDIR /app
COPY requirements.txt ./
RUN --mount=from=uv,source=/uv,target=/bin/uv \
    --mount=type=cache,target=/root/.cache/uv \
    UV_LINK_MODE=copy uv pip install --system -r requirements.txt
COPY *.py *-LICENSE.txt bayes.R requirements-cell.txt ./
COPY skills/deep-research/ skills/deep-research/
COPY --from=web /build/dist dist/
EXPOSE 8700
ENTRYPOINT ["python", "app.py"]
CMD ["--demo"]
USER titan

FROM core
USER root
ARG WITH_COLAB_CLI=0
RUN --mount=from=uv,source=/uv,target=/bin/uv \
    --mount=type=cache,target=/root/.cache/uv \
    UV_LINK_MODE=copy uv pip install --system imageio-ffmpeg==0.6.0 && \
    ln -s "$(python -c 'import imageio_ffmpeg; print(imageio_ffmpeg.get_ffmpeg_exe())')" /usr/local/bin/ffmpeg && \
    if [ "$WITH_COLAB_CLI" = 1 ]; then UV_LINK_MODE=copy uv pip install --system google-colab-cli; fi
ENV TITAN_FONT=/usr/local/share/fonts/NotoSansJP.ttf
COPY --from=font --chmod=0644 /NotoSansJP.ttf /OFL.txt /usr/local/share/fonts/
RUN chmod 0755 /usr/local/share/fonts
USER titan
