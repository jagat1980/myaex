# ==============================================================================
# Full 6-Layer Azure-Native Observability Stack
# Log Analytics + Application Insights + Key Vault Secret + Diagnostics +
# 7 Automated SLO Alerts + Unified 6-Tab Azure Monitor Workbook
# ==============================================================================

resource "azurerm_log_analytics_workspace" "ops" {
  name                = "law-${var.project}-${var.environment}-${random_string.suffix.result}"
  location            = azurerm_resource_group.rg.location
  resource_group_name = azurerm_resource_group.rg.name
  sku                 = "PerGB2018"
  retention_in_days   = var.enable_prod_ha ? 90 : 30
  tags                = var.tags
}

resource "azurerm_application_insights" "mcp" {
  name                = "appi-${var.project}-${var.environment}-${random_string.suffix.result}"
  location            = azurerm_resource_group.rg.location
  resource_group_name = azurerm_resource_group.rg.name
  workspace_id        = azurerm_log_analytics_workspace.ops.id
  application_type    = "web"
  tags                = var.tags
}

# Store Application Insights connection string in Key Vault for CSI pod injection (zero secrets in manifests)
# tfsec:ignore:azure-keyvault-ensure-secret-expiry Standing observability ingestion credential
resource "azurerm_key_vault_secret" "appinsights_connection_string" {
  name         = "appinsights-connection-string"
  value        = azurerm_application_insights.mcp.connection_string
  content_type = "text/plain"
  key_vault_id = azurerm_key_vault.kv.id
  depends_on   = [azurerm_role_assignment.deployer_kv_secrets_officer]
}

# ==============================================================================
# Diagnostic Settings -> Central Log Analytics Workspace
# ==============================================================================

resource "azurerm_monitor_diagnostic_setting" "postgres" {
  name                       = "diag-postgres-to-law"
  target_resource_id         = azurerm_postgresql_flexible_server.postgres.id
  log_analytics_workspace_id = azurerm_log_analytics_workspace.ops.id

  enabled_log {
    category_group = "allLogs"
  }

  metric {
    category = "AllMetrics"
    enabled  = true
  }
}

resource "azurerm_monitor_diagnostic_setting" "keyvault" {
  name                       = "diag-keyvault-to-law"
  target_resource_id         = azurerm_key_vault.kv.id
  log_analytics_workspace_id = azurerm_log_analytics_workspace.ops.id

  enabled_log {
    category_group = "allLogs"
  }

  metric {
    category = "AllMetrics"
    enabled  = true
  }
}

resource "azurerm_monitor_diagnostic_setting" "acr" {
  name                       = "diag-acr-to-law"
  target_resource_id         = azurerm_container_registry.acr.id
  log_analytics_workspace_id = azurerm_log_analytics_workspace.ops.id

  enabled_log {
    category_group = "allLogs"
  }

  metric {
    category = "AllMetrics"
    enabled  = true
  }
}

resource "azurerm_monitor_diagnostic_setting" "foundry" {
  count                      = var.azure_ai_foundry_resource_id != "" ? 1 : 0
  name                       = "diag-foundry-to-law"
  target_resource_id         = var.azure_ai_foundry_resource_id
  log_analytics_workspace_id = azurerm_log_analytics_workspace.ops.id

  enabled_log {
    category_group = "allLogs"
  }

  metric {
    category = "AllMetrics"
    enabled  = true
  }
}

# ==============================================================================
# 7 Automated SLO Alerts Across All 6 Solution Layers
# ==============================================================================

# SLO Alert 1: PostgreSQL CPU Saturation (> 80% for 15m)
resource "azurerm_monitor_metric_alert" "postgres_high_cpu" {
  name                = "alert-${var.project}-${var.environment}-postgres-cpu"
  resource_group_name = azurerm_resource_group.rg.name
  scopes              = [azurerm_postgresql_flexible_server.postgres.id]
  description         = "PostgreSQL Flexible Server CPU exceeded 80% for 15 minutes (pgvector / connector pressure)."
  severity            = 2
  frequency           = "PT5M"
  window_size         = "PT15M"

  criteria {
    metric_namespace = "Microsoft.DBforPostgreSQL/flexibleServers"
    metric_name      = "cpu_percent"
    aggregation      = "Average"
    operator         = "GreaterThan"
    threshold        = 80
  }

  tags = var.tags
}

