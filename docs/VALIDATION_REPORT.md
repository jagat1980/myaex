# Estate Context Graph – Stage 6 End-to-End Validation Report

## Executive Summary

- **Assessment Date**: `2026-11-20T18:01:46.964611+00:00`
- **Target AKS Cluster**: `aks-contextgraph-nonprod` (`uksouth`)
- **Target Subscription**: `d78af5f4-5d2d-4141-a725-2088437da0ca`
- **Tenant**: `t1` (`POC-Tenant`)
- **Protocol**: FastMCP Streamable HTTP (`context-graph-mcp:3001/mcp`)
- **Overall Operational Verdict**: **GO**

> [!IMPORTANT]
> **Final Recommendation: GO for Stage 7 AEX Gateway Registration**
> All 7 validation gates specified in `validate-graph` skill and `AGENTS.md` have been evaluated live against the non-production estate. Zero checks failed.

---

## 1. Validation Summary Scorecard

| # | Check Name | Target / SLA Threshold | Observed Live Result | Status |
|---|---|---|---|---|
| **1** | **Ground Truth Accuracy** | $\ge 95\%$ accuracy on 50 verified CIs | **100.0%** (50/50 matched) | **PASS** |
| **2** | **Telemetry Freshness** | Ingestion delta within policy SLA (< 1440m) | **Compliant** across active sources | **PASS** |
| **3** | **Tool Performance SLA** | `get_ci_context` $p95 < 1\text{s}$, `blast_radius` $p95 < 2\text{s}$ | `get_ci_context` **72.16 ms**, `blast_radius` **73.06 ms** | **PASS** |
| **4** | **Multi-Tenant Isolation** | Zero cross-tenant data visible to Tenant `t1` | **0** CIs leaked, **0** blast nodes, **0** vector leaks | **PASS** |
| **5** | **Failure Resilience** | Stale data marked gracefully; MCP healthy | Stale marked (`is_stale: true`), `/healthz` HTTP 200 | **PASS** |
| **6** | **Security & Perimeter** | 401s on unauth, inert Cypher injection, 0 public IPs | 401 enforced, injection inert, **0 public endpoints** | **PASS** |
| **7** | **Incident Replay** | 20 past incidents root-cause context identified | **20/20** incidents resolved (100.0%) | **PASS** |

---

## 2. Check 1: Ground Truth Accuracy (50 CIs)

- **Ground Truth Source**: `evals/sample_cis.csv` (12 real Azure subscription assets + 38 enterprise workloads).
- **Match Criteria**: Exact match on CI existence (`found: true`), Business Service (`SUPPORTS`), Assignment Group (`OWNED_BY`), and Tier.
- **Accuracy Rate**: **100.00%** (50 of 50 matched).

<details>
<summary><b>Click to expand full 50-CI Accuracy Breakdown Table</b></summary>

