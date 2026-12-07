# DigitalOcean Spaces Setup — Owner Runbook

Sibling of `docs/runbooks/aws-cloud-storage-setup.md`. Audience: project owner
(dueño). Provisioning step for the live object-storage cutover
(`docs/vps-setup-from-scratch.md` §11.7).

DigitalOcean Spaces is **S3-compatible**, so the backend needs **no code
change**: `backend/config/storage_backends.py` already honours
`AWS_S3_ENDPOINT_URL`, and `Boto3Storage` / `LazyLocalFallbackStorage` /
`manage.py backfill_media` / `GET /api/media/signed-url/` all work against
any S3-compatible endpoint.

## Prerequisite

- DigitalOcean account **owned by the client** (not a personal account), with
  a payment method on file.
- 2FA enabled on the account.
- A Droplet already created **in the same region as the Space** (see
  "Region" below).
- 1Password vault access.

## HIPAA note

**Spaces Object Storage IS a DigitalOcean "HIPAA Covered Product"**, so
clinical data may live there — but only after the **BAA is executed**:

- **New customers**: request the BAA by **contacting Sales**.
- **Existing customers**: request it through **Support / your Customer
  Success representative**.

Record the BAA reference in 1Password under `DigitalOcean / BAA`. Until it is
signed, use the bucket only for non-PHI data.

> ⚠️ **Not covered**: App Platform and **Managed Databases** are NOT on
> DigitalOcean's covered list — they must not hold PHI. That is why Postgres
> runs **self-hosted on the Droplet** and not on the managed service.

## Region

Put the Space in the **same region as the Droplet**. Droplets that resolve a
Spaces URL through the VPC-local DNS resolver reach the bucket over
DigitalOcean's internal network, and **that traffic does not count against
the Spaces outbound-transfer allowance**.

Endpoint format: `https://<region>.digitaloceanspaces.com`
(regions: `nyc3`, `ams3`, `fra1`, `sgp1`, `tor1`, ...).

## Steps

1. **Sign in to the DigitalOcean control panel** with the **client's**
   account (the one that will own the bill and the data).
2. **Request/sign the BAA** if clinical PHI will land in the bucket. Record
   the reference number in 1Password.
3. **Create the Space** (`Spaces` → `Create Bucket`):
   - **Name: `clinica-media`** — no dots. The backend signs with
     `addressing_style="virtual"`
     (`backend/config/storage_backends.py:103`), so the URL becomes
     `https://<bucket>.<region>.digitaloceanspaces.com/<key>`; a dot in the
     bucket name breaks TLS host matching.
   - **Region: the Droplet's region** (see above).
   - **Keep it private.** Nobody reads media by guessing a URL; every read
     goes through a presigned URL minted by the backend.
4. **CORS**: **not required** with the current frontend — it consumes the
   presigned URL in `<img>` / `<a>` (`frontend/aesthetic-clinic/src/services/media.tsx`),
   and plain element loads do not trigger CORS. Add a CORS rule allowing
   `GET` from `https://<your-domain>` **only** if the frontend ever starts
   fetching the bytes with `fetch()` (e.g. a PDF preview).
5. **Create the Spaces API key** (`API` → `Spaces` → `Keys` → `Generate`).
   Save the key and secret in 1Password. The key is created in the client's
   account (`API` -> `Spaces` -> `Keys`), never in a personal one: the app
   never holds a credential that outlives the client's ownership.
6. **Configure the env vars** on the VPS (`/var/www/clinica/backend/.env`).
   Add them at the end, do not touch the existing ones:

   ```bash
   STORAGE_PROVIDER=s3
   AWS_ACCESS_KEY_ID=<spaces key>
   AWS_SECRET_ACCESS_KEY=<spaces secret>
   AWS_STORAGE_BUCKET_NAME=clinica-media
   AWS_S3_REGION_NAME=nyc3
   AWS_S3_ENDPOINT_URL=https://nyc3.digitaloceanspaces.com
   MEDIA_LOCAL_FALLBACK_ENABLED=true
   MEDIA_SIGNED_URL_TTL_SECONDS=900
   ```

   > ⚠️ `AWS_S3_REGION_NAME` **must be the Space's region**, not the
   > Droplet's. The code defaults it to `sa-east-1`
   > (`backend/config/storage_backends.py:121`). A mismatch produces
   > `SignatureDoesNotMatch`, not an obvious error.
   >
   > ⚠️ The endpoint **is** region-specific. `nyc3.digitaloceanspaces.com`
   > with a bucket created in `ams3` resolves to the wrong cluster.

