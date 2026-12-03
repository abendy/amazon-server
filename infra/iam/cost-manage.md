# Cost profile: `amazon-cost-manage`

One key for cost tracking. It puts the house tags on FYC's shared WAF and Route 53 resources and
turns those tags on for billing, so Cost Explorer can split FYC's part of a shared service. It
changes no setting, rule, record or plan.

## What this key can do

- **Tag the web ACLs:** add or change tags on the `fyc-*` web ACLs (CloudFront scope,
  `us-east-1`), and read their tags.
- **Tag the hosted zones:** add or change tags on the two FYC hosted zones, and read their tags.
- **Turn tags on for billing:** list the account's cost allocation tags, activate or deactivate
  a tag key, and request and list a backfill of past months.

## What it cannot do

- Change a web ACL's rules, a DNS record, a distribution or a plan.
- Tag any other client's web ACL or zone. Every tag write names an FYC resource.
- Remove a tag. It holds no untag action; remove one in the console.
- Read costs. That's [`amazon-observability-read`](observability-read.md).

## Before you create it

The `ce:` actions answer IAM users only after the account's root user turns on **IAM user and
role access to Billing information**. [`observability-read.md`](observability-read.md),
"Before you create it", has the steps. If that profile reads costs, it's already on.

## Look up the zone IDs

The policy names the two FYC hosted zones. Each site's CloudFront flat-rate plan lists its
zone. With the read profile:

```bash
aws pricing-plan-manager list-subscriptions --profile amazon-observability-read \
  --region us-east-1 --query "subscriptionSummaries[].resourceArns[]" --output text
```

Each plan prints its distribution, its `fyc-<site>` web ACL and its zone. The zone ID is the
part after `hostedzone/`. The plan with `fyc-awards` holds `<awards-zone-id>`, and the one with
`fyc-guilds` holds `<guilds-zone-id>`.

## Create the policy

As an IAM administrator, open IAM → Policies → Create policy → JSON. Paste this, put in the two
zone IDs, and name the policy `amazon-cost-manage`.

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Sid": "FindAcls",
      "Effect": "Allow",
      "Action": "wafv2:ListWebACLs",
      "Resource": "*"
    },
    {
      "Sid": "TagFycAcls",
      "Effect": "Allow",
      "Action": [
        "wafv2:ListTagsForResource",
        "wafv2:TagResource"
      ],
      "Resource": "arn:aws:wafv2:us-east-1:*:global/webacl/fyc-*/*"
    },
    {
      "Sid": "TagFycZones",
      "Effect": "Allow",
      "Action": [
        "route53:ChangeTagsForResource",
        "route53:ListTagsForResource"
      ],
      "Resource": [
        "arn:aws:route53:::hostedzone/<awards-zone-id>",
        "arn:aws:route53:::hostedzone/<guilds-zone-id>"
      ]
    },
    {
      "Sid": "CostAllocationTags",
      "Effect": "Allow",
      "Action": [
        "ce:ListCostAllocationTagBackfillHistory",
        "ce:ListCostAllocationTags",
        "ce:StartCostAllocationTagBackfill",
        "ce:UpdateCostAllocationTagsStatus"
      ],
      "Resource": "*"
    }
  ]
}
```

Why each statement is there:

- `FindAcls` lists the web ACLs so a command can find each `fyc-*` ACL's ARN. AWS defines
  `ListWebACLs` without a resource type.
- `TagFycAcls` limits tag reads and writes to the `fyc-*` web ACLs, production and staging.
- `TagFycZones` limits tag reads and writes to the two zones. `ChangeTagsForResource` can also
  remove a tag, but only on these two zones.
- `CostAllocationTags` uses actions that AWS defines without a resource type. They act on the
  account's tag keys, not on a resource.

AWS defines the actions in the authorization references for
[WAF V2](https://docs.aws.amazon.com/service-authorization/latest/reference/list_awswafv2.html),
[Route 53](https://docs.aws.amazon.com/service-authorization/latest/reference/list_amazonroute53.html)
and
[Cost Explorer](https://docs.aws.amazon.com/service-authorization/latest/reference/list_awscostexplorerservice.html).

## Create the group, user, and profile

1. Create a group named `amazon-cost-manage` and attach the policy to it.
2. Create a user named `amazon-cost-manage` with no console password, in that group.
3. Create one CLI access key and store it with the [non-echoing form](access-keys.md), under
   the profile `amazon-cost-manage`.

## Verify

Each call is read-only.

```bash
aws sts get-caller-identity --profile amazon-cost-manage
aws wafv2 list-web-acls --profile amazon-cost-manage --region us-east-1 --scope CLOUDFRONT \
  --query "WebACLs[?starts_with(Name,'fyc-')].Name"
aws route53 list-tags-for-resource --profile amazon-cost-manage \
  --resource-type hostedzone --resource-id <awards-zone-id>
aws ce list-cost-allocation-tags --profile amazon-cost-manage --region us-east-1 \
  --type UserDefined --query "CostAllocationTags[].[TagKey,Status]" --output text
```

The first prints the `amazon-cost-manage` user. The second prints the four `fyc-*` web ACLs. The
third prints the zone's tags. The fourth prints each user-defined tag key the account has seen,
with its status.

The tagging steps that use this key are in
[`observe/README.md`](../../observe/README.md), "Cost tags".
