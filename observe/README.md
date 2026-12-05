# Traffic dashboard

One static page that shows how fast each site uses its CloudFront flat-rate plan, and how edge
traffic, origin load and the databases move together. It runs on the operator machine, reads
AWS with the read-only [`amazon-observability-read`](../infra/iam/observability-read.md)
profile. Each week it also freezes a report that says what moved since the last one. The only
AWS write is the optional upload of the page and the reports to a private S3 bucket, with its
own key, so the sites can show them to their admins.

## What the page shows

1. **CloudFront plan this month, per site.** Counted requests so far, the allowance, a
   month-end forecast, and the days the 50%, 80% and 100% marks were passed or will be.
   - Counted requests are the web ACL's `AllowedRequests`. Requests the WAF blocks don't count
     against the plan.
   - In a plan's first month the allowance is an estimate, cut to the days left. AWS doesn't
     publish how it sets a first partial month.
   - The forecast assumes the last 7 whole days' average holds. Today and the day a plan began
     are left out of the average.
2. **Who sends the traffic.** From the CloudFront access logs, per UTC day:
   - Requests per day, stacked by sender: Meta in-app browsers, other browsers, search
     engines, other bots, scanners the WAF let through, and requests refused with a 403.
   - Counted requests per page view: every request a visit makes, divided by the HTML pages
     served. Fixes that cut requests per visit should push it down.
   - The most-viewed title pages over the last 7 days. For each: views, the share from Meta
     (the link carried Meta's ad click ID, or the page opened in Meta's in-app browser),
     requests and bytes per view, and a column per day. Each title opens to the files its page
     drew (images, video, audio, documents, styles, scripts), with requests and bytes. It
     lists the 15 biggest by bytes and says how many files there were in all. Any day in the
     span with no logs, or a file list the query cut short, is named beside the totals.
   - A file counts toward a title when its request names that title's page as the referrer.
     Files a page loads through a stylesheet (fonts) name the stylesheet instead and count
     toward no title. The card says what share of counted requests no title claims.
3. **Rate limits.** A stand-in for the WAF's own count, from the access logs. For each WAF rate
   rule, each day's 20 busiest addresses by clock-aligned 5-minute bins are counted again
   minute by minute, from 5 minutes before midnight so a burst across midnight counts whole:
   - "5 min" is an address's busiest 5 whole minutes. A rule's window can start mid-minute, so
     the true peak can be higher, up to "Up to", the busiest 6 whole minutes. Over 7 days the
     page keeps each address's highest of each, even when they come from different days.
   - An address left out had no aligned bin above the 20th address's, and a 5-minute window
     spans at most two bins, so it sent at most twice that. The page states that bound.
   - Badges: "Over" when 5 whole minutes reached the limit, "Could reach" when only 6 did, and
     "Near" at 80%. "Highest" is the largest 5-minute count; rows sort by "Up to". The
     verdict speaks for the recounted addresses. It says no address came near the limit only
     when every day in the span was measured, no row cap was hit, midnight was covered, and
     every bound, the left-out one included, stayed under 80%. Otherwise it speaks only for
     the minutes read and names what it leaves out.
   - The rules, limits and scopes come from the web ACL. Requests the scanner rule blocks are
     left out, because they never reach the rate rules.
4. **Errors and heavy files.** Per site over the last 7 days: the paths that returned 404 most,
   and the files that sent the most bytes, with the size per request.
5. **Cost.** From Cost Explorer: FYC's cost so far this month, a month-end projection, last
   month, the daily rate, and Lightsail CDN overage. A stacked chart shows FYC's cost per day
   since the start of last month, split into Lightsail instances, databases, snapshots, CDN
   plans, CDN overage, and CloudFront plans. A table lists every service for three months.
   - The account holds other clients' work too. The services in `fyc_services` count as FYC
     whole. For `tagged_services` (WAF and Route 53), only cost carrying `cost_tag` counts as
     FYC. Until a tag is set and active, the page says FYC totals leave those out.
   - The projection is the month's settled days plus the daily rate for the rest. The rate
     averages the last three settled days (AWS posts a day late), leaving out any charge that
     stopped on the latest one. AWS's own forecast isn't used: it learns from past months and
     predicted the old CDN spend after the move.
6. **Edge and origin, last 14 days.** Hourly charts on one time axis: requests at the edge,
   requests sent to the origin (CloudFront misses, from the access logs), production instance
   CPU and burst capacity, and database CPU and connections. Hovering one chart marks the same
   hour in all of them.