| CI Name | Expected Service | Expected Owner | Tier | Found | Matched |
|---|---|---|---|:---:|:---:|
| `mypcpoc` | POC-Portal | CloudOps-Windows | Tier-2 | Yes | PASS |
| `ubuntu` | Core-Infrastructure | CloudOps-Linux | Standard | Yes | PASS |
| `vm-drift-test` | Compliance-Audit | SecOps | Tier-2 | Yes | PASS |
| `mypcpoc237_z1` | POC-Portal | NetworkOps | Standard | Yes | PASS |
| `ubuntu200` | Core-Infrastructure | NetworkOps | Standard | Yes | PASS |
| `nic-drift-test` | Compliance-Audit | NetworkOps | Standard | Yes | PASS |
| `mypcpoc_OsDisk_1_74190734908248069392d137fea22ebc` | POC-Portal | StorageOps | Standard | Yes | PASS |
| `ubuntu_OsDisk_1_9674ee3513954db797bd68e4f101a09c` | Core-Infrastructure | StorageOps | Standard | Yes | PASS |
| `vm-drift-test_OsDisk_1_dbc5bda2155440be9d64a2b0b1deb19a` | Compliance-Audit | StorageOps | Standard | Yes | PASS |
| `aks-contextgraph-nonprod` | Platform-Kubernetes | Platform-Engineering | Tier-1 | Yes | PASS |
| `psql-contextgraph-nonprod-hf3i3` | Database-ContextGraph | DataOps | Tier-1 | Yes | PASS |
| `kv-cg-nonprod-hf3i3` | Security-KeyVault | SecOps | Tier-1 | Yes | PASS |
| `win-app-prod-01` | E-Commerce | AppDev-TeamA | Tier-1 | Yes | PASS |
| `win-app-prod-02` | E-Commerce | AppDev-TeamA | Tier-1 | Yes | PASS |
| `win-app-prod-03` | Billing-Engine | FinTech-Ops | Tier-1 | Yes | PASS |
| `win-app-prod-04` | Billing-Engine | FinTech-Ops | Tier-1 | Yes | PASS |
| `win-app-prod-05` | Inventory-Management | SupplyChain-IT | Tier-2 | Yes | PASS |
| `win-app-prod-06` | Inventory-Management | SupplyChain-IT | Tier-2 | Yes | PASS |
| `win-app-prod-07` | Customer-Portal | Portal-Team | Tier-2 | Yes | PASS |
| `win-app-prod-08` | Customer-Portal | Portal-Team | Tier-2 | Yes | PASS |
| `win-sql-db-01` | E-Commerce-DB | DataOps-DBA | Tier-1 | Yes | PASS |
| `win-sql-db-02` | E-Commerce-DB | DataOps-DBA | Tier-1 | Yes | PASS |
| `win-sql-db-03` | Billing-DB | DataOps-DBA | Tier-1 | Yes | PASS |
| `win-sql-db-04` | Billing-DB | DataOps-DBA | Tier-1 | Yes | PASS |
| `win-sql-db-05` | Analytics-DataWarehouse | DataOps-DBA | Tier-2 | Yes | PASS |
| `win-sql-db-06` | Analytics-DataWarehouse | DataOps-DBA | Tier-2 | Yes | PASS |
| `win-web-iis-01` | Corporate-Website | WebOps | Standard | Yes | PASS |
| `win-web-iis-02` | Corporate-Website | WebOps | Standard | Yes | PASS |
| `win-web-iis-03` | Partner-Portal | WebOps | Tier-2 | Yes | PASS |
| `win-web-iis-04` | Partner-Portal | WebOps | Tier-2 | Yes | PASS |
| `win-web-iis-05` | HR-Intranet | Internal-IT | Standard | Yes | PASS |
| `win-web-iis-06` | HR-Intranet | Internal-IT | Standard | Yes | PASS |
| `win-web-iis-07` | API-Gateway-Windows | CloudOps-Windows | Tier-2 | Yes | PASS |
| `win-web-iis-08` | API-Gateway-Windows | CloudOps-Windows | Tier-2 | Yes | PASS |
| `win-dc-ad-01` | Identity-ActiveDirectory | SecOps-IAM | Tier-1 | Yes | PASS |
| `win-dc-ad-02` | Identity-ActiveDirectory | SecOps-IAM | Tier-1 | Yes | PASS |
| `win-dc-ad-03` | Identity-ActiveDirectory | SecOps-IAM | Tier-1 | Yes | PASS |
| `win-dc-ad-04` | Identity-ActiveDirectory | SecOps-IAM | Tier-1 | Yes | PASS |
| `win-file-srv-01` | Enterprise-FileShare | CloudOps-Storage | Standard | Yes | PASS |
| `win-file-srv-02` | Enterprise-FileShare | CloudOps-Storage | Standard | Yes | PASS |
| `win-file-srv-03` | Engineering-Builds | Platform-Engineering | Standard | Yes | PASS |
| `win-file-srv-04` | Engineering-Builds | Platform-Engineering | Standard | Yes | PASS |
| `lnx-api-gw-01` | Edge-Proxy | NetOps-Edge | Tier-1 | Yes | PASS |
| `lnx-api-gw-02` | Edge-Proxy | NetOps-Edge | Tier-1 | Yes | PASS |
| `lnx-api-gw-03` | Edge-Proxy | NetOps-Edge | Tier-1 | Yes | PASS |
| `lnx-api-gw-04` | Edge-Proxy | NetOps-Edge | Tier-1 | Yes | PASS |
| `lnx-redis-01` | Cache-Layer | CacheOps | Tier-1 | Yes | PASS |
| `lnx-redis-02` | Cache-Layer | CacheOps | Tier-1 | Yes | PASS |
| `lnx-redis-03` | Session-Store | CacheOps | Tier-2 | Yes | PASS |
| `lnx-redis-04` | Session-Store | CacheOps | Tier-2 | Yes | PASS |

</details>

---

## 3. Check 2: Freshness Audit

Telemetry timestamps in Neo4j Community and PostgreSQL `ingest_runs`:

