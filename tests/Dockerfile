FROM python:3.15-alpine@sha256:13776e2caf0d34b5e76aedb7cec8682d4912b694e2cfda15ec7391124c1d211b
WORKDIR /src
COPY requirements.txt requirements-dev.txt /tmp/
RUN pip install --no-cache-dir -r /tmp/requirements.txt -r /tmp/requirements-dev.txt
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=/src
CMD ["pytest", "-q", "-p", "no:cacheprovider", "tests"]