A table under the plan charts lists counted requests per day. All times are UTC.

Every number runs up to the end of the stored data, not the build time, so rebuilding the
same files later shows the same page. When the data is more than 3 hours older than the build,
a banner says so.

### Change marks

Daily and hourly charts draw a vertical line for each change listed in `data_dir/marks.json`,
so a fix's effect shows. Keep it by hand until deploy tags exist:

```json
[{ "at": "2026-11-25T21:50:00Z", "label": "#613 fix" }]
```

## Weekly reports

Each build overwrites the page, so the numbers it showed are gone the next day. A weekly report
keeps them: `reports/2026-W49.json` holds the numbers the report compares, and
`reports/2026-W49.html` is the page as the week ended, never rebuilt.

The report opens with "What moved", five items at most, then the rest under "more":

- **Change:** this week against last. Requests per day, page views, Meta in-app share,
  requests per view, 404s, each title's views and requests per view, and FYC cost.
- **Drift:** last report's month-end forecast against this one, for plan usage and cost. Only
  within one month: the allowance resets each month.
- **Restated:** last report's week worked out again from today's data, when it moved: requests,
  page views, 404s, each part of the traffic mix, each top title's views and requests per
  view, each rate rule's peak, and the week's cost. A stored zero counts: 0 → 7,000 is a
  correction. Cost Explorer settles days late, and late logs arrive.
- **Status:** a rate rule moving between clear, near, could reach and over; a plan mark
  passed; a plan mark coming into this month's forecast. These come first.

A change or drift counts at 5% or more and at least 1,000 requests or $1. A restatement counts
at 0.5%, and for cost at least $0.50. The rest rank by how far they moved.

The report says when there is nothing to compare yet, when the last stored report isn't the week
before, and when the code changed between reports (the snapshot holds the Git commit). Below
the summary, tables put this week, last week and the change side by side, per site: the
totals, plan used against how much of the month has gone, the traffic mix, the top titles and
the rate rules; then cost. The full page follows. Snapshots hold no addresses.

The snapshot keeps every title's views, not only the top ten, so a title that leaves the top
list keeps its real count. A week's cost month comes from its Sunday: a report for a week
ending on the 31st shows that month to date, and the new month's outlook only as a note.
Rebuilding an older week never moves `latest.json` back, and the sites never email a week at
or before the last one they sent.

`latest.json` names the daily page's coverage and the newest report, with its first five moves.
The sites' dashboard widget and weekly email read it.

## Set up

The dashboard runs on the devbox; the sites only read what it uploads. Nothing here needs an
ID written down: `run.py init` reads every name from the account. Do these in order.

**AWS, once, as an IAM administrator:**

1. Create the read profile `amazon-observability-read` on the devbox
   ([its page](../infra/iam/observability-read.md)). It finds the config's names and reads the
   data.
2. Create the report bucket, tagged `purpose` = `observe-reports`, and its two keys
   ([their page](../infra/iam/observability-reports.md)). Store the write key on the devbox as
   the profile `amazon-observability-reports-write`. The read key goes only into the sites'
   `.env` (step 7).
3. Tag FYC's WAF and Route 53 resources for cost with the `amazon-cost-manage` profile, and
   activate the tags in the Organization's management account ("Cost tags" below).

**The devbox:**

4. Write the config. `--data-dir` is an absolute folder outside the repo for the day files and
   pages:

   ```bash
   python3 /abs/path/_server/observe/run.py init --data-dir /abs/path/observe-data
   ```

   It writes `config.json` beside `run.py` (Git ignores it) and prints what it found:
   - **Instance:** the Lightsail instance tagged `System` = `amazon-fyc` and
     `Environment` = `production`.
   - **Sites:** one per active CloudFront flat-rate plan whose web ACL is named
     `fyc-<site>`. The plan pairs the distribution with its ACL, and the access-log group is
     `fyc-<site>-access`.
   - **Databases:** every Lightsail managed database in `us-west-2`.
   - **Upload:** the one bucket tagged `purpose` = `observe-reports`. Without it, `init` says
     why and leaves `upload` out; the page and reports then stay on the devbox.

   `config.example.json` shows every field. Run `init` again whenever any of these changes. It reads the names fresh and keeps
   `data_dir`, the labels and the optional settings. Edit a label in `config.json` to rename
   a line on the page. `fyc_services` (optional) lists the Cost Explorer services that hold
   only FYC resources; it defaults to Amazon Lightsail and CloudFront Flat-Rate Plans.
