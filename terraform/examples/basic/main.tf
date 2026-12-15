# NetLoom as code: the support team reaches the plant network, can't open connections to sales,
# and servers join with an enrollment key. docs/TERRAFORM.md
terraform {
  required_providers {
    netloom = {
      source = "jdolan-exalink/netloom"
    }
  }
}

# NETLOOM_URL and NETLOOM_TOKEN (an nlt_ API token) come from the environment.
provider "netloom" {}

resource "netloom_network" "planta" {
  name        = "Planta"
  subnet      = "10.10.10.0/24"
  description = "PLCs and SCADA"
  open_to_all = false # only the groups granted below
}

resource "netloom_group" "soporte" {
  name        = "soporte"
  description = "Support team"
}

# A group that already exists, e.g. synced from Entra ID or Google Workspace.
data "netloom_group" "ventas" {
  name = "ventas"
}

resource "netloom_group_network" "soporte_planta" {
  group_id   = netloom_group.soporte.id
  network_id = netloom_network.planta.id
  action     = "allow"
}

resource "netloom_policy" "soporte_no_ventas" {
  source_group_id = netloom_group.soporte.id
  dest_group_id   = data.netloom_group.ventas.id
  direction       = "outbound"
  action          = "deny"
}

data "netloom_user" "ana" {
  username = "ana@example.com"
}

resource "netloom_user_group" "ana_soporte" {
  user_id  = data.netloom_user.ana.id
  group_id = netloom_group.soporte.id
}

resource "netloom_enrollment_key" "servers" {
  name             = "plant servers"
  reusable         = true
  expires_in_hours = 0 # never
  group_ids        = [netloom_group.soporte.id]
}

output "enrollment_key" {
  value     = netloom_enrollment_key.servers.key
  sensitive = true
}
