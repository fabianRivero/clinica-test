# AWS Cloud Storage Setup — Owner Runbook

Slice 4 of `cloud-storage-migration`. Audience: project owner (dueño).
Pre-apply blocker for the live S3 cutover (proposal Gate 4).

## Prerequisite

- AWS account with payment method on file. Business support plan is
  optional — basic support covers this rollout.
- 1Password vault access.

## HIPAA note

Before storing clinical data, sign the **AWS BAA** at
<https://aws.amazon.com/compliance/hipaa-eligible-services/>. Until
the BAA is signed, use the bucket only for non-PHI data. Record the
BAA reference in 1Password under `AWS / BAA`.

## Steps

1. **Sign in to AWS Console** as the `admin` IAM user (NOT root).
2. **Sign the BAA** if clinical PHI will land in the bucket. Record
   the reference number in 1Password.
3. **Create the bucket** `proyecto-c-clinical-prod` in region
   `sa-east-1` (S3 → Buckets → Create bucket). Block all public access
   at creation. Repeat for `proyecto-c-clinical-dev` and
   `proyecto-c-clinical-staging`.
4. **Enable all 4 public-access-block flags** (Permissions → Block
   public access): `BlockPublicAcls`, `IgnorePublicAcls`,
   `BlockPublicPolicy`, `RestrictPublicBuckets` — all TRUE.
5. **Enable Versioning** under Properties → Bucket Versioning → Enable
   (proposal Gate 7 — defends clinical PDFs against accidental delete).
6. **Create the logs bucket** `proyecto-c-clinical-prod-logs` in the
   same region (`sa-east-1`). Create it BEFORE enabling Server Access
   Logs in step 7 — otherwise the console rejects the target bucket.
   - Block all public access at creation (all 4 flags TRUE).
   - **Leave Versioning disabled.** Access logs are append-only
     telemetry: versioning doubles their storage cost and there is
     nothing to roll back to.
   - **Add a lifecycle rule** (Management → Lifecycle rules → Create
     rule): name `expire-access-logs`, scope the whole bucket, set
     **Current version expiration → 90 days**. Without this rule the
     access log grows without bound, and the audit trail keeps
     `RemoteIP` and `Requester` fields indefinitely.
   - **Grant the S3 log-delivery principal write access.** Without this,
     step 7 fails with `Access Denied` or "Unable to validate the
     destination bucket". Bucket → Permissions → Add policy:

     ```json
     {
       "Version": "2012-10-17",
       "Statement": [
         {
           "Sid": "AllowS3ServerAccessLogsWrite",
           "Effect": "Allow",
           "Principal": { "Service": "logging.s3.amazonaws.com" },
           "Action": "s3:PutObject",
           "Resource": "arn:aws:s3:::proyecto-c-clinical-prod-logs/logs/*",
           "Condition": {
             "StringEquals": { "aws:SourceAccount": "<aws-account-id>" },
             "ArnLike": {
               "aws:SourceArn": "arn:aws:s3:::proyecto-c-clinical-prod"
             }
           }
         }
       ]
     }
     ```

     Replace `<aws-account-id>` with the 12-digit ID shown in the
     account menu (top right of the console).

7. **Enable Server Access Logs** on `proyecto-c-clinical-prod` to the
   logs bucket created in step 6. Use the log fields from design §10:
   `BucketOwner`, `Bucket`, `Time`, `RemoteIP`, `Requester`, `RequestID`,
   `Operation`, `Key`, `RequestURI`, `HTTPStatus`, `ErrorCode`,
   `BytesSent`, `ObjectSize`, `TotalTime`, `TurnAroundTime`, `Referer`,
   `UserAgent`, `VersionId`. Target prefix: `logs/`.
8. **Create the IAM user** `proyecto-c-app-prod` with programmatic
   access only (no console password).
9. **Attach the inline policy** below (paste the JSON exactly,
   substituting the bucket name for `<env>`):

   ```json
   {
     "Version": "2012-10-17",
     "Statement": [
       {
         "Sid": "BucketList",
         "Effect": "Allow",
         "Action": ["s3:ListBucket"],
         "Resource": "arn:aws:s3:::proyecto-c-clinical-<env>",
         "Condition": { "StringEquals": { "aws:RequestedRegion": "sa-east-1" } }
       },
       {
         "Sid": "BucketObjectRW",
         "Effect": "Allow",
         "Action": ["s3:GetObject", "s3:PutObject", "s3:DeleteObject"],
         "Resource": "arn:aws:s3:::proyecto-c-clinical-<env>/*",
         "Condition": { "StringEquals": { "aws:RequestedRegion": "sa-east-1" } }
       },
       {
         "Sid": "DenyNonSaEast1",
         "Effect": "Deny",
         "Action": "s3:*",
         "Resource": "*",
         "Condition": { "StringNotEquals": { "aws:RequestedRegion": "sa-east-1" } }
       }
     ]
   }
   ```

10. **Store the access key + secret** in 1Password under
   `AWS / proyecto-c-app-prod / prod`. The app reads them from env
   vars `AWS_ACCESS_KEY_ID` / `AWS_SECRET_ACCESS_KEY`.
11. **Verify from a developer machine**:

    ```bash
    aws s3 ls s3://proyecto-c-clinical-prod --profile test
    ```

    Expect an empty listing, no errors. `AccessDenied` means a typo in
    the inline policy — re-paste from step 9.

## Ops follow-ups (after live cutover)

- Cron: `0 2 * * * cd /srv/proyecto-c/backend && /srv/proyecto-c/backend/env/bin/python manage.py backfill_media --resume`
  until the `_BACKFILL_COMPLETE` sentinel exists at the bucket root.
- CloudWatch billing alarm at $30/mo on `EstimatedCharges` (proposal
  Gate 7).
- Cron: `0 3 * * * cd /srv/proyecto-c/backend && /srv/proyecto-c/backend/env/bin/python manage.py audit_log_retention --days=90`.
- Rotate the IAM access key every 90 days. Log rotation in 1Password
  under `AWS / proyecto-c-app-prod / rotation-log`.
- Confirm the logs bucket still has its retention bound: S3 →
  `proyecto-c-clinical-prod-logs` → Management → Lifecycle rules →
  `expire-access-logs`. Access logs carry `RemoteIP` and `Requester`,
  so they need a retention bound like any other personal data.

## Rollback

Flip `STORAGE_PROVIDER=local` in the production env and redeploy.
The signed-URL endpoint is bucket-only: it never serves local bytes,
so files that are not in the bucket keep returning 404 until the
backfill catches up.

There is **no** frontend feature flag that falls back to the local
`/media/...` alias, and there must not be one: that alias serves the
clinical record without authentication. Keep the Nginx `location
/media/` block restricted (`internal;`, see `docs/vps-setup-from-scratch.md`
§7 and §11.7) — the rollback restores the backend reads, not a public
media directory.