5. Collect, build and upload once: `run.py refresh`, then `run.py upload` ("Run" below).
   Open `index.html` in the data folder.
6. Schedule the two cron lines under "Run".

**The servers:**

7. Add the four `FYC_OBSERVE_*` lines to both sites' `.env` on each instance that should show
   the reports ([the reports page](../infra/iam/observability-reports.md), "Site settings").
8. Converge each instance ([`infra/README.md`](../infra/README.md), "Converge and status"). It
   installs the plugin in both sites and, on production only, the weekly email cron.
   Production converges from `master`, so this code must be on `master` first.
9. Check: `sudo amazon-server-converge status` shows the `traffic reports` group with no
   warning, and **Dashboard → FYC traffic** on each site shows the uploaded page.

### Cost tags (FYC's part of WAF and Route 53)

**Why.** The AWS account holds other clients' work too. Lightsail and the CloudFront flat-rate
plans hold only FYC resources, so the page counts their whole cost as FYC's. WAF and Route 53
are shared. Cost Explorer can split a shared service only by a cost allocation tag. Until FYC's
share carries one, the cost section leaves WAF and Route 53 out of the FYC totals and says so.

**The tags.** FYC's resources carry the house tags `client` = `amazon` and `project` = `fyc`.
The page splits cost by the `cost_tag` in `config.json`; `init` writes `project` = `fyc`.
`tagged_services` (optional) names the shared services it splits, and defaults to AWS WAF and
Amazon Route 53.

**Who.** Steps 1 and 2 run in this account with the
[`amazon-cost-manage`](../infra/iam/cost-manage.md) profile. Tag any new FYC web ACL or zone
the same way. This account is a member of an AWS Organization, and only the Organization's
management account can turn a tag on for billing, so steps 3 and 4 run there, as a user with
billing access.

1. **Tag the web ACLs.** Every web ACL named `fyc-*`, production and staging, for both sites.
   List them, then tag each one by its ARN:

   ```bash
   aws wafv2 list-web-acls --profile amazon-cost-manage --region us-east-1 --scope CLOUDFRONT \
     --query "WebACLs[?starts_with(Name,'fyc-')].[Name,ARN]" --output text
   aws wafv2 tag-resource --profile amazon-cost-manage --region us-east-1 \
     --resource-arn <acl-arn> --tags Key=client,Value=amazon Key=project,Value=fyc
   ```

2. **Tag the hosted zones.** The zone for each site's domain. Each site's flat-rate plan lists
   its zone ([`cost-manage.md`](../infra/iam/cost-manage.md), "Look up the zone IDs"). Tag each
   by its ID:

   ```bash
   aws route53 change-tags-for-resource --profile amazon-cost-manage \
     --resource-type hostedzone --resource-id <zone-id> \
     --add-tags Key=client,Value=amazon Key=project,Value=fyc
   ```

3. **Turn the tags on for billing, in the management account.** A tag on a resource does
   nothing for cost until the management account activates its key. A new key shows up there
   up to 24 hours after a resource first carries it, and activation can take up to 24 hours
   more. Sign in to the management account and open Billing and Cost Management → Cost
   allocation tags → User-defined cost allocation tags. Select `client` and `project`, then
   choose Activate. The keys apply across the Organization, so other members' resources with
   the same tags count too; the page's FYC split reads only this account's costs.

4. **Backfill past months (optional), in the management account.** An activated tag splits
   cost from then on, so earlier months stay shared. On the same page, Backfill tags applies
   the active tags up to twelve months back, from the first day of a month. It adds a tag only
   for the time a resource carried it, so it helps only where the tags were already on. AWS
   takes one backfill request a day.

5. **Check.** A day after activation, read costs again and rebuild the page:

   ```bash
   python3 /abs/path/_server/observe/run.py collect --costs
   python3 /abs/path/_server/observe/run.py build
   ```

   The cost section's note changes from "No cost carries the tag project=fyc yet" to "FYC
   totals include AWS WAF and Amazon Route 53 costs tagged project=fyc".

## Run

From this directory, with Python 3.11 or later and the AWS CLI:

```bash
python3 run.py refresh            # collect new days, then build the page
python3 run.py collect --since 2026-11-25
python3 run.py build
python3 run.py report             # freeze the last whole week's report, once
python3 run.py report --week 2026-W49
python3 run.py upload             # copy the page and the reports to the bucket
```

- `collect` reads every day from `--since` (default: 13 days ago) to today that isn't stored
  as complete. A day is complete two hours after it ends, once log delivery has caught up.
