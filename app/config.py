"""Settings. Everything comes from environment variables, with fallbacks that suit the platform."""

import os
from dataclasses import dataclass, field
from pathlib import Path

NAMESPACE_FILE = Path("/var/run/secrets/kubernetes.io/serviceaccount/namespace")
RDS_CA_FILE = str(Path(__file__).parent / "certs" / "rds-eu-west-2.pem")


def service_and_environment(env, namespace_file=NAMESPACE_FILE):
    """Kubernetes tells every pod its namespace, which the platform names <service>-<env>."""
    service, environment = "pixel-wall", "dev"
    try:
        namespace = namespace_file.read_text().strip()
    except OSError:
        namespace = ""
    if namespace.endswith(("-dev", "-prod")):
        service, environment = namespace.rsplit("-", 1)
    return env.get("SERVICE_NAME") or service, env.get("ENVIRONMENT") or environment


def whole_number(env, name, default, low, high):
    value = int(env.get(name) or default)
    if not low <= value <= high:
        raise ValueError(f"{name} must be between {low} and {high}")
    return value


@dataclass(frozen=True)
class Settings:
    service: str
    environment: str
    region: str
    endpoint_url: str | None  # only set locally, to use the fake AWS
    queue_url: str | None
    bucket_name: str | None
    db_host: str | None
    db_port: int
    db_name: str
    db_secret_arn: str | None
    db_ca_file: str
    draw_key: str = field(repr=False)
    canvas_size: int = 64
    snapshot_seconds: int = 60

    @property
    def queue_name(self):
        return f"{self.service}-{self.environment}"

    @property
    def bucket_prefix(self):
        return f"linkly-{self.service}-{self.environment}"


def load(env=os.environ, namespace_file=NAMESPACE_FILE):
    service, environment = service_and_environment(env, namespace_file)
    return Settings(
        service=service,
        environment=environment,
        region=env.get("AWS_REGION") or "eu-west-2",
        endpoint_url=env.get("AWS_ENDPOINT_URL") or None,
        queue_url=env.get("QUEUE_URL") or None,
        bucket_name=env.get("BUCKET_NAME") or None,
        db_host=env.get("DB_HOST") or None,
        db_port=whole_number(env, "DB_PORT", 5432, 1, 65535),
        db_name=env.get("DB_NAME") or service.replace("-", "_"),
        db_secret_arn=env.get("DB_SECRET_ARN") or None,
        db_ca_file=env.get("DB_CA_FILE") or RDS_CA_FILE,
        draw_key=env.get("DRAW_KEY", "").strip(),
        canvas_size=whole_number(env, "CANVAS_SIZE", 64, 8, 256),
        snapshot_seconds=whole_number(env, "SNAPSHOT_SECONDS", 60, 5, 86400),
    )
