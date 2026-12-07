# Azure OpenAI Token Usage, Capacity & Infrastructure Cost Tracker

> Living FinOps and SRE capacity ledger for the **BigFix AEX Estate Context Graph** (non-prod baseline & production sizing).
> Source CSV ledger: [`docs/token_usage_ledger.csv`](token_usage_ledger.csv) | Automation CLI: [`scripts/record_token_usage.py`](../scripts/record_token_usage.py)

---

## 1. FinOps Budget Guardrails & Anomaly Thresholds

| Guardrail | Threshold | Enforcement / Escalation Action |
|---|---|---|
| **Monthly Azure OpenAI Soft Budget** | **`$25.00 / month`** | `SOFT_WARNING` flag in ledger & review multi-turn prompt caching / `gpt-5-mini` routing |
| **Monthly Azure OpenAI Hard Alert** | **`$50.00 / month`** | `HARD_ALERT` flag; trigger Azure Budget email/webhook & audit alert storm or prompt bloat |
| **Per-Alert Anomaly (Single-Shot)** | **`> 5,000` tokens / alert** | `ANOMALY_GT_5000_TOK` — check oversized `blast_radius` or `similar_incidents` payloads |
| **Per-Alert Anomaly (Multi-Turn AEX)** | **`> 25,000` tokens / alert** | `ANOMALY_GT_25000_TOK` — check runaway agent tool-calling loops / missing turn cap |
| **TPM Quota Saturation (`gpt-5.1`)** | **`> 80%` of `125,000` TPM (`100K` TPM)** | `WARN_TPM_GT_80PCT` — request `250K` TPM increase or route `LOW_RISK` triage to `gpt-5-mini` |

---

## 2. Live Token Usage Ledger (Auto-Synced from `docs/token_usage_ledger.csv`)

<!-- TOKEN_LEDGER_START -->
- **Ledger Source:** [`docs/token_usage_ledger.csv`](token_usage_ledger.csv) (3 recorded entries)
- **Cumulative Recorded Tokens:** **`8,196`** (`8,068` prompt, `0` cached, `128` completion)
- **Cumulative Recorded Cost:** **`$0.004241`** | **Current Month (`2026-12`):** **`$0.0042`** -> **`WITHIN_BUDGET (< $25/mo soft limit)`**
- **Anomaly Flags Triggered:** `0`

| Timestamp (UTC) | Run Type | Alert / Job | Target CI | Mode | Deployment | Reqs | Prompt | Cached | Completion | Total | Est. Cost (USD) | Status |
|---|---|---|---|---|---|---:|---:|---:|---:|---:|---:|---|
| `2026-12-07T15:37:00Z` | `itsm-backfill` | connector-itsm-initial-94-docs | `servicenow-cmdb` | `batch-embed` | `text-embedding-3-small` | 94 | 5,750 | 0 | 0 | **5,750** | $0.000115 | `OK` |
| `2026-12-07T17:21:38Z` | `realtime-alert` | aex-realtime-highcpu-mypcpoc (Sev1) | `mypcpoc` | `single-shot` | `gpt-5.1` | 1 | 2,276 | 0 | 128 | **2,404** | $0.004125 | `OK` |
| `2026-12-07T17:21:38Z` | `realtime-alert` | aex-realtime-highcpu-mypcpoc (similar_incidents) | `mypcpoc` | `single-shot` | `text-embedding-3-small` | 2 | 42 | 0 | 0 | **42** | $0.000001 | `OK` |
<!-- TOKEN_LEDGER_END -->

### How to Record Future Runs

```powershell
# 1. Record exact token usage from a saved AgenticOps audit JSON (requires TokenUsage capture)
python scripts/record_token_usage.py --from-audit path/to/audit.json --mode single-shot --sync-md

# 2. Pull live read-only Azure Monitor token totals from myaifoundryus (last 1h or 24h)
python scripts/record_token_usage.py --from-azure-monitor --hours 24 --sync-md

# 3. Re-render this Markdown table after manually editing docs/token_usage_ledger.csv
python scripts/record_token_usage.py --sync-md
```

---

## 3. Baseline Dissection: Real-Time `mypcpoc` Alert (`2,446` Tokens)

