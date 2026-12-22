# Pixel Wall

A shared canvas where anyone with the key can colour a square. It is a test app for the Linkly platform: if it works, the platform's queue, Postgres and bucket all work.

## How it works

1. A click goes to the app, which checks the drawing key and the rate limit, then puts a message on the **queue**.
2. A worker in the same app reads the message and saves it in **Postgres**, which holds the canvas and the click history.
3. Browsers ask for the canvas every 2 seconds, so everyone sees the change.
4. Once a minute, if the canvas changed, the app saves a PNG in the **bucket**. The timelapse plays the newest 500.

| Problem | What the app does |
| --- | --- |
| The queue repeats a message | Every click has an ID, so it is saved once |
| Messages arrive out of order | Every click has a time, so an older click never replaces a newer one |
| Postgres is down | The worker stops reading the queue. Clicks wait there and are saved later |
| The database password changes | The app reads it again from Secrets Manager |
| A message can never work | It is tried 5 times, then SQS moves it to the dead letter queue |

The app has no access to the dead letter queue, so check there in AWS to confirm that a broken message arrived.

## Run it locally

You need Docker. You do not need an AWS account: [Moto](https://docs.getmoto.org) stands in for AWS, and Postgres 17 runs with TLS as it does on RDS.

```bash
docker compose up --build
```

Open http://localhost:8080 and use the key `local-drawing-key`. Snapshots are taken every 10 seconds locally.

```bash
docker compose run --rm tests
```

To see how it copes with an outage, run `docker compose stop db`, click a few squares, then `docker compose start db`.
Moto forgets everything when it stops. If you restart it, run `docker compose run --rm setup` afterwards.

## Settings

| Variable | Needed? | If not set |
| --- | --- | --- |
| `DB_HOST` | Yes | The database shows as failing: "Not configured" |
| `DB_SECRET_ARN` | Yes | The same. The secret holds `username` and `password` |
| `DRAW_KEY` | To draw | People can watch but not draw. Use a long random value, from a secret |
| `DB_PORT` | No | `5432` |
| `DB_NAME` | No | The service name with `_` for `-`, such as `pixel_wall` |
| `QUEUE_URL` | No | Found from the name `<service>-<env>` |
| `BUCKET_NAME` | No | `linkly-<service>-<env>-<account id>` |
| `SERVICE_NAME`, `ENVIRONMENT` | No | Read from the pod's namespace, `<service>-<env>` |
| `AWS_REGION` | No | `eu-west-2` |
| `CANVAS_SIZE` | No | `64` (8 to 256) |
| `SNAPSHOT_SECONDS` | No | `60` |
| `DB_CA_FILE`, `AWS_ENDPOINT_URL` | Local only | Amazon's RDS certificates, and real AWS |

What the platform needs before this can run there: [docs/platform-changes.md](docs/platform-changes.md).

## Endpoints

| Endpoint | What it does |
| --- | --- |
| `GET /healthz` | `200 ok`. Never touches AWS or the database |
| `GET /api/canvas` | Every square |
| `GET /api/status` | Health of each resource, failed messages, latest clicks |
| `GET /api/snapshots`, `GET /api/snapshots/<name>` | Timelapse pictures |
| `POST /api/clicks` | Colours a square. Needs the `X-Draw-Key` header |
| `POST /api/broken` | Sends a message that always fails. Needs the `X-Draw-Key` header |
