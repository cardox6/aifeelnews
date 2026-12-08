# Retirement runbook: shut down the hosted aiFeelNews

The hosted app stopped ingesting in July 2026. This runbook archives its
data, proves the archive is usable, removes every billable resource and
confirms that billing has stopped. **Every command here is for you to run.**
Nothing in this repository runs them.

| | |
|---|---|
| GCP project | `aifeelnews-prod` (region `europe-west1`) |
| Billable today | Cloud SQL `aifeelnews-db` (always on, ~80% of the bill), Artifact Registry images, Secret Manager versions, BigQuery storage, Cloud Run (idle, scales to zero) |
| Not in Terraform | Cloud Run service `aifeelnews-web` (deployed by CI), `github-actions-sa`, Firebase project `aifeelnews-front` |
| Time | about 2 hours, plus a 3-day billing check |

The order matters. Freeze writes first. Then back up, verify the backup,
and only then delete anything. **Deleting a Cloud SQL instance also deletes
its automated backups**, unless you opt into a
[final or retained backup](https://cloud.google.com/sql/docs/postgres/backup-recovery/final-backup),
which keeps billing for storage. Terraform doesn't opt in, so the dump in
step 2 is the only copy that survives.

Commands are bash (Git Bash or WSL on Windows). Set these once:

```bash
export PROJECT=aifeelnews-prod REGION=europe-west1 INSTANCE=aifeelnews-db DATASET=aifeelnews
export BACKUP_DIR="$HOME/aifeelnews-archive/$(date +%Y-%m-%d)"
mkdir -p "$BACKUP_DIR"
gcloud config set project "$PROJECT"
```

## 0. Freeze and record

```bash
# Stop new writes: pause both scheduler jobs (reversible).
gcloud scheduler jobs list --location="$REGION"
for job in $(gcloud scheduler jobs list --location="$REGION" --format='value(ID)'); do
  gcloud scheduler jobs pause "$job" --location="$REGION"
done

# Inventory everything that can bill, including resources outside Terraform.
gcloud run services list --region="$REGION"
gcloud run jobs list --region="$REGION"
gcloud sql instances list
gcloud artifacts repositories list --location="$REGION"
gcloud secrets list
gcloud storage buckets list
bq ls --project_id="$PROJECT"
gcloud iam service-accounts list
```

In GitHub, go to **Settings → Actions** and disable `deploy.yml` (or the
whole Actions tab). A push to `main` would otherwise rebuild Cloud Run
while you are tearing it down.

## 1. Last measurements (needs the APIs that step 4 removes)

Run these while the project still exists. Each is free or within the free
tier.

```bash
# Cloud NL eval of the production model: 1,067 sentiment units, inside the
# 5,000/month free tier. See evals/README.md. The app config needs a DB URL
# to import; nothing is written to it.
export ENV=test DATABASE_URL=sqlite:///eval.db GOOGLE_CLOUD_PROJECT="$PROJECT"
gcloud auth application-default login
python -m evals.run_eval score --provider gcp_nl --dry-run
python -m evals.run_eval score --provider gcp_nl --yes
python -m evals.run_eval report

# Quality queries on the real history (a few MB scanned each).
for f in sql/bigquery/*.sql; do
  echo "== $f"; bq query --use_legacy_sql=false --format=prettyjson < "$f" > "$BACKUP_DIR/$(basename "$f" .sql).json"
done
```

Commit `evals/results/gcp_nl_*.csv`, `metrics.json` and `REPORT.md`. Keep
the query outputs in the archive. Query 4 also answers the open cost
question in [QUALITY_SQL.md](QUALITY_SQL.md#design-notes).

## 2. Back up

### Cloud SQL: `pg_dump` through the Cloud SQL Auth Proxy

This path needs no bucket. The instance runs Postgres 14, so use a
`pg_dump` of version 14 or newer. The Docker image below avoids installing
one.

```bash
# Terminal 1: open a local tunnel (install: https://cloud.google.com/sql/docs/postgres/sql-proxy)
cloud-sql-proxy "$PROJECT:$REGION:$INSTANCE" --port 5434

# Terminal 2: record row counts, then dump
export PGPASSWORD="$(gcloud secrets versions access latest --secret=aifeelnews-db-password)"
psql "host=127.0.0.1 port=5434 user=aifeelnews dbname=aifeelnews" -Atc "
  SELECT relname || ',' || n_live_tup FROM pg_stat_user_tables ORDER BY relname" \
  > "$BACKUP_DIR/cloudsql_rowcounts_estimate.csv"
for t in articles sources entities article_entities article_categories sentiment_analyses crawl_jobs article_contents users bookmarks alembic_version; do
  echo "$t,$(psql "host=127.0.0.1 port=5434 user=aifeelnews dbname=aifeelnews" -Atc "SELECT count(*) FROM $t")"
done > "$BACKUP_DIR/cloudsql_rowcounts.csv"

docker run --rm --network host -e PGPASSWORD -v "$BACKUP_DIR:/backup" postgres:16 \
  pg_dump -h 127.0.0.1 -p 5434 -U aifeelnews -d aifeelnews \
  --format=custom --no-owner --no-acl --file=/backup/aifeelnews.dump
unset PGPASSWORD
```

On Docker Desktop for Windows/Mac, `--network host` may not reach the
proxy. Use `-h host.docker.internal` instead of `127.0.0.1`.

### BigQuery: export to Parquet

`bq extract` can only write to Cloud Storage, so this uses a **temporary**
bucket for a few minutes. A few MB for under an hour costs effectively $0.
Step 4 deletes it.

```bash
# Record row counts from table metadata (free, no scan).
bq query --use_legacy_sql=false --format=csv \
  "SELECT table_id, row_count, size_bytes FROM \`$PROJECT.$DATASET.__TABLES__\`" \
  > "$BACKUP_DIR/bigquery_rowcounts.csv"

export BUCKET="gs://$PROJECT-archive-$(date +%s)"
echo "$BUCKET" > "$BACKUP_DIR/bucket.txt"   # step 4a may run in another shell
gcloud storage buckets create "$BUCKET" --location="$REGION" --uniform-bucket-level-access

for t in $(bq ls --format=json "$PROJECT:$DATASET" | python -c "import json,sys;[print(x['tableReference']['tableId']) for x in json.load(sys.stdin)]"); do
  bq extract --destination_format=PARQUET "$PROJECT:$DATASET.$t" "$BUCKET/bigquery/$t/part-*.parquet"
  bq show --schema --format=prettyjson "$PROJECT:$DATASET.$t" > "$BACKUP_DIR/schema_$t.json"
done
gcloud storage cp -r "$BUCKET/bigquery" "$BACKUP_DIR/"
```

### Checksums

```bash
cd "$BACKUP_DIR" && find . -type f ! -name SHA256SUMS -print0 | xargs -0 sha256sum > SHA256SUMS
```

The archive contains article titles, URLs and entity names from publishers.
Keep it private: on your disk and one more private place (an external
drive or a private cloud folder). Never put it in this repository.

## 3. Verify the backup

A backup counts as one only after it has been restored.

```bash
# Restore the dump into a throwaway local Postgres and compare counts. Use
# the same major version as the pg_dump that wrote it (16): an older
# pg_restore rejects a newer archive format.
docker run -d --name restore-check -e POSTGRES_PASSWORD=check -p 5440:5432 postgres:16
until docker exec restore-check pg_isready -U postgres >/dev/null 2>&1; do sleep 1; done
docker exec -i restore-check createdb -U postgres aifeelnews
docker exec -i restore-check pg_restore -U postgres -d aifeelnews --no-owner --exit-on-error \
  < "$BACKUP_DIR/aifeelnews.dump" && echo "restore OK"
for t in $(cut -d, -f1 "$BACKUP_DIR/cloudsql_rowcounts.csv"); do
  echo "$t,$(docker exec restore-check psql -U postgres -d aifeelnews -Atc "SELECT count(*) FROM $t")"
done > "$BACKUP_DIR/restored_rowcounts.csv"
diff "$BACKUP_DIR/cloudsql_rowcounts.csv" "$BACKUP_DIR/restored_rowcounts.csv" && echo "Cloud SQL backup OK"

# The views and functions came across too (the analytics endpoints use them).
docker exec restore-check psql -U postgres -d aifeelnews -c '\dv' -c '\df public.*'
docker rm -f restore-check

# BigQuery: Parquet row counts must match the metadata counts.
pip install pyarrow
python - "$BACKUP_DIR" <<'PY'
import csv, sys, pathlib, pyarrow.parquet as pq
root = pathlib.Path(sys.argv[1])
want = {r["table_id"]: int(r["row_count"]) for r in csv.DictReader(open(root / "bigquery_rowcounts.csv"))}
for table, expected in want.items():
    got = sum(pq.ParquetFile(f).metadata.num_rows for f in (root / "bigquery" / table).glob("*.parquet"))
    print(f"{table}: {got} / {expected} {'OK' if got == expected else 'MISMATCH'}")
PY

cd "$BACKUP_DIR" && sha256sum -c SHA256SUMS --quiet && echo "checksums OK"
```

Go on only if every line says OK. A restored local database also gives you
the full production history to explore offline: point `LOCAL_DATABASE_URL`
at port 5440 instead of removing the container.

## 4. Tear down

### 4a. Resources outside Terraform first

These were made by CI or by hand, so `terraform destroy` doesn't know about
them. The Cloud Run service also references the secrets and the service
account that Terraform will delete.

```bash
gcloud run services delete aifeelnews-web --region="$REGION" --quiet
gcloud run jobs list --region="$REGION"   # delete any listed with: gcloud run jobs delete NAME --region="$REGION"
gcloud storage rm -r "$(cat "$BACKUP_DIR/bucket.txt")"   # the temporary export bucket
```

### 4b. `terraform destroy`

Run it from the machine and folder that hold the Terraform state. This
repository has no remote backend, so the state is a local
`infra/terraform.tfstate`. Check that it exists and lists the resources
first.

```bash
cd infra
terraform init
terraform state list        # should list ~40 resources; empty means wrong folder/machine

# Two kinds of resource refuse to be destroyed while protected:
#  - Cloud SQL: main.tf sets deletion_protection = true on
#    google_sql_database_instance.main. Change it to false.
#  - BigQuery tables: in provider 5.x, google_bigquery_table has
#    deletion_protection = true by default. Add deletion_protection = false
#    to sentiment_events, ingestion_events, entity_events and category_events.
# Apply only those changes, so nothing else moves yet:
terraform apply -var-file=envs/prod.tfvars \
  -target=google_sql_database_instance.main \
  -target=google_bigquery_table.sentiment_events \
  -target=google_bigquery_table.ingestion_events \
  -target=google_bigquery_table.entity_events \
  -target=google_bigquery_table.category_events

# BigQuery: delete the dataset contents Terraform didn't create, if any.
bq ls "$PROJECT:$DATASET"

terraform plan -destroy -var-file=envs/prod.tfvars -out=destroy.plan
terraform apply destroy.plan
```

Read the plan before applying it. Terraform orders the deletions from the
dependency graph: scheduler jobs, alert policies, log metrics and IAM
bindings go first, then tables, secrets, the SQL database and user, the
instance, the dataset, the registry and the service account, and finally
the API enablements. If a step fails on a dependency (for example a
dataset still holding an unmanaged table), fix that one thing and run the
same two commands again.

### 4c. What's left, then the project

```bash
# The CI service account is referenced by email, not created by Terraform.
gcloud iam service-accounts keys list --iam-account="github-actions-sa@$PROJECT.iam.gserviceaccount.com"
gcloud iam service-accounts delete "github-actions-sa@$PROJECT.iam.gserviceaccount.com" --quiet

# Everything should now be empty (APIs may already be disabled; errors here are fine).
gcloud run services list --region="$REGION"; gcloud sql instances list
gcloud artifacts repositories list --location="$REGION"; gcloud storage buckets list; bq ls

# Stop billing for good. Unlinking stops charges at once. Deleting the
# project removes anything missed and can be undone within 30 days.
gcloud billing projects unlink "$PROJECT"
gcloud projects delete "$PROJECT"
```

In GitHub, delete the secrets that pointed at the project
(`GCP_SA_KEY` and the other GCP secrets under **Settings → Secrets**).
The keys are dead once the service account is gone. Removing them stops
anyone, including future you, from wondering whether they still work.

## 5. What to keep

| Keep | Why | Cost |
|---|---|---|
| The archive from step 2 | the only copy of the production data | $0 (local) |
| This repository, `make demo` and the seed | the working demo; needs no cloud | $0 |
| README screenshots and walkthrough GIF | the hosted app's look on real data | $0 |
| `evals/results` | the measured model quality | $0 |
| **Frontend on Firebase Hosting**: keep only as a "retired" page | Without the API the SPA loads empty charts, which looks broken to an interviewer. A one-page static notice linking the repo and GIF is free on Firebase Hosting's no-cost tier. | $0 |

For the frontend, pick one in the `aifeelnews-front` Firebase project:

```bash
cd frontend
# (a) Replace the SPA with a one-page notice: put an index.html in a folder,
#     point firebase.json "public" at it, then:
firebase deploy --only hosting --project aifeelnews-front
# (b) Or take the site offline entirely:
firebase hosting:disable --project aifeelnews-front
```

Also disable `firebase-hosting-merge.yml`, or a merge will redeploy the SPA.
Check that `aifeelnews-front` is on the Spark (no-cost) plan, or that it has
no other billable products, in the Firebase console under **Usage and
billing**.

## 6. Confirm billing has stopped

Billing data lags by up to a day, so check three times.

1. **Right after step 4c:**
   `gcloud billing projects describe "$PROJECT"` should show
   `billingEnabled: false`, and `gcloud projects describe "$PROJECT"`
   should show `lifecycleState: DELETE_REQUESTED`.
2. **The next day:** open **Billing → Reports**, filter to project
   `aifeelnews-prod`, group by **SKU**, and set the range to the last 7 days.
   The daily cost should fall to $0.00. Any remaining line names the
   resource that still bills.
3. **After 3 days, and on the next invoice:** the project has no new
   charges. Check that the billing account has no other active project
   you don't recognise.
4. **Safety net:** under **Billing → Budgets & alerts**, keep a $1 budget
   on the billing account with an email at 100%. It's free, and it catches
   anything that was missed.

## 7. Update the repository

- README: say that the hosted version is retired, and link to this runbook
  and the archive date.
- Remove the production URL from the README's API section.
- Keep `infra/` as the record of what ran in production. It still
  documents the architecture even with nothing deployed.