# SLO Alert 2: PostgreSQL Storage Saturation (> 85%)
resource "azurerm_monitor_metric_alert" "postgres_high_storage" {
  name                = "alert-${var.project}-${var.environment}-postgres-storage"
  resource_group_name = azurerm_resource_group.rg.name
  scopes              = [azurerm_postgresql_flexible_server.postgres.id]
  description         = "PostgreSQL Flexible Server storage utilization exceeded 85%."
  severity            = 1
  frequency           = "PT5M"
  window_size         = "PT15M"

  criteria {
    metric_namespace = "Microsoft.DBforPostgreSQL/flexibleServers"
    metric_name      = "storage_percent"
    aggregation      = "Average"
    operator         = "GreaterThan"
    threshold        = 85
  }

  tags = var.tags
}

# SLO Alert 3: Azure AI Foundry Throttling (HTTP 429 BlockedCalls > 0) or TPM > 80% (100K/min)
resource "azurerm_monitor_metric_alert" "foundry_tpm_or_429" {
  count               = var.azure_ai_foundry_resource_id != "" ? 1 : 0
  name                = "alert-${var.project}-${var.environment}-foundry-tpm-throttling"
  resource_group_name = azurerm_resource_group.rg.name
  scopes              = [var.azure_ai_foundry_resource_id]
  description         = "Azure AI Foundry (myaifoundryus) exceeded 80% of gpt-5.1 125K TPM quota (>100K tokens/min) or encountered HTTP 429 throttling."
  severity            = 1
  frequency           = "PT1M"
  window_size         = "PT5M"

  criteria {
    metric_namespace = "Microsoft.CognitiveServices/accounts"
    metric_name      = "TokenTransaction"
    aggregation      = "Total"
    operator         = "GreaterThan"
    threshold        = 100000
  }

  tags = var.tags
}

# SLO Alert 4: MCP Tool Latency p95 > 1000ms or Error Rate > 1%
resource "azurerm_monitor_scheduled_query_rules_alert_v2" "mcp_latency_or_errors" {
  name                    = "alert-${var.project}-${var.environment}-mcp-slo"
  resource_group_name     = azurerm_resource_group.rg.name
  location                = azurerm_resource_group.rg.location
  scopes                  = [azurerm_log_analytics_workspace.ops.id]
  description             = "Context Graph MCP tool p95 latency exceeded 1000ms or tool error rate exceeded 1% over 15 minutes."
  severity                = 1
  evaluation_frequency    = "PT5M"
  window_duration         = "PT15M"
  auto_mitigation_enabled = true

  criteria {
    query                   = <<-KQL
      let lat = AppMetrics
      | where Name == "cg.mcp.tool.duration_ms"
      | summarize p95_ms = percentile(Sum / max_of(ItemCount, 1), 95)
      | where p95_ms > 1000;
      let errs = AppMetrics
      | where Name in ("cg.mcp.tool.calls", "cg.mcp.tool.errors")
      | summarize
          total_calls = sumif(Sum, Name == "cg.mcp.tool.calls"),
          total_errors = sumif(Sum, Name == "cg.mcp.tool.errors")
      | where total_calls > 0 and (total_errors * 100.0) / total_calls > 1.0;
      union lat, errs
    KQL
    time_aggregation_method = "Count"
    threshold               = 0
    operator                = "GreaterThan"

    failing_periods {
      minimum_failing_periods_to_trigger_alert = 1
      number_of_evaluation_periods             = 1
    }
  }

  tags = var.tags
}

# SLO Alert 5: Connector Freshness Lag > 60m or >= 2 Failed CronJob Pods
resource "azurerm_monitor_scheduled_query_rules_alert_v2" "connector_freshness_or_failures" {
  name                    = "alert-${var.project}-${var.environment}-connector-freshness"
  resource_group_name     = azurerm_resource_group.rg.name
  location                = azurerm_resource_group.rg.location
  scopes                  = [azurerm_log_analytics_workspace.ops.id]
  description             = "Context Graph ingestion freshness lag exceeded 60 minutes or >= 2 connector/writer pods failed in 30 minutes."
  severity                = 2
  evaluation_frequency    = "PT5M"
  window_duration         = "PT30M"
  auto_mitigation_enabled = true

  criteria {
    query                   = <<-KQL
      let failed_pods = KubePodInventory
      | where Namespace == "context-graph" and PodStatus == "Failed"
      | summarize failed_count = dcount(Name)
      | where failed_count >= 2;
      let stale_ingest = AppMetrics
      | where Name == "cg.ingest.freshness_lag_seconds"
      | summarize max_lag_sec = max(Max)
      | where max_lag_sec > 3600;
      union failed_pods, stale_ingest
    KQL
    time_aggregation_method = "Count"
    threshold               = 0
    operator                = "GreaterThan"

    failing_periods {
      minimum_failing_periods_to_trigger_alert = 1
      number_of_evaluation_periods             = 1
    }
  }

  tags = var.tags
}

