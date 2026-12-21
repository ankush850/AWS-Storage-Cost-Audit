# AWS Storage Cost Audit

Automated cloud storage and cost auditing for AWS—combining **multi-account EBS waste discovery and safe remediation** (`ebs-audit` CLI), **lightweight waste & daily cost-spike classifiers** (`audit/`), and **Terraform-provisioned reporting infrastructure** (S3, AWS Glue, and Amazon Athena).

---

## What It Does

AWS Storage Cost Audit helps platform and FinOps teams find forgotten storage and idle spend across one or many AWS accounts:

| Capability | Module | Description |
|---|---|---|
| **Multi-account EBS scanning** | `src/ebs_audit/` | Discovers ACTIVE accounts via AWS Organizations (whole org, OU subtrees, or explicit account lists), assumes a least-privilege role (`sts:AssumeRole` + `ExternalId`), scans every enabled region in parallel, and estimates monthly/annual storage, IOPS, and throughput costs. |
| **Safe, reviewable cleanup** | `src/ebs_audit/plan.py` | Generates tamper-evident (SHA-256 checksummed), expiring deletion plans excluding protected tags (`DoNotDelete`, `ebs-audit:keep`). `apply-plan` re-verifies every volume, supports `--dry-run`, takes backup snapshots by default, and is idempotent across retries. |
| **Waste classifiers** | `audit/waste.py` | Pure-Python helpers taking EC2 `describe_volumes` / `describe_addresses` dicts to flag unattached EBS volumes (with grace period) and unassociated Elastic IPs. |
| **Daily cost spike detection** | `audit/spikes.py` | Flags daily spend anomalies that exceed both a trailing median multiplier (`factor`) and a minimum dollar delta (`min_abs`). |
| **Analytics & SQL reporting** | `terraform/` | Provisions a private S3 audit bucket, Glue Catalog database, Glue crawler (with trust-policy role), and enforced Athena workgroup for querying findings over time. |

---

## Architecture

```mermaid
flowchart LR
    subgraph Mgmt["Management / Tooling Account"]
        cli["ebs-audit scan"]
        audit["audit/ (waste & spikes)"]
        org[("AWS Organizations")]
        price[("Price List API")]
    end

    subgraph Members["Member Accounts (x N)"]
        role["EbsAuditRole (StackSet)"]
        ec2["EC2 Volumes & EIPs<br/>(all enabled regions)"]
    end

    subgraph Analytics["Reporting Lake (Terraform)"]
        s3[("S3 Audit Bucket")]
        glue["Glue Catalog + Crawler"]
        athena["Athena Workgroup"]
    end

    cli -->|ListAccounts / OUs| org
    cli -->|AssumeRole + ExternalId| role
    role --> ec2
    cli -.->|optional --live-pricing| price
    cli --> reports["reports/<br/>CSV · JSON · Markdown<br/>deletion-plan.json"]
    reports -->|human review| apply["ebs-audit apply-plan<br/>--dry-run → --yes"]
    apply -->|re-verify · snapshot · delete| role
    reports & audit --> s3 --> glue --> athena
```

For the original pipeline diagram and walkthrough, see [`docs/architecture.md`](docs/architecture.md), [`docs/WALKTHROUGH.md`](docs/WALKTHROUGH.md), and [`docs/STEP-BY-STEP.md`](docs/STEP-BY-STEP.md).

---

## Project Layout

```text
.
├── src/ebs_audit/          # Multi-account AWS Organizations EBS auditing CLI
│   ├── cli.py              # argparse CLI (scan, apply-plan), text/JSON logging, exit codes
│   ├── aws.py              # Only module importing boto3: SessionFactory (AssumeRole, caching, retries)
│   ├── accounts.py         # Organizations discovery (whole org or recursive OU subtree)
│   ├── scanner.py          # Parallel enabled-region discovery & unattached volume scanning
│   ├── pricing.py          # PriceBook (defaults, overrides, tiered IOPS) + live Price List API
│   ├── report.py           # CSV, JSON, and Markdown report writers
│   ├── plan.py             # Deletion plan build, checksum, expiry, verify, snapshot & delete
│   ├── models.py           # Typed dataclasses (Account, Volume, ScanError, ScanResult)
│   └── errors.py           # ClientError helpers & PlanError
├── audit/                  # Pure-Python dict-based waste & cost-spike functions
│   ├── waste.py            # unattached_volumes(), unassociated_eips()
│   └── spikes.py           # spikes() trailing-median anomaly detector
├── iam/                    # Least-privilege IAM policies & CloudFormation StackSet template
│   ├── management-account-policy.json
│   ├── member-read-policy.json
│   ├── member-delete-policy.json
│   └── member-role-stackset.yaml
├── terraform/              # S3 bucket, Glue catalog/crawler, IAM role, Athena workgroup
├── examples/               # Sample price overrides, CSV/Markdown reports, and deletion plan
├── tests/                  # Original audit tests, in-memory fake unit tests, and moto E2E tests
├── docs/                   # Architecture docs, SVG diagram, and hands-on walkthroughs
├── .github/workflows/ci.yml
├── Dockerfile
├── pyproject.toml
└── requirements-dev.txt
```

