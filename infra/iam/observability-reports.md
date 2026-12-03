# Traffic reports bucket and keys: `amazon-observability-reports-write` and `amazon-observability-reports-read`

The traffic dashboard (`observe/`) uploads its daily page and weekly reports to a private S3
bucket. The sites read them back for **Dashboard → FYC traffic** and the weekly email
(`observe/wp-plugin/`). Two keys, one per direction, and neither can do the other's job:

| User | Used by | Can |
| --- | --- | --- |
| `amazon-observability-reports-write` | the devbox, as the CLI profile `amazon-observability-reports-write` | Put objects under `observe/` |
| `amazon-observability-reports-read` | each WordPress site, through its `.env` | Read and list objects under `observe/` |

The `amazon-observability-read` profile stays read-only and never touches this bucket.
Lightsail instances can't take IAM roles, so the site key lives in each site's `.env`.

Every name below in angle brackets is a placeholder. `<bucket>` is the bucket's full name,
suffix included (next section). Real bucket names stay out of this repository: the full name
contains the AWS account ID.

## Create the bucket

As an IAM administrator, in the Lightsail instance's region (`us-west-2`), so the bucket sits
beside the sites that read it. Use the same region for `FYC_OBSERVE_REGION` below.

Create it in the **account Regional namespace**, not the global one. No other AWS account can
ever create a bucket with that name, so the name can't be taken first or squatted. Its full
name is `<prefix>-<account-id>-<region>-an`, for example
`amzn-s3-demo-bucket-111122223333-us-west-2-an`. The suffix counts toward S3's 63-character
limit, which leaves 37 characters for the prefix in `us-west-2`. The name has no dots, so the
sites' virtual-hosted HTTPS requests work, and the plugin accepts it. AWS's page:
[namespaces for general purpose buckets](https://docs.aws.amazon.com/AmazonS3/latest/userguide/gpbucketnamespaces.html).

1. S3 → Create bucket. **Bucket namespace:** Account Regional namespace. Enter the prefix
   `<prefix>`; the console adds `-<account-id>-<region>-an`. Note the full name: it is
   `<bucket>` everywhere below, in both policies and each site's `.env`. The devbox finds it
   by its tag (step 5).
2. **Block all public access:** on (all four settings).
3. **Object ownership:** ACLs disabled (bucket owner enforced), the default.
4. **Default encryption:** SSE-S3 (Amazon S3 managed keys), with the bucket key on. SSE-S3 needs
   no KMS permission in either policy; an SSE-KMS key would.
5. **Tags:** `client` = `amazon`, `project` = `fyc`, and `purpose` = `observe-reports`. `run.py init` on the
   devbox finds the bucket by the `purpose` tag, so no document or config needs its name. A
   bucket made before this tag existed: add it under Properties → Tags.
6. No lifecycle rule: reports are kept for good, tens of MB a year.

The same steps from the CLI, with an administrator profile. The CLI doesn't add the suffix:
pass the full name. In `us-east-1`, leave out `--create-bucket-configuration`.

```bash
aws s3api create-bucket --bucket <bucket> --bucket-namespace account-regional \
  --region <region> --create-bucket-configuration LocationConstraint=<region>
aws s3api put-public-access-block --bucket <bucket> --public-access-block-configuration \
  BlockPublicAcls=true,IgnorePublicAcls=true,BlockPublicPolicy=true,RestrictPublicBuckets=true
aws s3api put-bucket-encryption --bucket <bucket> --server-side-encryption-configuration \
  '{"Rules":[{"ApplyServerSideEncryptionByDefault":{"SSEAlgorithm":"AES256"},"BucketKeyEnabled":true}]}'
aws s3api put-bucket-tagging --bucket <bucket> --tagging \
  'TagSet=[{Key=client,Value=amazon},{Key=project,Value=fyc},{Key=purpose,Value=observe-reports}]'
```

The bucket gets no bucket policy: leave its **Permissions → Bucket policy** empty. Access comes
only from the two customer managed IAM policies below, each attached to its own group.

## What the bucket holds

Only the `observe/` prefix is used:

- `observe/latest.html` and `observe/latest.json`: today's page, and a summary that points at the
  latest weekly report.
- `observe/reports/YYYY-Www.html` and `.json`: one frozen report per ISO week.

The day files never leave the devbox: they hold full addresses.

The site screens can name only `latest.html`, `latest.json` and `reports/YYYY-Www.html`; the
plugin refuses every other key before it signs a request.

## Write policy: `amazon-observability-reports-write`

A customer managed policy, not a bucket policy. IAM → Policies → Create policy → JSON. Paste
this, put the bucket's full name in place of `<bucket>`, and name the policy
`amazon-observability-reports-write`.

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Sid": "PutReports",
      "Effect": "Allow",
      "Action": "s3:PutObject",
      "Resource": "arn:aws:s3:::<bucket>/observe/*"
    }
  ]
}
```

- Put only: it can't read, list or delete, so a leaked devbox key can overwrite a report but
  can't read the traffic and cost history.
- The upload puts each file by name with `aws s3 cp`, never `aws s3 sync`, because sync lists
  the bucket first and this key can't. It remembers what it put in `uploaded.json` in the
  dashboard's data folder, so unchanged reports aren't sent again.
- An overwrite is the only damage it can do, and the next daily run puts `latest.*` back.

## Read policy: `amazon-observability-reports-read`

A customer managed policy, like the write policy. IAM → Policies → Create policy → JSON. Paste
this, put the bucket's full name in place of `<bucket>` (twice), and name the policy
`amazon-observability-reports-read`.

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Sid": "ReadReports",
      "Effect": "Allow",
      "Action": "s3:GetObject",
      "Resource": "arn:aws:s3:::<bucket>/observe/*"
    },
    {
      "Sid": "ListReports",
      "Effect": "Allow",
      "Action": "s3:ListBucket",
      "Resource": "arn:aws:s3:::<bucket>",
      "Condition": {
        "StringLike": {
          "s3:prefix": "observe/*"
        }
      }
    }
  ]
}
```