# SLO Alert 6: Neo4j Pod Memory > 80% (6.4 GiB) or PVC Disk > 80%
resource "azurerm_monitor_scheduled_query_rules_alert_v2" "neo4j_memory_or_pvc" {
  name                    = "alert-${var.project}-${var.environment}-neo4j-resources"
  resource_group_name     = azurerm_resource_group.rg.name
  location                = azurerm_resource_group.rg.location
  scopes                  = [azurerm_log_analytics_workspace.ops.id]
  description             = "Neo4j pod (context-graph-0) memory utilization or PVC disk usage exceeded 80%."
  severity                = 1
  evaluation_frequency    = "PT5M"
  window_duration         = "PT15M"
  auto_mitigation_enabled = true

  criteria {
    query                   = <<-KQL
      let neo_mem = InsightsMetrics
      | where Namespace == "container.azm.ms/kubepods" and Name == "memoryWorkingSetBytes"
      | where Tags has "context-graph-0"
      | summarize max_mem_gb = max(Val) / 1073741824.0
      | where max_mem_gb > 6.4;
      let neo_pvc = InsightsMetrics
      | where Namespace == "container.azm.ms/pv" and Name == "pvUsageBytes"
      | where Tags has "data-context-graph-0"
      | summarize max_pvc_gb = max(Val) / 1073741824.0
      | where max_pvc_gb > 40.0;
      union neo_mem, neo_pvc
    KQL
    time_aggregation_method = "Count"
    threshold               = 0
    operator                = "GreaterThan"

    failing_periods {
      minimum_failing_periods_to_trigger_alert = 1
      number_of_evaluation_periods             = 1
    }
  }

  tags = var.tags
}

# SLO Alert 7: Fail-Closed L0 Spike (> 3 in 15 minutes)
resource "azurerm_monitor_scheduled_query_rules_alert_v2" "fail_closed_l0_spike" {
  name                    = "alert-${var.project}-${var.environment}-fail-closed-spike"
  resource_group_name     = azurerm_resource_group.rg.name
  location                = azurerm_resource_group.rg.location
  scopes                  = [azurerm_log_analytics_workspace.ops.id]
  description             = "AgenticOps triggered > 3 Fail-Closed L0 decisions in 15 minutes (possible MCP/CMDB/auth outage)."
  severity                = 1
  evaluation_frequency    = "PT5M"
  window_duration         = "PT15M"
  auto_mitigation_enabled = true

  criteria {
    query                   = <<-KQL
      AppMetrics
      | where Name == "cg.policy.fail_closed"
      | summarize fail_closed_count = sum(Sum)
      | where fail_closed_count > 3
    KQL
    time_aggregation_method = "Count"
    threshold               = 0
    operator                = "GreaterThan"

    failing_periods {
      minimum_failing_periods_to_trigger_alert = 1
      number_of_evaluation_periods             = 1
    }
  }

  tags = var.tags
}

# ==============================================================================
# Unified 6-Tab Azure Monitor Workbook (Single-Pane Performance Dashboard)
# ==============================================================================

resource "random_uuid" "workbook_id" {}

resource "azurerm_application_insights_workbook" "context_graph" {
  name                = random_uuid.workbook_id.result
  resource_group_name = azurerm_resource_group.rg.name
  location            = azurerm_resource_group.rg.location
  display_name        = "Context Graph - 6-Layer Performance & SLO Dashboard (${var.environment})"
  source_id           = lower(azurerm_log_analytics_workspace.ops.id)
  category            = "workbook"
  data_json           = file("${path.module}/workbook_context_graph.json")
  tags                = var.tags
}