- `collect` also reads Cost Explorer, once per UTC day: two calls at $0.01 each, three with a
  `cost_tag`. `--costs` reads it again the same day.
- `build` writes `index.html` in `data_dir`. Open it in a browser.
- `report` freezes the last ISO week (UTC, Monday to Sunday) that the data covers to its end.
  It does nothing if that week is already reported; `--week` names a week and rebuilds it.
- `upload` puts each new or changed report, then `index.html` as `latest.html`, then
  `latest.json`, in the bucket, one file at a time: its key can put but not list.
  `uploaded.json` in `data_dir` remembers what went up. The day files stay here: they hold
  full addresses.

Run it from cron on the devbox. Cron's own `PATH` holds neither Homebrew nor a user-installed
Python, and macOS's `/usr/bin/python3` is older than 3.11. So the crontab sets a `PATH` with the
folders that `command -v aws python3` prints, and appends each run's output to a log:

```cron
PATH=/abs/path/to/python/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin
0 1 * * * python3 /abs/path/_server/observe/run.py refresh >> /abs/path/observe-data/cron.log 2>&1 && python3 /abs/path/_server/observe/run.py upload >> /abs/path/observe-data/cron.log 2>&1
0 2 * * 1 python3 /abs/path/_server/observe/run.py report >> /abs/path/observe-data/cron.log 2>&1 && python3 /abs/path/_server/observe/run.py upload >> /abs/path/observe-data/cron.log 2>&1
```

Cron reads these times in the devbox's local time zone. Production's email job checks the
bucket every hour on Mondays and Tuesdays (UTC), so these times need not line up with it.
Install the lines with `crontab - < file`, after `crontab -l` shows what is already there.

A first collect of two weeks takes about nine minutes, mostly waiting on Logs Insights. Later
runs read only today and any unfinished day.

## Data

Each day is one JSON file in `data_dir/days/`:

- Per site and hour: counted, blocked and total requests, bytes sent, and origin fetches.
- Per site and day: requests by sender; page views in total and per title; per title, the
  requests and bytes its page drew and every file (`title_assets_complete` is false when the
  query's row cap cut the list); each rate rule's recounted addresses with their peak and
  bound (whole addresses, with the sender), the bound for the rest (`others_max`), and where
  its count began (`from`); and the top 25 paths by 404s and by bytes sent.
- `logs` per site says whether those came from the logs (`read`), were kept from an earlier
  read (`kept`), or don't exist (`unavailable`: before the log group began, or past its
  retention). Unavailable isn't zero: the page leaves those days out.
- `covered_until` is the moment the day's data runs to.
- Per hour: the instance's CPU peak and burst low, and each database's CPU and connection
  peaks.

A day file records its format version. When the collector's version is newer, `collect` reads
the day again. Whatever AWS no longer has (Lightsail metrics after 14 days, access logs after
30) keeps its stored values.

`costs.json` holds every Cost Explorer read so far: cost per service per month, and FYC's cost
per service and usage type per day. Each read covers three months and two months of days; it
replaces the months and days it covers, since recent amounts move until they settle, and keeps
the rest. A failed tagged read keeps the stored tagged days and records `tagged_error`, so the
page treats the tagged part as unknown until a read succeeds. The page draws this month and
last.

`reports/` holds one snapshot and one frozen page per reported week, kept for good.
`latest.json` names the newest page and report for the upload.

`plans.json` holds each distribution's plan tier and start time. `rules.json` holds each web
ACL's rate rules as last read: name, limit, window, action and path scope.

AWS keeps the access and WAF logs 30 days and Lightsail metrics 14 days. The day files are the
long-term record, so keep `data_dir` and collect at least every 13 days.

The day files hold whole viewer addresses for the rate watch, so `data_dir` stays on the
operator machine. The page shows only the first two parts of each address.

## Cost

Each collect runs about eleven Logs Insights queries per site per day, each scanning that day's
access logs (tens of MB): cents per day. CloudWatch and Lightsail reads at this size cost
nothing or close to it. Cost Explorer costs $0.02 to $0.03 a day.

## Test

```bash
python3 -m unittest discover -s tests -t .
uvx ruff check . && uvx ruff format --check .
php wp-plugin/tests/plugin-test.php    # the sites' report plugin, against stubbed WordPress
```

The plugin lives in `wp-plugin/fyc-observe/`. Converge installs it into each site
([`infra/README.md`](../infra/README.md), "Converge and status").