Measured directly from Azure Monitor Metrics on **`myaifoundryus`** (`17:15Z–17:35Z`, `2026-12-07`, alert `c089a0e4-f541-46df-9fea-e4a338f1f000`):

- **`gpt-5.1` (`GlobalStandard`):** `2,276` prompt + `128` completion = **`2,404` tokens** (`$0.004125`)
- **`text-embedding-3-small` (`Standard`):** `42` prompt tokens (`2` requests) = **`42` tokens** (`$0.000001`)
- **Total per single-shot alert:** **`2,446` tokens (`$0.004126`)**

| Prompt Section | Chars | Share | Est. Tokens | Optimization Opportunity |
|---|---:|---:|---:|---|
| `similar_incidents` (top 3 pgvector matches) | 1,887 | **29.4%** | ~668 | Strip `itsm_sys_id` & duplicate metadata keys (~25% smaller) |
| `blast_radius` (3 downstream CIs) | 1,215 | **18.9%** | ~430 | Omit full ARM subscription paths when `name` suffices |
| `ci_context` (node + service + owner) | 882 | **13.7%** | ~312 | Deduplicate repeated `source_system`/`last_seen` timestamps |
| `live_diagnostics` (15m CPU + top processes) | 857 | **13.3%** | ~303 | Compact; high diagnostic value |
| `system_prompt` | 338 | **5.3%** | ~120 | Static prefix (prompt-cache eligible) |
| `backup_status` + `owner_and_route` + `recent_changes` | 804 | **12.5%** | ~286 | Minimal (grows ~150–300 tok if active changes exist) |
| Alert rule, risk class, policy reasons, JSON keys | 446 | **6.9%** | ~157 | Minimal |
| **Total Prompt / Completion** | **6,429 / 413** | **100%** | **2,276 / 128** | `max_completion_tokens: 350` |

---

## 4. 20 Alerts/Day Forecast & 10x Alert-Storm Burst Capacity

Includes incremental background `connector-itsm` embeddings (`~50` updated/new ServiceNow docs/day × `61.2` tok/doc = `3,060` tok/day / `91.8K` tok/month):

### 4.1 Steady-State (20 Alerts/Day = 600 Alerts/Month)

| Execution Mode | Tokens / Alert | Daily Tokens (+ ITSM Sync) | Monthly Tokens (30d) | `gpt-5.1` / mo | `gpt-5.1` *(45% cache)* | `gpt-4.1-mini` / mo | `gpt-5-mini` / mo |
|---|---:|---:|---:|---:|---:|---:|---:|
| **Mode A: Single-Shot** *(current orchestrator)* | 2,446 | 51,980 | **1.56M** | **$2.48** | **$1.72** | $0.67 | **$0.50** |
| **Mode B: 4-Turn Agentic Loop** *(AEX / Foundry)* | 14,482 | 292,700 | **8.78M** | **$14.19** | **$10.00** | $3.93 | **$2.84** |
| **Mode C: 6-Turn Heavy + Verification** | 25,084 | 504,740 | **15.14M** | **$24.00** | **$16.71** | $6.72 | **$4.80** |

*Global Standard rates per 1M tokens: `gpt-5.1` ($1.25 in / $0.125 cached / $10.00 out), `gpt-4.1` ($2.00 / $0.50 / $8.00), `gpt-4.1-mini` ($0.40 / $0.10 / $1.60), `gpt-5-mini` ($0.25 / $0.025 / $2.00), `text-embedding-3-small` ($0.02).*

### 4.2 10x Alert-Storm Burst (`200 Alerts/Day`, `10 Concurrent Alerts/Min`)

