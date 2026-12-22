FROM python:3.15-alpine@sha256:13776e2caf0d34b5e76aedb7cec8682d4912b694e2cfda15ec7391124c1d211b AS build
WORKDIR /app
RUN python -m venv /venv
ENV PATH="/venv/bin:$PATH"
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt \
 && pip uninstall -y pip setuptools

FROM python:3.15-alpine@sha256:13776e2caf0d34b5e76aedb7cec8682d4912b694e2cfda15ec7391124c1d211b
# Patch base packages. Remove pip and setuptools: nothing needs them at runtime and old copies fail the scan.
RUN apk upgrade --no-cache \
 && python -m pip uninstall -y pip setuptools \
 && rm -rf /usr/local/lib/python3.15/ensurepip \
 && adduser -D -H -u 10001 app
WORKDIR /app
COPY --from=build /venv /venv
COPY app/ ./app/
ENV PATH="/venv/bin:$PATH" PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
USER 10001
EXPOSE 8080
CMD ["python", "-m", "app.main"]
