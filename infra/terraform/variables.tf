variable "project" {
  type        = string
  default     = "contextgraph"
  description = "Project name prefix for resources"
}

variable "environment" {
  type        = string
  default     = "nonprod"
  description = "Environment identifier (nonprod, staging, etc.)"
}

variable "location" {
  type        = string
  default     = "uksouth"
  description = "Azure region for deployment"
}

variable "vnet_cidr" {
  type        = string
  default     = "10.240.0.0/16"
  description = "Virtual Network address space"
}

variable "aks_subnet_cidr" {
  type        = string
  default     = "10.240.0.0/20"
  description = "Subnet CIDR for AKS nodes and pods (Azure CNI)"
}

variable "postgres_subnet_cidr" {
  type        = string
  default     = "10.240.16.0/24"
  description = "Subnet CIDR delegated to Azure PostgreSQL Flexible Server"
}

variable "aks_node_vm_size" {
  type        = string
  default     = "Standard_D4s_v5"
  description = "VM SKU for AKS system node pool (4 vCPU, 16 GiB RAM)"
}

variable "aks_node_count" {
  type        = number
  default     = 2
  description = "Number of worker nodes in AKS system node pool"
}

variable "postgres_sku_name" {
  type        = string
  default     = "B_Standard_B2s"
  description = "Compute SKU for PostgreSQL Flexible Server"
}

variable "postgres_storage_mb" {
  type        = number
  default     = 32768
  description = "Storage capacity in MB for PostgreSQL Flexible Server"
}

variable "github_owner" {
  type        = string
  default     = "jagat1980"
  description = "GitHub account or organization name for OIDC federation"
}

variable "github_repository_name" {
  type        = string
  default     = "myaex"
  description = "GitHub repository name"
}

variable "enable_prod_ha" {
  type        = bool
  default     = false
  description = "Enable Cost-Optimized Prod v1 HA (Postgres GP Zone-Redundant HA + APIM Standard SKU)"
}

variable "enable_apim" {
  type        = bool
  default     = false
  description = "Provision VNet-integrated Azure API Management perimeter in front of AKS ILB"
}

variable "enable_entra_apps" {
  type        = bool
  default     = false
  description = "Provision declarative Entra ID App Registrations for Context Graph MCP and clients"
}

variable "enable_ibm_aex_app" {
  type        = bool
  default     = false
  description = "Optional: Provision Entra ID App Registration for IBM Cloud BigFix AEX"
}

variable "apim_subnet_cidr" {
  type        = string
  default     = "10.240.32.0/24"
  description = "Dedicated subnet CIDR for VNet-integrated Azure API Management"
}

variable "apim_publisher_email" {
  type        = string
  default     = "cloudops@internal.net"
  description = "Publisher contact email for Azure API Management"
}

variable "mcp_ilb_ip" {
  type        = string
  default     = "10.240.15.250"
  description = "Private static IP of the AKS Internal Load Balancer for context-graph-mcp"
}

variable "allowed_external_client_ips" {
  type        = list(string)
  default     = []
  description = "Optional static public egress IPs allowed through APIM (e.g. IBM Cloud NAT + Foundry)"
}

variable "azure_ai_foundry_resource_id" {
  type        = string
  default     = "/subscriptions/d78af5f4-5d2d-4141-a725-2088437da0ca/resourceGroups/asmrg/providers/Microsoft.CognitiveServices/accounts/myaifoundryus"
  description = "Optional ARM resource ID of Azure AI Foundry / OpenAI account for diagnostic logs and TPM/429 SLO alerts"
}

variable "tags" {
  type = map(string)
  default = {
    Project     = "context-graph"
    Environment = "non-prod"
    ManagedBy   = "terraform"
    Stage       = "poc"
  }
  description = "Common resource tags"
}