---

## Prerequisites

- **Python** 3.10+ (CI tests on 3.12)
- **Terraform** 1.6+ (for `terraform/`)
- **AWS credentials** with Organizations `ListAccounts` (management or delegated admin account) for org-wide scans, or use `--no-org` / `--accounts` for single or explicit accounts.
- **Member account role** (`EbsAuditRole`) deployed via [`iam/member-role-stackset.yaml`](iam/member-role-stackset.yaml) for cross-account scanning.

---

## Installation

### Local (editable install with dev tools)

```powershell
# Windows PowerShell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -e ".[dev]"
ebs-audit --version
```

```bash
# macOS / Linux
python -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
ebs-audit --version
```

### Docker

```bash
docker build -t aws-storage-cost-audit .
docker run --rm -e AWS_PROFILE=org-mgmt \
  -v ~/.aws:/home/app/.aws:ro \
  -v "$PWD/reports:/reports" \
  aws-storage-cost-audit scan --output-dir /reports
```

---

## Quick Start

### 1. Scan for unattached EBS volumes (`ebs-audit`)

```bash
# Read-only scan of the whole AWS Organization (volumes older than 30 days)
ebs-audit --profile org-mgmt scan --external-id "$EXTERNAL_ID"

# Single account only (no Organizations calls)
ebs-audit --profile dev scan --no-org --regions us-east-1,eu-west-1 --min-age-days 14

# Generate reports + a reviewable deletion plan
ebs-audit --profile org-mgmt scan --min-age-days 60 --plan --external-id "$EXTERNAL_ID"

# Check delete permissions without changing anything
ebs-audit --profile org-mgmt apply-plan reports/deletion-plan.json --dry-run --external-id "$EXTERNAL_ID"

# Execute after reviewing reports/*.md and reports/deletion-plan.json (snapshots first by default)
ebs-audit --profile org-mgmt apply-plan reports/deletion-plan.json --external-id "$EXTERNAL_ID"
```

#### Key `scan` flags

| Flag | Default | Purpose |
|---|---|---|
| `--min-age-days N` | `30` | Report only volumes created at least N days ago |
| `--no-org` | off | Scan only the caller account |
| `--accounts 1,2` | — | Explicit comma-separated account IDs |
| `--ou-ids ou-a,ou-b` | — | Scan only accounts under specified OUs (recursive) |
| `--exclude-accounts 1,2` | — | Skip specific accounts |
| `--regions r1,r2` | all enabled | Restrict scanned regions |
| `--role-name` | `EbsAuditRole` | Role assumed in member accounts |
| `--external-id` | — | ExternalId for cross-account trust policy |
| `--protect-tag KEY` | `DoNotDelete`, `ebs-audit:keep` | Extra tag keys that block deletion planning (repeatable) |
| `--price-file F` | — | JSON pricing overrides (see [`examples/prices.json`](examples/prices.json)) |
| `--live-pricing` | off | Fetch regional `$/GB-month` rates via AWS Price List API |
| `--output-dir D` | `reports` | Directory for generated CSV/JSON/Markdown reports |
| `--formats csv,json,md` | all | Report formats to emit |
| `--plan` | off | Also write `deletion-plan.json` |
| `--no-snapshot` | off | Plan deletion without pre-delete backup snapshots |
| `--plan-expiry-hours` | `72` | Deletion plan validity window |
| `--fail-on-findings` | off | Exit code `3` if deletable volumes exist (compliance gate) |
| `--max-workers` | `16` | Parallel account/region scan threads |

#### Exit codes

| Code | Meaning |
|---|---|
| `0` | Success |
| `1` | Fatal error (bad credentials, tampered/expired/invalid plan, aborted) |
| `2` | Partial success (some account/region scans or deletions failed) |
| `3` | `--fail-on-findings` triggered (deletable volumes found) |

#### Sample report output

See [`examples/sample-report.md`](examples/sample-report.md), [`examples/sample-report.csv`](examples/sample-report.csv), and [`examples/sample-deletion-plan.json`](examples/sample-deletion-plan.json) for example outputs from a simulated three-account organization.

---

### 2. Use the lightweight waste & spike helpers (`audit/`)

The `audit` package works directly with plain Python lists/dicts (ideal for unit tests, Lambda jobs, or Glue Python Shell scripts):

```python
import datetime as dt
from audit.waste import unattached_volumes, unassociated_eips
from audit.spikes import spikes

now = dt.datetime.now(dt.timezone.utc).replace(tzinfo=None)
ebs_findings = unattached_volumes(ec2_volumes, now, grace_days=3, account="111122223333", region="us-east-1")
eip_findings = unassociated_eips(ec2_addresses, account="111122223333", region="us-east-1")

# Flag days > 1.5x trailing 7-day median AND at least $50 above baseline
spike_indices = spikes([100.0] * 10 + [400.0], window=7, factor=1.5, min_abs=50.0)
```

---

### 3. Deploy the reporting infrastructure (`terraform/`)

```powershell
aws sso login
cd terraform
terraform init
terraform validate
terraform plan -out tfplan
terraform apply tfplan
```