- `ListBucket` is a bucket action, so its resource is the bucket and the `s3:prefix` condition
  keeps it to `observe/`. The week picker lists `observe/reports/`.
- Without `ListBucket`, a missing object answers 403 instead of 404, and the screen can't tell
  "not uploaded yet" from "access denied".

AWS defines the actions and the condition key in the
[S3 authorization reference](https://docs.aws.amazon.com/service-authorization/latest/reference/list_amazons3.html).

## Create the groups, users and keys

Follow the [rules for every profile](../IAM.md#rules-for-every-profile): one user, one group,
one policy, no console password.

1. Create a group named `amazon-observability-reports-write` and attach the customer managed
   policy of the same name. Create the user `amazon-observability-reports-write` in it.
   Create one access key and store it on the devbox with the
   [non-echoing form](access-keys.md), under the profile `amazon-observability-reports-write`.
   The devbox config names that profile (next section).
2. Create a group named `amazon-observability-reports-read` and attach the customer managed
   policy of the same name. Create the user `amazon-observability-reports-read` in it. Create
   one access key. It goes into each site's `.env` ("Site settings" below), never into a CLI
   profile, Git, a ticket or chat.

## Devbox settings: `observe/config.json`

The write side lives on the devbox, in `observe/config.json` in the `_server` checkout the
dashboard runs from. Git ignores that file. `run.py init` writes it
([`observe/README.md`](../../observe/README.md), "Set up"), and finds the bucket by its
`purpose` tag through the read profile. It writes this `upload` block:

```json
"upload": {
  "profile": "amazon-observability-reports-write",
  "bucket": "<bucket>",
  "region": "us-west-2",
  "prefix": "observe/"
}
```

When `init` can't find exactly one tagged bucket, it says why and leaves the block out. Then
`run.py upload` stops with "no upload set in the config", and the page and reports stay on the
devbox.

## Site settings: each site's `.env`

The read side lives in the `.env` of **both** WordPress sites, AMPAS and Guilds, on each
instance that should show the reports (staging, production or both):

- `/var/www/html/amazon-studios-ampas/.env`
- `/var/www/html/amazon-studios-guilds/.env`

Both files get the same five lines. One read key serves both sites: the report covers both, and
they share an instance.

| Name | Holds |
| --- | --- |
| `FYC_OBSERVE_BUCKET` | `<bucket>` |
| `FYC_OBSERVE_REGION` | the bucket's region |
| `FYC_OBSERVE_KEY_ID` | the `amazon-observability-reports-read` access key ID |
| `FYC_OBSERVE_SECRET` | its secret |
| `FYC_OBSERVE_PREFIX` | optional; defaults to `observe/` |

- Add them with an editor on the instance, as the checkout's owner, so no value lands in shell
  history or scrollback. Keep the file's owner, group and mode (`www-data`, `640`).
- Bedrock reads `.env` on each request, so no reload is needed.
- With any of the four required names missing, the screen and the widget say the reports aren't
  set up, and the weekly email sends nothing.
- `sudo amazon-server-converge status` checks the names (never the values) in its
  `traffic reports` group; a missing name warns.
- The site repositories' `.env.example` files gain nothing: the plugin lives in this repository.

## Verify

1. From the devbox, the write key can put under `observe/` and nothing else:

   ```bash
   aws s3api put-object --profile amazon-observability-reports-write --bucket <bucket> \
     --key observe/iam-check --body /dev/null
   aws s3api put-object --profile amazon-observability-reports-write --bucket <bucket> \
     --key iam-check --body /dev/null    # AccessDenied
   aws s3api get-object --profile amazon-observability-reports-write --bucket <bucket> \
     --key observe/iam-check /dev/null   # AccessDenied
   ```

   An administrator can delete `observe/iam-check` afterwards; the site screens never show it.

2. On each site, as an administrator, open **Dashboard → FYC traffic**:
   - "No dashboard page has been uploaded yet" means the key reads the bucket and nothing is
     there yet.
   - "S3 answered 403" means the key, the policy or the bucket name is wrong.
   - "The traffic reports aren't set up on this site yet" means a `.env` name is missing.

   The plugin caches a failed read for five minutes and a good one for an hour.

## Rotate a key

Rotate like the other keys ([`../IAM.md`](../IAM.md), rule 5), without a gap:

1. In IAM, create a second access key for the user.
2. **Write key:** store it under `amazon-observability-reports-write` with the
   [non-echoing form](access-keys.md).
   **Site key:** replace `FYC_OBSERVE_KEY_ID` and `FYC_OBSERVE_SECRET` in each site's `.env`.
3. Check that the next upload works (write key), or that **Dashboard → FYC traffic** still loads
   a report an hour later, once the copy read with the old key has left the cache (site key).
4. Deactivate the old key, then delete it once nothing failed.