| Resource / Quota | Storm Peak Demand | Provisioned Limit | Verdict | Action Needed |
|---|---:|---:|:---:|---|
| **`gpt-5.1` TPM (Single-Shot)** | `24,040` TPM | `125,000` TPM | **PASS** (19%) | None |
| **`gpt-5.1` TPM (4-Turn Agent)** | `144,400` TPM | `125,000` TPM | **FAIL (116%)** | Raise quota to **250K TPM** or route L2 to `gpt-5-mini` |
| **`gpt-5.1` TPM (6-Turn Heavy)** | `250,000` TPM | `125,000` TPM | **FAIL (200%)** | Raise quota to **250K–350K TPM** + exponential backoff |
| **`text-embedding-3-small` TPM** | `420` TPM | `120,000` TPM | **PASS** (0.35%) | None |
| **AKS `context-graph-mcp` (`2..6` HPA)** | `1.0` RPS (`60` calls/min) | `> 25` RPS (`p95=72ms`) | **PASS** (<4%) | None |
| **Neo4j Community (`context-graph-0`)** | `1.0` QPS (`60` read tx/min) | `> 100` QPS | **PASS** | Single-node HA covered by daily snapshot + 15m DR rebuild |
| **PostgreSQL 16 (`Standard_B2s`)** | `~20` active conns | `~859` max conns | **PASS** (<3%) | Enable `storage.autoGrow` before continuous prod operation |

---

## 5. Live Non-Prod Infrastructure Utilization Baseline (`2026-12-07`)

| Component | Provisioned SKU / Capacity | Live Observed Utilization | Right-Sizing Note |
|---|---|---|---|
| **AKS Nodes (`aks-contextgraph-nonprod`)** | `2 × Standard_D4s_v5` (8 vCPU, 32 GiB RAM, Free control plane) | **3.0% CPU** (`242m/8000m`), **17.4% RAM** (`5.57/32 GiB`) | 97% CPU idle; trim Neo4j req `8Gi→4Gi` to halve non-prod node cost |
| **Neo4j Community (`context-graph-0`)** | Req `2 vCPU / 8 GiB`; PVC `50 GiB` `P6` | **`4m` CPU**, **`2.54 GiB` RAM**, **`521 MiB / 49 GiB` (2%) disk** | Massive headroom |
| **MCP Server (`context-graph-mcp`)** | 2 pods (`HPA 2..6`), Req `250m / 256Mi` | **`2m` CPU**, **`96–118 MiB` RAM** per pod (`HPA 0% CPU / 41% mem`) | Optimal |
| **PostgreSQL 16 (`psql-contextgraph-nonprod-hf3i3`)** | `Standard_B2s`, `32 GiB` `P4` (`120 IOPS`, `autoGrow: Disabled`) | **4.01% CPU** (max 9.89%), **29.13% RAM** (max 40.78%), **13.23% disk** (`4.43 GiB`), **8.45 conns** (max 12), **0.13% IOPS** | Enable `autoGrow`; healthy for non-prod |
| **Key Vault (`kv-cg-nonprod-hf3i3`)** | `Standard` | **`6,128` API hits / 24h** (~$0.55/mo) | Slightly chatty from CSI rotation + `*/15m` CronJobs |
| **ACR (`crcontextgraphnonprodhf3i3`)** | `Standard` (`100 GiB`) | **`554.8 MB` (0.52%)** | Add 30-day untagged image purge policy |

---

## 6. Monthly Azure Total Cost of Ownership (`uksouth`, USD / 730h)

| Component | Current Non-Prod | Right-Sized Non-Prod | Prod HA v1 (`APIM Std v2`) | Cost-Optimized Prod HA *(Private ILB / Dev APIM)* |
|---|---:|---:|---:|---:|
| AKS Control Plane + Nodes + OS Disks | $363.54 | $181.77 | $436.54 | $436.54 |
| Neo4j Premium Disk (+ Snapshots) | $12.35 | $12.35 | $16.35 | $16.35 |
| PostgreSQL 16 Flexible Server | $54.00 | $54.00 | $330.00 | $330.00 |
| ACR + Key Vault + Monitoring | $20.55 | $10.00 | $45.00 | $45.00 |
| API Management (Phase 2 Edge) | $0.00 | $0.00 | $700.00 | $48.03 *(or $0 ILB-only)* |
| Azure OpenAI (20 alerts/day, 4-turn) | $14.19 *(`gpt-5.1`)* | $2.84 *(`gpt-5-mini`)* | $10.00 *(`gpt-5.1` cache)* | $2.00 *(`gpt-5-mini` cache)* |
| **Monthly Total (USD)** | **$464.63** | **$260.96** *(-44%)* | **$1,537.89** | **$877.92** *(or **$829.89**)* |
| **Annual Total (USD)** | **$5,576** | **$3,132** | **$18,455** | **$10,535** |
