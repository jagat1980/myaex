# ServiceNow UI Import Guide (Zero-Write Connector Compliance)

Because `connectors/itsm/` is strictly **read-only (`GET`-only, Hard Safety Rule 3)**, upload these 3 CSV files directly in your ServiceNow UI (`https://dev503536.service-now.com/`) so your live Azure VMs (`mypcpoc`, `ubuntu`, `vm-drift-test`) correlate automatically with Azure Resource Graph on the next 15-minute `connector-itsm` sync.

## Import Order (Takes ~60 Seconds Total)

In ServiceNow Navigation Filter, open **System Import Sets → Load Data**:

1. **Import Groups (`sys_user_group.csv`)**
   - Upload `sys_user_group.csv` → Create Transform Map targeting **`Group [sys_user_group]`**
   - Auto-map matching fields (`name`, `email`, `description`) with Coalesce on `name` → Click **Transform**.
2. **Import Business Services (`cmdb_ci_service.csv`)**
   - Upload `cmdb_ci_service.csv` → Create Transform Map targeting **`Business Service [cmdb_ci_service]`**
   - Auto-map (`name`, `busines_criticality`, `support_group`, `operational_status`) with Coalesce on `name` → Click **Transform**.
3. **Import Servers (`cmdb_ci_server.csv`)**
   - Upload `cmdb_ci_server.csv` → Create Transform Map targeting **`Server [cmdb_ci_server]`**
   - Auto-map (`name`, `os`, `ip_address`, `environment`, `object_id`, `support_group`, `operational_status`) with Coalesce on `name` → Click **Transform**.
4. **Link Servers to Business Services (Optional 15-Second Step)**
   - Open `mypcpoc` in **Configuration → Servers**, scroll to **Related Items**, and add a **`Supports::Supported by`** relationship to **`POC-Portal`** (repeat for `ubuntu` → `Core-Infrastructure` and `vm-drift-test` → `Compliance-Audit`).

Within 15 minutes, `connector-itsm` + `graph-writer` will automatically merge ServiceNow's ownership, services, and relationships onto your live Azure VM nodes in Neo4j!
