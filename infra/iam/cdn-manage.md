# CDN profile: `amazon-cdn-manage`

One key that runs the four FYC CloudFront distributions: settings, page caching, WAF rules, byte
alarms and the origin DNS records. It touches nothing outside the FYC sites.

## What this key can do

- **Distributions:** read and change the four FYC distributions (awards and guilds, production
  and staging), and clear their caches.
- **Functions:** update, test and publish the `fyc-*` CloudFront Functions, such as the
  page-cache key.
- **WAF:** read and change the `fyc-*` web ACLs, and read their logging setup and samples.
- **Byte alarms:** create, change and delete the `fyc-*` alarms, and add a subscriber to their
  `fyc-cdn-alarms` topic.
- **Log retention:** set retention on the `fyc-*` and `aws-waf-logs-fyc-*` log groups.
- **DNS:** read both zones, and point the two origin records (`origin.` and `origin.stg.` on the
  awards domain) at a new address. If the instance's static IP changes, this is the fix.
- **Certificates:** read the ACM certs and their renewal state.

## What it cannot do

- Create or delete a distribution, Function, web ACL or certificate.
- Touch any other client's distribution, web ACL or DNS. Every write names an FYC resource.
- Change any DNS record but the two origin A records.
- Touch Lightsail.
- Change a flat-rate plan. That's a billing choice, made in the console.

This key reads distribution settings, which hold the origin lockdown's `X-Origin-Auth` secret
(see [`../README.md`](../README.md), "Origin lockdown"). When a command reads a distribution,
print only the fields you need with `--query`.

## Look up the IDs

The policy names each distribution and DNS zone by ID. Read them in the console:

1. **CloudFront → Distributions:** the ID column. The Description column tells the four apart.
2. **Route 53 → Hosted zones:** the Hosted zone ID column.

Fill these in below:

| Placeholder | Value |
| --- | --- |
| `<awards-production-id>` | distribution with comment `amazon fyc awards production` |
| `<guilds-production-id>` | `amazon fyc guilds production` |
| `<awards-staging-id>` | `amazon fyc awards staging` |
| `<guilds-staging-id>` | `amazon fyc guilds staging` |
| `<awards-zone-id>` | the awards zone |
| `<guilds-zone-id>` | the guilds zone |

Once this key exists, it can list the same IDs:

```bash
aws cloudfront list-distributions --profile amazon-cdn-manage \
  --query "DistributionList.Items[?starts_with(Comment,'amazon fyc')].[Id,Comment]" --output table
aws route53 list-hosted-zones --profile amazon-cdn-manage \
  --query "HostedZones[?contains(Name,'amazonmgmstudios')].[Id,Name]" --output table
```

## Create the policy