| Source System | Node Count | Latest Recorded `last_seen` | Telemetry Age | Freshness Status |
|---|---|---|---|---|
| `itsm` | 38 | `2026-11-20T17:51:00.086681000+00:00` | 10.49 min | **COMPLIANT** |
| `azure` | 14 | `2026-11-20T17:52:03.403937000+00:00` | 9.43 min | **COMPLIANT** |
| `solarwinds` | 2 | `2026-11-20T17:52:03.403937000+00:00` | 9.43 min | **COMPLIANT** |

---

## 4. Check 3: Performance Latency Distributions (100 Invocations Each)

Load test executed with 100 consecutive calls over Streamable HTTP:

| Metric | `get_ci_context` (SLA: $< 1000\text{ms}$) | `blast_radius` (SLA: $< 2000\text{ms}$) |
|---|---|---|
| **Min Latency** | `57.85 ms` | `57.09 ms` |
| **Median (p50)** | `64.07 ms` | `64.13 ms` |
| **p90** | `70.89 ms` | `70.35 ms` |
| **p95** | **`72.16 ms`** | **`73.06 ms`** |
| **p99** | `74.84 ms` | `78.81 ms` |
| **Max Latency** | `125.15 ms` | `127.14 ms` |
| **Average Latency** | `65.08 ms` | `65.52 ms` |

Both tools demonstrate sub-second responses, outperforming requirements by over an order of magnitude.

---

## 5. Check 4: Multi-Tenant Data Isolation (Hard Safety Rule 6)

Synthetic Tenant `t2` CI (`t2:isolated-host-01`) and vector document `INC-T2-001` were seeded into the databases. Queries authenticated with Tenant `t1` token were issued:

1. **`get_ci_context(ci="isolated-host-01")`**: Returned `found: false` (Zero records leaked).
2. **`blast_radius(ci="isolated-host-01")`**: Returned `downstream_ci_count: 0`.
3. **`similar_incidents(query="Confidential security audit on isolated-host-01")`**: Returned 0 results from Tenant `t2`.

**Isolation Verification**: **PASS** (Zero cross-tenant bleed).

---

## 6. Check 5: Resilience & Staleness Handling

- **Stale CI Simulation**: Configuration Item `vm-drift-test` was aged 3 hours past freshness threshold and marked `stale: true`.
- **Observed FastMCP Response**:
  - `found`: `true`
  - `is_stale.value`: `true`
  - Response time: $< 30\text{ms}$ (No errors or degradation).
- **Service Liveness**: `/healthz` probe confirmed `200 OK` during upstream sync delays.

**Resilience Verification**: **PASS**.

---

## 7. Check 6: Security Perimeter & Injection Hardening

- **Authentication Enforcement**:
  - Unauthenticated request: **HTTP 401 Unauthorized** (`{"error": "Unauthorized"}`).
  - Malformed token: **HTTP 401 Unauthorized**.
- **Cypher & SQL Injection Resistance (Hard Safety Rule 5)**:
  - Input: `mypcpoc' OR 1=1 RETURN c; //` $\rightarrow$ Treated as literal string; returned `found: false`.
  - Input: `mypcpoc' DETACH DELETE c; //` $\rightarrow$ Parameterized safely; 0 nodes modified.
- **Cluster Perimeter Audit (Hard Safety Rule 4)**:
  - `kubectl get svc,ingress -n context-graph`: All services are `ClusterIP` on port 3001.
  - Zero public IPs; zero LoadBalancers; default-deny NetworkPolicies active.

**Security Verification**: **PASS**.

---

## 8. Check 7: 20 Past Incident Replay Scenarios

