# ==============================================================================
# Azure API Management (APIM) VNet-Integrated Secure Edge (Phase 2)
# Preserves Hard Safety Rule 4: Zero public IPs or LoadBalancers on AKS.
# Routes privately over RFC1918 VNet from snet-apim -> AKS ILB (10.240.0.50:3001).
# ==============================================================================

resource "azurerm_subnet" "apim" {
  count                = var.enable_apim ? 1 : 0
  name                 = "snet-apim"
  resource_group_name  = azurerm_resource_group.rg.name
  virtual_network_name = azurerm_virtual_network.vnet.name
  address_prefixes     = [var.apim_subnet_cidr]
}

resource "azurerm_network_security_group" "apim" {
  count               = var.enable_apim ? 1 : 0
  name                = "nsg-apim-${var.environment}"
  location            = azurerm_resource_group.rg.location
  resource_group_name = azurerm_resource_group.rg.name
  tags                = var.tags

  security_rule {
    name                       = "AllowAPIMManagement"
    priority                   = 100
    direction                  = "Inbound"
    access                     = "Allow"
    protocol                   = "Tcp"
    source_port_range          = "*"
    destination_port_range     = "3443"
    source_address_prefix      = "ApiManagement"
    destination_address_prefix = "VirtualNetwork"
  }

  security_rule {
    name                       = "AllowAzureLoadBalancer"
    priority                   = 110
    direction                  = "Inbound"
    access                     = "Allow"
    protocol                   = "Tcp"
    source_port_range          = "*"
    destination_port_range     = "6390"
    source_address_prefix      = "AzureLoadBalancer"
    destination_address_prefix = "VirtualNetwork"
  }

  security_rule {
    name                       = "AllowInboundHTTPS"
    priority                   = 120
    direction                  = "Inbound"
    access                     = "Allow"
    protocol                   = "Tcp"
    source_port_range          = "*"
    destination_port_range     = "443"
    source_address_prefix      = length(var.allowed_external_client_ips) == 0 ? "Internet" : null
    source_address_prefixes    = length(var.allowed_external_client_ips) > 0 ? var.allowed_external_client_ips : null
    destination_address_prefix = "VirtualNetwork"
  }
}

resource "azurerm_subnet_network_security_group_association" "apim" {
  count                     = var.enable_apim ? 1 : 0
  subnet_id                 = azurerm_subnet.apim[0].id
  network_security_group_id = azurerm_network_security_group.apim[0].id
}

resource "azurerm_public_ip" "apim" {
  count               = var.enable_apim ? 1 : 0
  name                = "pip-apim-${var.project}-${var.environment}"
  location            = azurerm_resource_group.rg.location
  resource_group_name = azurerm_resource_group.rg.name
  allocation_method   = "Static"
  sku                 = "Standard"
  domain_name_label   = "apim-${var.project}-${var.environment}-${random_string.suffix.result}"
  tags                = var.tags
}

resource "azurerm_api_management" "apim" {
  count               = var.enable_apim ? 1 : 0
  name                = "apim-${var.project}-${var.environment}-${random_string.suffix.result}"
  location            = azurerm_resource_group.rg.location
  resource_group_name = azurerm_resource_group.rg.name
  publisher_name      = "ContextGraph Platform"
  publisher_email     = var.apim_publisher_email
  sku_name            = var.enable_prod_ha ? "Standard_1" : "Developer_1"

  public_ip_address_id = azurerm_public_ip.apim[0].id
  virtual_network_type = "External"

  virtual_network_configuration {
    subnet_id = azurerm_subnet.apim[0].id
  }

  identity {
    type = "SystemAssigned"
  }

  tags = var.tags

  depends_on = [azurerm_subnet_network_security_group_association.apim]
}

resource "azurerm_api_management_api" "context_graph_mcp" {
  count                 = var.enable_apim ? 1 : 0
  name                  = "context-graph-mcp"
  resource_group_name   = azurerm_resource_group.rg.name
  api_management_name   = azurerm_api_management.apim[0].name
  revision              = "1"
  display_name          = "Context Graph MCP (Read-Only)"
  path                  = "mcp"
  protocols             = ["https"]
  service_url           = "http://${var.mcp_ilb_ip}:3001/mcp"
  subscription_required = false
}

locals {
  apim_ip_filter_xml = length(var.allowed_external_client_ips) > 0 ? join("\n", [
    "<ip-filter action=\"allow\">",
    join("\n", [for ip in var.allowed_external_client_ips : "  <address>${ip}</address>"]),
    "</ip-filter>"
  ]) : "<!-- No static IP allowlist configured; Entra ID JWT validation enforced -->"
}

resource "azurerm_api_management_api_policy" "context_graph_mcp" {
  count               = var.enable_apim ? 1 : 0
  api_name            = azurerm_api_management_api.context_graph_mcp[0].name
  api_management_name = azurerm_api_management.apim[0].name
  resource_group_name = azurerm_resource_group.rg.name

  xml_content = <<-XML
<policies>
  <inbound>
    <base />
    ${local.apim_ip_filter_xml}
    <validate-jwt header-name="Authorization" failed-validation-httpcode="401" failed-validation-error-message="Unauthorized: Invalid or missing Entra ID Bearer JWT">
      <openid-config url="https://login.microsoftonline.com/${data.azurerm_client_config.current.tenant_id}/v2.0/.well-known/openid-configuration" />
      <audiences>
        <audience>api://context-graph-mcp</audience>
      </audiences>
      <required-claims>
        <claim name="roles" match="any">
          <value>ContextGraph.Read</value>
        </claim>
      </required-claims>
    </validate-jwt>
    <rate-limit-by-key calls="120" renewal-period="60" counter-key="@(context.Request.Headers.GetValueOrDefault(&quot;Authorization&quot;,&quot;anonymous&quot;))" />
    <set-backend-service base-url="http://${var.mcp_ilb_ip}:3001" />
  </inbound>
  <backend>
    <forward-request timeout="60" buffer-response="false" />
  </backend>
  <outbound>
    <base />
  </outbound>
  <on-error>
    <base />
  </on-error>
</policies>
XML
}