Open IAM → Policies → Create policy → JSON, and paste this document with the IDs filled in.
Name it `amazon-cdn-manage`.

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Sid": "CloudFrontReadAll",
      "Effect": "Allow",
      "Action": [
        "cloudfront:GetCachePolicy",
        "cloudfront:GetOriginRequestPolicy",
        "cloudfront:ListCachePolicies",
        "cloudfront:ListDistributions",
        "cloudfront:ListFunctions",
        "cloudfront:ListOriginRequestPolicies"
      ],
      "Resource": "*"
    },
    {
      "Sid": "FycDistributions",
      "Effect": "Allow",
      "Action": [
        "cloudfront:CreateInvalidation",
        "cloudfront:GetDistribution",
        "cloudfront:GetDistributionConfig",
        "cloudfront:GetInvalidation",
        "cloudfront:ListInvalidations",
        "cloudfront:ListTagsForResource",
        "cloudfront:UpdateDistribution"
      ],
      "Resource": [
        "arn:aws:cloudfront::*:distribution/<awards-production-id>",
        "arn:aws:cloudfront::*:distribution/<guilds-production-id>",
        "arn:aws:cloudfront::*:distribution/<awards-staging-id>",
        "arn:aws:cloudfront::*:distribution/<guilds-staging-id>"
      ]
    },
    {
      "Sid": "FycFunctions",
      "Effect": "Allow",
      "Action": [
        "cloudfront:DescribeFunction",
        "cloudfront:GetFunction",
        "cloudfront:PublishFunction",
        "cloudfront:TestFunction",
        "cloudfront:UpdateFunction"
      ],
      "Resource": "arn:aws:cloudfront::*:function/fyc-*"
    },
    {
      "Sid": "WafReadAll",
      "Effect": "Allow",
      "Action": [
        "wafv2:CheckCapacity",
        "wafv2:DescribeManagedRuleGroup",
        "wafv2:ListAvailableManagedRuleGroups",
        "wafv2:ListWebACLs"
      ],
      "Resource": "*"
    },
    {
      "Sid": "FycWebAcls",
      "Effect": "Allow",
      "Action": [
        "wafv2:GetLoggingConfiguration",
        "wafv2:GetRateBasedStatementManagedKeys",
        "wafv2:GetSampledRequests",
        "wafv2:GetWebACL",
        "wafv2:ListTagsForResource",
        "wafv2:UpdateWebACL"
      ],
      "Resource": [
        "arn:aws:wafv2:us-east-1:*:global/webacl/fyc-*/*",
        "arn:aws:wafv2:us-east-1:*:global/managedruleset/*/*"
      ]
    },
    {
      "Sid": "FycAlarms",
      "Effect": "Allow",
      "Action": [
        "cloudwatch:DeleteAlarms",
        "cloudwatch:PutMetricAlarm"
      ],
      "Resource": "arn:aws:cloudwatch:us-east-1:*:alarm:fyc-*"
    },
    {
      "Sid": "FycAlarmTopic",
      "Effect": "Allow",
      "Action": [
        "sns:GetTopicAttributes",
        "sns:ListSubscriptionsByTopic",
        "sns:Subscribe"
      ],
      "Resource": "arn:aws:sns:us-east-1:*:fyc-cdn-alarms"
    },
    {
      "Sid": "FycLogRetention",
      "Effect": "Allow",
      "Action": "logs:PutRetentionPolicy",
      "Resource": [
        "arn:aws:logs:us-east-1:*:log-group:fyc-*",
        "arn:aws:logs:us-east-1:*:log-group:aws-waf-logs-fyc-*"
      ]
    },
    {
      "Sid": "ReadAlarmsLogsDnsCerts",
      "Effect": "Allow",
      "Action": [
        "acm:DescribeCertificate",
        "acm:ListCertificates",
        "cloudwatch:DescribeAlarms",
        "logs:DescribeLogGroups",
        "route53:GetChange",
        "route53:ListHostedZones",
        "route53:ListHostedZonesByName",
        "sts:GetCallerIdentity"
      ],
      "Resource": "*"
    },
    {
      "Sid": "FycZonesRead",
      "Effect": "Allow",
      "Action": [
        "route53:GetHostedZone",
        "route53:ListResourceRecordSets"
      ],
      "Resource": [
        "arn:aws:route53:::hostedzone/<awards-zone-id>",
        "arn:aws:route53:::hostedzone/<guilds-zone-id>"
      ]
    },
    {
      "Sid": "OriginRecords",
      "Effect": "Allow",
      "Action": "route53:ChangeResourceRecordSets",
      "Resource": "arn:aws:route53:::hostedzone/<awards-zone-id>",
      "Condition": {
        "ForAllValues:StringEquals": {
          "route53:ChangeResourceRecordSetsNormalizedRecordNames": [
            "origin.amazonmgmstudiosawards.com",
            "origin.stg.amazonmgmstudiosawards.com"
          ],
          "route53:ChangeResourceRecordSetsRecordTypes": ["A"]
        }
      }
    }
  ]
}
```

Why each statement is there:

- `CloudFrontReadAll`, `WafReadAll` and `ReadAlarmsLogsDnsCerts` hold reads that AWS defines
  without a resource, or that need the whole list. None of them changes anything.
- `FycDistributions` names the four distributions, so other clients' distributions stay out of
  reach.
- `FycWebAcls` also names AWS's managed rule sets, because changing a web ACL that uses them
  needs that.
- `OriginRecords` allows only an A record named `origin.` or `origin.stg.`.

AWS defines the actions in the authorization references for
[CloudFront](https://docs.aws.amazon.com/service-authorization/latest/reference/list_amazoncloudfront.html),
[WAF V2](https://docs.aws.amazon.com/service-authorization/latest/reference/list_awswafv2.html),
[CloudWatch](https://docs.aws.amazon.com/service-authorization/latest/reference/list_amazoncloudwatch.html),
[SNS](https://docs.aws.amazon.com/service-authorization/latest/reference/list_amazonsns.html),
[CloudWatch Logs](https://docs.aws.amazon.com/service-authorization/latest/reference/list_amazoncloudwatchlogs.html),
[Route 53](https://docs.aws.amazon.com/service-authorization/latest/reference/list_amazonroute53.html)
and [ACM](https://docs.aws.amazon.com/service-authorization/latest/reference/list_awscertificatemanager.html).

## Create the group, user, and profile

1. Create a group named `amazon-cdn-manage` and attach the policy to it.
2. Create a user named `amazon-cdn-manage` with no console password, in that group.
3. Create one CLI access key and store it with the [non-echoing form](access-keys.md), under
   the profile `amazon-cdn-manage`.

## Verify

Each call is read-only and prints no secret.

```bash
aws sts get-caller-identity --profile amazon-cdn-manage
aws cloudfront get-distribution-config --profile amazon-cdn-manage \
  --id <awards-production-id> --query 'DistributionConfig.Comment'
aws route53 list-resource-record-sets --profile amazon-cdn-manage \
  --hosted-zone-id <awards-zone-id> --query "ResourceRecordSets[?starts_with(Name,'origin.')].Name"
aws wafv2 list-web-acls --profile amazon-cdn-manage --region us-east-1 --scope CLOUDFRONT \
  --query "WebACLs[?starts_with(Name,'fyc-')].Name"
```

The first prints the `amazon-cdn-manage` user. The second prints `amazon fyc awards production`.
The third prints both origin names. The fourth prints the four `fyc-*` web ACLs.