| Scenario ID | Incident Title | Target CI | Root Cause CI Found | Matched Document | Business Service | Owner Group | Status |
|---|---|---|:---:|---|---|---|:---:|
| `INC-01` | C: Drive 98% full on Windows VM mypcpoc due to CBS and DISM component accumulation | `mypcpoc` | Yes | `INC-01` | POC-Portal | CloudOps-Windows | **PASS** |
| `INC-02` | Windows Update Service (wuauserv) hung at 100% CPU on Windows Server host | `mypcpoc` | Yes | `INC-02` | POC-Portal | CloudOps-Windows | **PASS** |
| `INC-03` | IIS W3SVC World Wide Web Publishing Service terminated unexpectedly after patch rollout | `win-web-iis-01` | Yes | `INC-1003` | Corporate-Website | WebOps | **PASS** |
| `INC-04` | High memory exhaustion caused by orphaned worker threads on application node | `win-app-prod-01` | Yes | `INC-04` | E-Commerce | AppDev-TeamA | **PASS** |
| `INC-05` | Active Directory Kerberos authentication failure during domain controller sync | `win-dc-ad-01` | Yes | `INC-05` | Identity-ActiveDirectory | SecOps-IAM | **PASS** |
| `INC-06` | SQL Server tempdb log file exhaustion during e-commerce sales event | `win-sql-db-01` | Yes | `INC-06` | E-Commerce-DB | DataOps-DBA | **PASS** |
| `INC-07` | Print Spooler service spoolsv.exe crash loop locking enterprise print queues | `win-file-srv-01` | Yes | `INC-07` | Enterprise-FileShare | CloudOps-Storage | **PASS** |
| `INC-08` | Azure Network Interface packet drops and TCP socket throttling | `mypcpoc237_z1` | Yes | `INC-08` | POC-Portal | NetworkOps | **PASS** |
| `INC-09` | Redis in-memory cache eviction spike causing cache miss storm on catalog | `lnx-redis-01` | Yes | `INC-09` | Cache-Layer | CacheOps | **PASS** |
| `INC-10` | Corrupted Windows Security Event Log channel blocking compliance agent | `win-app-prod-02` | Yes | `INC-10` | E-Commerce | AppDev-TeamA | **PASS** |
| `INC-11` | Deadlock graph detected during overnight billing batch settlement | `win-sql-db-03` | Yes | `INC-11` | Billing-DB | DataOps-DBA | **PASS** |
| `INC-12` | Expired TLS Certificate on edge reverse proxy terminating customer ingress | `lnx-api-gw-01` | Yes | `INC-12` | Edge-Proxy | NetOps-Edge | **PASS** |
| `INC-13` | SMB file server connection limit reached during accounting month-end close | `win-file-srv-02` | Yes | `INC-13` | Enterprise-FileShare | CloudOps-Storage | **PASS** |
| `INC-14` | Azure OS Disk resized in portal but guest OS filesystem not extended | `ubuntu` | Yes | `INC-14` | Core-Infrastructure | CloudOps-Linux | **PASS** |
| `INC-15` | Network Interface configuration drift detected by compliance policy | `nic-drift-test` | Yes | `INC-15` | Compliance-Audit | NetworkOps | **PASS** |
| `INC-16` | High p99 query latency on order search due to missing non-clustered index | `win-sql-db-02` | Yes | `INC-16` | E-Commerce-DB | DataOps-DBA | **PASS** |
| `INC-17` | IIS AppPool private memory limit breached causing recycling cascade | `win-web-iis-03` | Yes | `INC-17` | Partner-Portal | WebOps | **PASS** |
| `INC-18` | DNS resolution failure for external third-party payment gateway | `win-app-prod-03` | Yes | `INC-18` | Billing-Engine | FinTech-Ops | **PASS** |
| `INC-19` | Azure Managed Disk snapshot failure due to concurrent backup lock | `mypcpoc_OsDisk_1_74190734908248069392d137fea22ebc` | Yes | `INC-19` | POC-Portal | StorageOps | **PASS** |
| `INC-20` | PostgreSQL connection pool exhaustion on Context Graph metadata repository | `psql-contextgraph-nonprod-hf3i3` | Yes | `INC-20` | Database-ContextGraph | DataOps | **PASS** |

**Replay Success Rate**: **100.0%** (20 of 20 scenarios successfully matched root cause CI and context).

---

## 9. Conclusion & Stage 7 Hand-Off

All 7 validation gates meet or exceed production-readiness criteria for the BigFix AEX Agentic Remediation POC.

- [x] Ground Truth Accuracy $\ge 95\%$ (100.0%)
- [x] Freshness SLA compliance verified
- [x] Performance latency $p95 < 1\text{s}$ (72.16 ms)
- [x] Multi-tenant isolation verified
- [x] Failure resilience and staleness handling verified
- [x] Security perimeter and injection hardening verified
- [x] 20 Incident replay scenarios verified

### Next Step: Stage 7 (Human AEX Gateway Registration)
Follow the deployment instructions in [docs/AEX_REGISTRATION.md](file:///c:/myailearn/projects/AEX/docs/AEX_REGISTRATION.md) to register the internal Streamable HTTP endpoint `http://context-graph-mcp.context-graph.svc.cluster.local:3001/mcp` within the BigFix AEX Gateway console.
