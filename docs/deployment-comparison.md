# Deployment Comparison: Local vs VM vs Managed Container

Scope: running the PayLink stack (app, PostgreSQL, three mock billers).

Prices checked on: 17 December 2026, using the AWS Pricing Calculator and the Google Cloud Pricing Calculator. Prices change, so re-check before final submission.

## 1. Options

| Option | What it is | Service used for the estimate |
|---|---|---|
| Local (docker compose) | Runs on a developer machine or GitHub Codespace | Our current setup |
| VM | A cloud virtual machine where Docker runs the compose stack | AWS EC2, Linux, On-Demand |
| Managed container service | The cloud runs and scales the container for us | Google Cloud Run, Service, Instance-based billing |

## 2. Estimate assumptions

| Item | Value |
|---|---|
| Compute size | 2 vCPU, 4 GiB RAM |
| Running time | 24 hours a day, about 730 hours per month |
| Minimum instances (Cloud Run) | 1 |
| Operating system (EC2) | Linux |
| Requests (Cloud Run) | 1 million per month (cost shown as $0.00) |
| Region (Cloud Run) | me-central2 (Dammam) |
| Region (EC2) | Africa (Cairo), see the note in section 6 |
| Database | Not included in either estimate, see section 6 |

## 3. Cost per month

| Option | Monthly cost (USD) | Source | Date checked |
|---|---|---|---|
| Local (docker compose) | $0 (no hosting fee; uses our own machine or Codespace) | Not applicable | 17 Dec 2026 |
| VM (AWS EC2, Linux, Shared Instances) | $3.94 | calculator.aws (AWS Pricing Calculator estimate) | 17 Dec 2026 |
| Managed container (Google Cloud Run, 2 vCPU, 4 GiB, min 1 instance) | $73.25 | Google Cloud Pricing Calculator, estimate | 17 Dec 2026 |

Twelve-month total for the VM estimate: $47.28 (from the AWS estimate summary).

## 4. Comparison

| Criterion | Local | VM (EC2) | Managed container (Cloud Run) |
|---|---|---|---|
| Cost per month | $0 | $3.94 (estimate) | $73.25 (estimate) |
| Database | Container on the same machine | Container on the same VM, no extra cost in the estimate | Needs a managed database such as Cloud SQL (extra cost, not included) |
| Scaling | None, one machine | Manual: resize the instance or add instances | Automatic, configured by minimum and maximum instances |
| Availability | Stops when the laptop or Codespace stops | We must monitor and restart the VM | The provider restarts failed instances |
| Operations work | None | We patch the OS, manage Docker, backups, and TLS | Lower: the provider manages the hosts |
| Security | Development secrets in compose file | We manage secrets, firewall rules, and TLS | Secrets in the provider's secret store (setup needed) |
| Risk | Single point of failure; not for real money | Misconfiguration, unpatched OS | Vendor lock-in; mock billers would need hosting too |
| Fit for PayLink | Good for the lab demo and tests | Simple pilot option, cheapest cloud option | Best target for production, more setup |

## 5. Rollback on each option

- **Local:** `git checkout <sha> && docker compose up -d --build`
- **VM:** the same commands over SSH, or the CI deploy job pointed at the VM.
- **Managed container:** route traffic back to the previous revision (the provider keeps old revisions).

## 6. Notes on the estimates

- **Cloud Run billing model:** the estimate uses request-based billing ("Charged only when processing requests"). For an app that runs 24/7, instance-based billing is more realistic and would give a higher figure. The $73.25 is therefore a lower bound for a 24/7 service.
- **Region mismatch:** the Cloud Run estimate uses me-central2 (Dammam) and the EC2 estimate uses Africa (Cairo). The AWS calculator did not offer the same region, so the two figures are indicative, not an exact comparison.
- **EC2 instance type:** the $3.94 monthly price is low for t3.medium On-Demand Linux. It may match a smaller instance. The estimate should be checked to confirm the instance type before the figure is used in the final report.
- **Database cost:** neither estimate includes a managed PostgreSQL service. On the VM, PostgreSQL runs in a container. On Cloud Run, Cloud SQL would be needed and would add cost.

## 7. Recommendation

For the lab, the local compose stack is the right choice: it costs nothing, meets the brief, and is fully reproducible. Between the two cloud options, the VM estimate is much cheaper, but it leaves the team with the most operations work (OS patching, backups, TLS, monitoring). Cloud Run costs more on the estimate, but the provider handles hosts and restarts, which makes it the safer target for production. Before real money flows through PayLink, Cloud Run would also need Cloud SQL and a secret store, and those costs must be added to its estimate.

## 8. Sources and evidence

| Item | Source | Date checked | Evidence file |
|---|---|---|---|
| VM estimate (EC2) | calculator.aws | 17 Dec 2026 | `docs/deployment-evidence/01-ec2-estimate.png` |
| Managed container estimate (Cloud Run) | Google Cloud Pricing Calculator | 17 Dec 2026 | `docs/deployment-evidence/02-cloudrun-estimate.png` |