Resources provisioned:
- `aws_s3_bucket.audit` (`audit-reports-<account_id>`) with public access fully blocked
- `aws_glue_catalog_database.audit` (`cost_audit`)
- `aws_iam_role.crawler` (`cost-audit-crawler`) trust policy *(attach `AWSGlueServiceRole` and S3 read permissions before running the crawler)*
- `aws_glue_crawler.audit` targeting `s3://<bucket>/audit/`
- `aws_athena_workgroup.audit` (`cost-audit`) outputting query results to `s3://<bucket>/athena/`

Example Athena query once findings are uploaded under `audit/`:

```sql
SELECT type, count(*) AS items, sum(monthly_cost) AS wasted_per_month
FROM cost_audit.audit
GROUP BY type
ORDER BY wasted_per_month DESC;
```

---

## Cross-Account IAM Setup

| File | Target | Purpose |
|---|---|---|
| [`iam/management-account-policy.json`](iam/management-account-policy.json) | Runner role | Organizations discovery, `sts:AssumeRole` into `EbsAuditRole`, optional `pricing:GetProducts` |
| [`iam/member-role-stackset.yaml`](iam/member-role-stackset.yaml) | Member accounts (StackSet) | Creates `EbsAuditRole` trusting only the runner ARN + `ExternalId` |
| [`iam/member-read-policy.json`](iam/member-read-policy.json) | Member role | Read-only EC2 region & volume inventory |
| [`iam/member-delete-policy.json`](iam/member-delete-policy.json) | Member role (optional) | Snapshot, tag new snapshots, delete only unprotected volumes |

Deploy `EbsAuditRole` across your Organization:

```bash
aws cloudformation create-stack-set \
  --stack-set-name ebs-audit-role \
  --template-body file://iam/member-role-stackset.yaml \
  --permission-model SERVICE_MANAGED \
  --auto-deployment Enabled=true,RetainStacksOnAccountRemoval=false \
  --capabilities CAPABILITY_NAMED_IAM \
  --parameters ParameterKey=TrustedPrincipalArn,ParameterValue=arn:aws:iam::111122223333:role/ebs-audit-runner \
               ParameterKey=ExternalId,ParameterValue="$EXTERNAL_ID" \
               ParameterKey=AllowDeletion,ParameterValue=false

aws cloudformation create-stack-instances \
  --stack-set-name ebs-audit-role \
  --deployment-targets OrganizationalUnitIds=r-abcd \
  --regions us-east-1
```

---

## Cost Estimation & Deletion Safety

**Cost formula (`src/ebs_audit/pricing.py`):**

```text
monthly = size_GiB × $/GB-month
        + billable_IOPS × $/IOPS-month      (gp3 above 3,000; io1 all; io2 tiered 32k / 64k)
        + billable_MiB/s × $/MiBps-month   (gp3 above 125 MiB/s)
```

- Built-in defaults reflect `us-east-1` on-demand list prices (`gp3` $0.08, `gp2` $0.10, `io1`/`io2` $0.125, `st1` $0.045, `sc1` $0.015, `standard` $0.05 per GB-month; snapshot upper bound $0.05/GB-month).
- Use `--live-pricing` for regional storage rates or `--price-file` for negotiated/EDP discounts.

**Deletion plan safeguards:**
1. `scan` is strictly read-only; deletion requires the separate `apply-plan` command.
2. Plans include a SHA-256 checksum (rejecting tampered/edited files) and default 72-hour expiry.
3. Volumes carrying `DoNotDelete` or `ebs-audit:keep` (plus any custom `--protect-tag`) are excluded from plans, re-checked at apply time, and blocked by IAM policy conditions.
4. Every volume is re-verified (`available`, unattached, unchanged size/type) right before acting.
5. Pre-delete backup snapshots are created and awaited by default, and re-used if a run is retried after interruption.
6. Interactive runs require typing `delete`; automation must explicitly pass `--yes`.

---

## Testing & CI

```bash
pytest                      # All unit tests (audit + fakes) and moto E2E tests
pytest --cov                # With branch coverage
ruff check src audit tests  # Lint (including Bandit security rules)
ruff format --check src audit tests
mypy                        # Strict type check on ebs_audit
```

GitHub Actions ([`.github/workflows/ci.yml`](.github/workflows/ci.yml)) runs linting, formatting, strict `mypy`, JSON validation for `iam/` and `examples/`, full `pytest`, CLI smoke test, and Terraform `fmt` / `init` / `validate`.

---

## Limitations

- **Volume age uses `CreateTime`:** EC2 does not expose the last detach timestamp. Protect tags and human review of `deletion-plan.json` guard recently detached long-lived volumes.
- **List pricing defaults:** Built-in prices omit EDP/private discounts and taxes unless overridden via `--price-file`.
- **STS session duration:** Assumed-role sessions last up to 1 hour; shard very large organizations with `--ou-ids`.
- **Terraform crawler permissions:** `aws_iam_role.crawler` defines the assume-role trust policy only; attach `AWSGlueServiceRole` and bucket read access before executing the Glue crawler.

---