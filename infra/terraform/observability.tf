# ==============================================================================
# Phase 3: Observability & SLO Alerting (Log Analytics + App Insights + Alerts)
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

# SLO Alert 1: PostgreSQL CPU Saturation (> 80% for 10m)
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