7. **Verify connectivity** without touching the running app (Django reads
   these only on restart):

   ```bash
   sudo -u www-data env/bin/python /var/www/clinica/backend/manage.py shell -c "
   import boto3, os
   s3 = boto3.client(
       's3',
       endpoint_url=os.getenv('AWS_S3_ENDPOINT_URL'),
       region_name=os.getenv('AWS_S3_REGION_NAME'),
       aws_access_key_id=os.getenv('AWS_ACCESS_KEY_ID'),
       aws_secret_access_key=os.getenv('AWS_SECRET_ACCESS_KEY'),
   )
   r = s3.list_objects_v2(Bucket=os.getenv('AWS_STORAGE_BUCKET_NAME'), MaxKeys=5)
   print(f'OK bucket accesible. KeyCount={r.get(\"KeyCount\", 0)}')
   "
   ```

   **Expected**: `OK bucket accesible. KeyCount=0` on a fresh install.

   **If it fails with `SignatureDoesNotMatch`** → the region does not match
   the Space's. **If it fails with `NoSuchBucket`** → the bucket name or the
   endpoint is wrong.

8. **Backfill** the local media (on a **fresh** install this is a no-op —
   `backend/media/` is empty):

   ```bash
   sudo -u www-data env/bin/python /var/www/clinica/backend/manage.py backfill_media --dry-run
   sudo -u www-data env/bin/python /var/www/clinica/backend/manage.py backfill_media
   ```

   The command uploads every file under `MEDIA_ROOT` and writes a zero-byte
   `_BACKFILL_COMPLETE` sentinel at the bucket root when the pass finishes.
   Flags: `--dry-run`, `--prefix=...`, `--resume`, `--batch-size=N`.

9. **Switch the provider and restart**:

   ```bash
   sudo sed -i 's/^STORAGE_PROVIDER=.*/STORAGE_PROVIDER=s3/' /var/www/clinica/backend/.env
   sudo systemctl restart gunicorn
   ```

   With `MEDIA_LOCAL_FALLBACK_ENABLED=true` the backend serves **reads** from
   `MEDIA_ROOT` when a key is missing in the bucket (`LazyLocalFallbackStorage` logs
   an INFO line per local hit). **Writes always target the bucket** - the bucket is
   the source of truth for new content - so nothing breaks while the flag is on.

10. **Verify the public surface** against the real domain:

    ```bash
    curl -s "https://<your-domain>/api/media/signed-url/?path=<una clave del bucket>" | head -c 300
    ```

    **Expected**: a JSON payload whose URL starts with
    `https://clinica-media.<region>.digitaloceanspaces.com/...` and carries a
    signature. Then open that URL in the browser: it must download the file.

11. **Only after that**, turn the local fallback off:

    ```bash
    sudo sed -i 's/^MEDIA_LOCAL_FALLBACK_ENABLED=.*/MEDIA_LOCAL_FALLBACK_ENABLED=false/' /var/www/clinica/backend/.env
    sudo systemctl restart gunicorn
    ```

    With the flag off, `config/settings.py:251-257` selects the plain
    `Boto3Storage` backend: a read that misses the bucket is **not** served from
    the local disk anymore, it fails. That is the moment where a missing backfill
    becomes visible - which is exactly why step 8 comes first.

## Ops follow-ups (after live cutover)

- **Spend alerts** on the DigitalOcean team: Spaces storage beyond
  250 GiB is $0.02/GiB/month, outbound beyond 1 TiB is $0.01/GiB.
- **Key rotation**: the Spaces key is account-level. Rotate it from the
  DigitalOcean console, update 1Password and the VPS `.env` in that order.
- **Renewal date**: the DigitalOcean account's payment method is charged
  automatically — make sure it is the **client's** card before the first
  renewal (see `docs/plan-produccion.md`, Fase 6).
- **Droplet backups vs database backups**: the Droplet backup (weekly or
  daily) snapshots the VM; it does **not** replace the `pg_dump` schedule
  in `docs/backups.md`. Keep both.
- **Bucket lifecycle**: review the bucket's objects quarterly. Spaces does
  not version objects, so a deleted clinical file is gone — rely on the
  local fallback (step 9) and the database backups for the recovery path.

## Rollback

1. Set `STORAGE_PROVIDER=local` in the VPS `.env` and
   `MEDIA_LOCAL_FALLBACK_ENABLED=true`.
2. `sudo systemctl restart gunicorn`.
3. The backend goes back to writing under `MEDIA_ROOT`; objects already
   uploaded to the bucket stay there (harmless, and useful for the next
   attempt).
4. The `signed-url` endpoint stops working for media under `STORAGE_PROVIDER=s3`;
   with `local` it returns local paths again.

## Difference from the AWS runbook

| AWS | DigitalOcean Spaces |
|---|---|
| IAM user + inline policy | Spaces API key (account-level) |
| BAA signed in the console | BAA requested to **Sales** (new) / **Support** (existing) |
| Region `sa-east-1`, endpoint default | Region-specific endpoint **required** (`AWS_S3_ENDPOINT_URL`) |
| Versioning available | No object versioning — the local copy + DB backups are the recovery path |
| Access logs bucket + lifecycle rule | No server access logs; rely on the audit log in `audit/` |
| Egress billed from the first byte | 1 TiB included, then $0.01/GiB; free over the VPC when the region matches |
