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

## Set it up on your machine

You need [Git](https://git-scm.com) and [Docker Desktop](https://www.docker.com/products/docker-desktop/), with Docker running. You do not need an AWS account: [Moto](https://docs.getmoto.org) stands in for AWS, and Postgres 17 runs with TLS as it does on RDS.

1. Get the code:

   ```bash
   git clone https://github.com/team-delta-golden-path/PIXEL-APP.git
   cd PIXEL-APP
   ```

2. Start everything. The first time takes longer, because Docker downloads the images:

   ```bash
   docker compose up --build -d
   ```

3. Open http://localhost:8080. Queue, Database and Bucket should all say **Working** within about 30 seconds.

To stop it, run `docker compose down`. Your drawing is kept. To delete the drawing too, run `docker compose down -v`.

| Problem | Try |
| --- | --- |
| Docker says it cannot connect | Start Docker Desktop and wait until it is running |
| Port 8080 is already in use | Stop the other program, or change `127.0.0.1:8080:8080` in `compose.yaml` to `127.0.0.1:8081:8080` and open port 8081 |
| Something says **Failing** | Read the error under it, then run `docker compose logs app` |

## Use it

1. **Add the key.** Paste the drawing key and press **Save**. Locally it is `local-drawing-key`. Without a key you can still watch.
2. **Draw.** Pick a colour, then click a square. With a keyboard, use the arrow keys to move and Enter to colour. Open the page in a second window to see the change arrive there.
3. **Check the resources.** The panel shows the queue, database and bucket as Working or Failing, with the error.
4. **Test the dead letter queue.** Press **Send broken message** and watch it count to 5 tries, which takes about 15 seconds. The app cannot look inside the dead letter queue, so check there in AWS that the message arrived. Locally, the tests check this for you.
5. **Play the timelapse.** Press **Play timelapse**, or drag the slider. Press **Back to live** to return. A picture is taken every minute if the canvas changed, or every 10 seconds locally.

### Try an outage

1. Run `docker compose stop db`. The database changes to Failing.
2. Colour a few squares. They wait on the queue.
3. Run `docker compose start db`. The squares are saved within a few seconds.

Moto forgets everything when it stops. If you restart it, run `docker compose run --rm setup` afterwards.

### Run the tests

```bash
docker compose run --rm tests
```

## Run it on the platform

This has to wait until the changes in [docs/platform-changes.md](docs/platform-changes.md) are made. Then:

1. Open a **New service** issue in `linkly-golden-path`. Use a lowercase name such as `pixel-wall`, and choose a team you belong to.
2. Under AWS resources, put `queue`, `bucket` and `postgres` on separate lines.
3. For the source, give `team-delta-golden-path/PIXEL-APP` and the full 40-character ID of the commit on `main`.
4. When it is live, follow **Use it** above with the real drawing key.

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

## Endpoints

| Endpoint | What it does |
| --- | --- |
| `GET /healthz` | `200 ok`. Never touches AWS or the database |
| `GET /api/canvas` | Every square |
| `GET /api/status` | Health of each resource, failed messages, latest clicks |
| `GET /api/snapshots`, `GET /api/snapshots/<name>` | Timelapse pictures |
| `POST /api/clicks` | Colours a square. Needs the `X-Draw-Key` header |
| `POST /api/broken` | Sends a message that always fails. Needs the `X-Draw-Key` header |
