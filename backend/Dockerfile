# One image for the API, the tile server and the processing worker.
# GDAL, PDAL and rasterio come from conda-forge so the native libraries
# always match each other.
FROM mambaorg/micromamba:1.5.10

USER root
COPY --chown=$MAMBA_USER:$MAMBA_USER environment.yml /tmp/environment.yml
# Sites behind a TLS-inspecting proxy can pass their CA at build time:
#   docker build --secret id=proxy_ca,src=/path/to/ca.crt backend  (see docs/RUNBOOK.md)
RUN --mount=type=secret,id=proxy_ca,required=false,mode=0444 \
    if [ -s /run/secrets/proxy_ca ]; then \
      export MAMBA_SSL_VERIFY=/run/secrets/proxy_ca PIP_CERT=/run/secrets/proxy_ca \
             SSL_CERT_FILE=/run/secrets/proxy_ca REQUESTS_CA_BUNDLE=/run/secrets/proxy_ca; \
    fi && \
    micromamba install -y -n base -f /tmp/environment.yml && \
    micromamba clean --all --yes

ARG MAMBA_DOCKERFILE_ACTIVATE=1
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    GDAL_CACHEMAX=512 \
    GDAL_DISABLE_READDIR_ON_OPEN=EMPTY_DIR \
    CPL_VSIL_CURL_ALLOWED_EXTENSIONS=.tif

WORKDIR /srv
COPY app ./app
COPY tests ./tests

EXPOSE 8000
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "2"]
