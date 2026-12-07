# ==============================================================================
# Declarative Microsoft Entra ID App Registrations (Phase 2)
# Exposes api://context-graph-mcp with app role ContextGraph.Read.
# IBM Cloud BigFix AEX app registration is optional via var.enable_ibm_aex_app.
# ==============================================================================

resource "random_uuid" "mcp_read_role_id" {
  count = var.enable_entra_apps ? 1 : 0
}

resource "azuread_application" "context_graph_mcp" {
  count            = var.enable_entra_apps ? 1 : 0
  display_name     = "app-${var.project}-mcp-${var.environment}"
  identifier_uris  = ["api://context-graph-mcp"]
  sign_in_audience = "AzureADMyOrg"

  app_role {
    allowed_member_types = ["Application", "User"]
    description          = "Read-only access to Context Graph MCP estate tools"
    display_name         = "ContextGraph.Read"
    enabled              = true
    id                   = random_uuid.mcp_read_role_id[0].result
    value                = "ContextGraph.Read"
  }
}

resource "azuread_service_principal" "context_graph_mcp" {
  count     = var.enable_entra_apps ? 1 : 0
  client_id = azuread_application.context_graph_mcp[0].client_id
}

# Client 1: Azure AI Foundry Agent / Orchestrator
resource "azuread_application" "azure_foundry_client" {
  count            = var.enable_entra_apps ? 1 : 0
  display_name     = "app-${var.project}-foundry-${var.environment}"
  sign_in_audience = "AzureADMyOrg"

  required_resource_access {
    resource_app_id = azuread_application.context_graph_mcp[0].client_id

    resource_access {
      id   = random_uuid.mcp_read_role_id[0].result
      type = "Role"
    }
  }
}

resource "azuread_service_principal" "azure_foundry_client" {
  count     = var.enable_entra_apps ? 1 : 0
  client_id = azuread_application.azure_foundry_client[0].client_id
}

# Client 2 (Optional): BigFix AEX hosted in IBM Cloud
resource "azuread_application" "ibm_aex_client" {
  count            = (var.enable_entra_apps && var.enable_ibm_aex_app) ? 1 : 0
  display_name     = "app-${var.project}-bigfix-aex-ibm-${var.environment}"
  sign_in_audience = "AzureADMyOrg"

  required_resource_access {
    resource_app_id = azuread_application.context_graph_mcp[0].client_id

    resource_access {
      id   = random_uuid.mcp_read_role_id[0].result
      type = "Role"
    }
  }
}

resource "azuread_service_principal" "ibm_aex_client" {
  count     = (var.enable_entra_apps && var.enable_ibm_aex_app) ? 1 : 0
  client_id = azuread_application.ibm_aex_client[0].client_id
}
