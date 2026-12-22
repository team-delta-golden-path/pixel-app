# Platform changes Pixel Wall needs

Checked against `main` of each repo on 22 December 2026. The queue already works without any change here, because the app works out its name.

## linkly-platform

1. **Catalogue.** Add `bucket` (types `standard` and `versioned`) and `postgres` (tiers `small`, `medium` and `large`) to `terraform/catalogue/resources.json`.
2. **Wiring.** Call the `bucket` and `postgres` modules in `services.tf`, in dev and prod, the way `queue` is called.
3. **Permissions.** Add both to `service_policies` in `locals.tf`. The modules' `policy_json` output does not fit `service-identity` as it is: `service-identity` wants a list of statements where `Action` and `Resource` are lists, and `policy_json` is a JSON string that writes a single value as plain text. Either build the statements in `locals.tf`, as the queue does, or change the module's input.
4. **Settings.** `scripts/deploy-service.sh` writes the whole `values.yaml` on every deploy, so anything added by hand is lost. It should write the settings below from Terraform outputs.
5. **Promotion.** `promote-service-prod.yml` stops if Terraform creates anything outside `module.queue` and `module.service_identity`, so it would block a bucket or database. The first promotion also copies dev's `values.yaml` to prod, which would point prod at the dev database.

## linkly-gitops

6. **Environment variables.** The chart's `deployment.yaml` needs an `env` list from `values.yaml`, including values that come from a Kubernetes Secret.

| Variable | Where it comes from |
| --- | --- |
| `DB_HOST` | `db_endpoint` output of the postgres module |
| `DB_SECRET_ARN` | `secret_arn` output |
| `DB_PORT`, `DB_NAME` | `db_port` and `db_name` outputs. Optional, the defaults match |
| `DRAW_KEY` | A Kubernetes Secret, see below |

`DB_SECRET_ARN` is only the secret's address, not the password, so it is safe in Git.

## The drawing key

7. Services have no way to receive a secret of their own today. The `aws-secrets-manager` store only allows the `argocd` namespace. The team needs to choose a route, such as a store limited to `linkly/<env>/services/<service>/*`. Until then the app runs, but drawing is off.

## Asking for the service

- The form has no Platform team. The person asking must be in one of the six squads.
- Use a lowercase service name such as `pixel-wall`. The platform copies one commit of this repo into a new repo with that name and replaces `.github`. Later changes belong in the new repo.
- The shared build workflow would fail in this repo, because Docker image names cannot contain capitals and it uses the repo's name.
