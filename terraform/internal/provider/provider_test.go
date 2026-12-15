package provider

import (
	"context"
	"fmt"
	"os"
	"regexp"
	"strconv"
	"testing"

	"github.com/hashicorp/terraform-plugin-framework/providerserver"
	"github.com/hashicorp/terraform-plugin-go/tfprotov6"
	"github.com/hashicorp/terraform-plugin-testing/helper/resource"
	"github.com/hashicorp/terraform-plugin-testing/terraform"

	"github.com/jdolan-exalink/netloom2.0/terraform/internal/client"
)

// Acceptance tests run against a real, throwaway NetLoom (terraform/acc/run-server.sh) with
// TF_ACC=1, NETLOOM_URL and NETLOOM_TOKEN set.

var factories = map[string]func() (tfprotov6.ProviderServer, error){
	"netloom": providerserver.NewProtocol6WithError(New("test")()),
}

func accClient(t *testing.T) *client.Client {
	t.Helper()
	c, err := client.New(client.Config{URL: os.Getenv("NETLOOM_URL"), Token: os.Getenv("NETLOOM_TOKEN")})
	if err != nil {
		t.Fatal(err)
	}
	return c
}

func preCheck(t *testing.T) {
	if os.Getenv("NETLOOM_URL") == "" || os.Getenv("NETLOOM_TOKEN") == "" {
		t.Fatal("NETLOOM_URL y NETLOOM_TOKEN son necesarios para las pruebas de aceptación")
	}
}

func config(netName, netDesc, policyAction, groupDesc string) string {
	desc := ""
	if groupDesc != "" {
		desc = fmt.Sprintf("description = %q", groupDesc)
	}
	return fmt.Sprintf(`
resource "netloom_network" "planta" {
  name        = %[1]q
  subnet      = "10.77.10.0/24"
  description = %[2]q
  open_to_all = false
}

resource "netloom_group" "soporte" {
  name = "tf-soporte"
  %[4]s
}

resource "netloom_group" "ventas" {
  name = "tf-ventas"
}

resource "netloom_group_network" "soporte_planta" {
  group_id   = netloom_group.soporte.id
  network_id = netloom_network.planta.id
}

resource "netloom_policy" "soporte_ventas" {
  source_group_id = netloom_group.soporte.id
  dest_group_id   = netloom_group.ventas.id
  action          = %[3]q
}

data "netloom_user" "admin" {
  username = "admin"
}

resource "netloom_user_group" "admin_soporte" {
  user_id  = data.netloom_user.admin.id
  group_id = netloom_group.soporte.id
}

resource "netloom_user_group" "admin_ventas" {
  user_id  = data.netloom_user.admin.id
  group_id = netloom_group.ventas.id
}

resource "netloom_enrollment_key" "servers" {
  name             = "tf-servers"
  reusable         = true
  expires_in_hours = 0
  group_ids        = [netloom_group.soporte.id]
}

resource "netloom_enrollment_key" "single" {
  name = "tf-single"
}

resource "netloom_enrollment_key" "two_days" {
  name             = "tf-two-days"
  expires_in_hours = 48
}

data "netloom_group" "soporte" {
  name       = "TF-SOPORTE"
  depends_on = [netloom_group.soporte]
}

data "netloom_network" "planta" {
  name       = netloom_network.planta.name
  depends_on = [netloom_network.planta]
}
`, netName, netDesc, policyAction, desc)
}

func TestAccEverything(t *testing.T) {
	var netID, keyID string
	t.Cleanup(func() { noPendingApplies(t) })
	resource.Test(t, resource.TestCase{
		PreCheck:                 func() { preCheck(t) },
		ProtoV6ProviderFactories: factories,
		CheckDestroy:             checkDestroyed(t, &netID, &keyID),
		Steps: []resource.TestStep{
			{
				Config: config("tf-planta", "PLC", "allow", "mesa de ayuda"),
				Check: resource.ComposeAggregateTestCheckFunc(
					resource.TestCheckResourceAttr("netloom_network.planta", "subnet", "10.77.10.0/24"),
					resource.TestCheckResourceAttr("netloom_network.planta", "network_type", "lan"),
					resource.TestCheckResourceAttr("netloom_network.planta", "nat_enabled", "true"),
					resource.TestCheckResourceAttr("netloom_network.planta", "open_to_all", "false"),
					resource.TestCheckResourceAttr("netloom_group_network.soporte_planta", "action", "allow"),
					resource.TestCheckResourceAttr("netloom_policy.soporte_ventas", "direction", "both"),
					resource.TestCheckResourceAttr("netloom_policy.soporte_ventas", "enabled", "true"),
					resource.TestCheckResourceAttrPair("data.netloom_group.soporte", "id", "netloom_group.soporte", "id"),
					resource.TestCheckResourceAttrPair("data.netloom_network.planta", "id", "netloom_network.planta", "id"),
					resource.TestCheckResourceAttr("data.netloom_network.planta", "subnet", "10.77.10.0/24"),
					resource.TestMatchResourceAttr("netloom_enrollment_key.servers", "key", keyPattern),
					resource.TestCheckNoResourceAttr("netloom_enrollment_key.servers", "expires_at"),
					resource.TestCheckResourceAttr("netloom_enrollment_key.servers", "group_ids.#", "1"),
					resource.TestCheckResourceAttr("netloom_enrollment_key.single", "max_uses", "1"),
					resource.TestCheckResourceAttr("netloom_enrollment_key.single", "reusable", "false"),
					keep("netloom_network.planta", &netID),
					keep("netloom_enrollment_key.servers", &keyID),
					userInGroups(t, "netloom_group.soporte", "netloom_group.ventas"),
					allCannotReach(t),
				),
			},
			// In-place updates keep the IDs; removing the description clears it.
			{
				Config: config("tf-planta-2", "PLC y SCADA", "deny", ""),
				Check: resource.ComposeAggregateTestCheckFunc(
					resource.TestCheckResourceAttr("netloom_network.planta", "name", "tf-planta-2"),
					resource.TestCheckResourceAttr("netloom_network.planta", "description", "PLC y SCADA"),
					resource.TestCheckResourceAttr("netloom_policy.soporte_ventas", "action", "deny"),
					resource.TestCheckNoResourceAttr("netloom_group.soporte", "description"),
					sameAs("netloom_network.planta", &netID),
					sameAs("netloom_enrollment_key.servers", &keyID),
				),
			},
			{ResourceName: "netloom_network.planta", ImportState: true, ImportStateVerify: true},
			{ResourceName: "netloom_group.soporte", ImportState: true, ImportStateVerify: true},
			{ResourceName: "netloom_group_network.soporte_planta", ImportState: true, ImportStateVerify: true},
			{ResourceName: "netloom_policy.soporte_ventas", ImportState: true, ImportStateVerify: true},
			{ResourceName: "netloom_user_group.admin_soporte", ImportState: true, ImportStateVerify: true},
			{
				ResourceName: "netloom_enrollment_key.servers", ImportState: true, ImportStateVerify: true,
				ImportStateVerifyIgnore: []string{"key"}, // only known at creation
			},
			{ResourceName: "netloom_enrollment_key.single", ImportState: true, ImportStateVerify: true, ImportStateVerifyIgnore: []string{"key"}},
			{ResourceName: "netloom_enrollment_key.two_days", ImportState: true, ImportStateVerify: true, ImportStateVerifyIgnore: []string{"key"}},
			// Deleted outside Terraform: the next plan recreates it.
			{
				PreConfig: func() {
					id, _ := strconv.ParseInt(netID, 10, 64)
					if err := accClient(t).DeleteNetwork(context.Background(), id); err != nil && !client.IsApplyPending(err) {
						t.Fatal(err)
					}
				},
				Config: config("tf-planta-2", "PLC y SCADA", "deny", ""),
				Check: resource.ComposeAggregateTestCheckFunc(
					resource.TestCheckResourceAttr("netloom_network.planta", "name", "tf-planta-2"),
					keep("netloom_network.planta", &netID),
				),
			},
		},
	})
}

// Mistakes are caught at plan time or refused, never half-applied.
func TestAccRefusals(t *testing.T) {
	t.Cleanup(func() { noPendingApplies(t) })
	resource.Test(t, resource.TestCase{
		PreCheck:                 func() { preCheck(t) },
		ProtoV6ProviderFactories: factories,
		Steps: []resource.TestStep{
			{
				Config: `
resource "netloom_network" "x" {
  name           = "x"
  subnet         = "10.78.0.0/24"
  backup_peer_id = 5
}`,
				ExpectError: regexp.MustCompile(`gateway_peer_id`),
			},
			{
				Config: `
resource "netloom_enrollment_key" "x" {
  name     = "x"
  max_uses = 5
}`,
				ExpectError: regexp.MustCompile(`reusable`),
			},
			{
				Config: `
provider "netloom" { organization = "999" }
resource "netloom_group" "x" { name = "tf-x" }`,
				ExpectError: regexp.MustCompile(`404`),
			},
			{
				Config: `
resource "netloom_group" "a" { name = "tf-a" }
resource "netloom_group" "b" { name = "tf-b" }
resource "netloom_policy" "p1" {
  source_group_id = netloom_group.a.id
  dest_group_id   = netloom_group.b.id
}
resource "netloom_policy" "p2" {
  source_group_id = netloom_group.a.id
  dest_group_id   = netloom_group.b.id
  action          = "deny"
  depends_on      = [netloom_policy.p1]
}`,
				ExpectError: regexp.MustCompile(`ya existe una política`),
			},
		},
	})
}

// noPendingApplies: with NETLOOM_ACC_SERVER_LOG set, every change must have been applied to
// WireGuard for real (no 503 "saved, apply pending"), so the normal path is what was tested.
func noPendingApplies(t *testing.T) {
	logPath := os.Getenv("NETLOOM_ACC_SERVER_LOG")
	if logPath == "" {
		return
	}
	data, err := os.ReadFile(logPath)
	if err != nil {
		t.Errorf("server log: %v", err)
		return
	}
	if n := regexp.MustCompile(`" 503`).FindAll(data, -1); len(n) > 0 {
		t.Errorf("el servidor respondió 503 (aplicación pendiente) %d veces: WireGuard no se aplicó", len(n))
	}
}

func allCannotReach(t *testing.T) resource.TestCheckFunc {
	return func(s *terraform.State) error {
		id, _ := strconv.ParseInt(s.RootModule().Resources["netloom_network.planta"].Primary.ID, 10, 64)
		n, err := accClient(t).GetNetwork(context.Background(), id)
		if err != nil {
			return err
		}
		open, err := accClient(t).OpenToAll(context.Background(), n)
		if err != nil || open {
			return fmt.Errorf("All sigue llegando a la red (open=%v, err=%v)", open, err)
		}
		return nil
	}
}

var keyPattern = regexp.MustCompile(`^nlek_`)

func keep(name string, into *string) resource.TestCheckFunc {
	return func(s *terraform.State) error {
		rs, ok := s.RootModule().Resources[name]
		if !ok {
			return fmt.Errorf("%s no está en el estado", name)
		}
		*into = rs.Primary.ID
		return nil
	}
}

func sameAs(name string, want *string) resource.TestCheckFunc {
	return func(s *terraform.State) error {
		if got := s.RootModule().Resources[name].Primary.ID; got != *want {
			return fmt.Errorf("%s cambió de ID: %s → %s (se reemplazó en vez de actualizarse)", name, *want, got)
		}
		return nil
	}
}

func userInGroups(t *testing.T, groups ...string) resource.TestCheckFunc {
	return func(s *terraform.State) error {
		u, _ := strconv.ParseInt(s.RootModule().Resources["data.netloom_user.admin"].Primary.ID, 10, 64)
		for _, name := range groups {
			g, _ := strconv.ParseInt(s.RootModule().Resources[name].Primary.ID, 10, 64)
			ok, err := accClient(t).HasUserGroup(context.Background(), u, g)
			if err != nil || !ok {
				return fmt.Errorf("admin no quedó en %s: %v", name, err)
			}
		}
		return nil
	}
}

func checkDestroyed(t *testing.T, netID, keyID *string) resource.TestCheckFunc {
	return func(*terraform.State) error {
		c := accClient(t)
		ctx := context.Background()
		id, _ := strconv.ParseInt(*netID, 10, 64)
		if _, err := c.GetNetwork(ctx, id); !client.IsNotFound(err) {
			return fmt.Errorf("la red %d sigue existiendo (%v)", id, err)
		}
		k, _ := strconv.ParseInt(*keyID, 10, 64)
		if _, err := c.GetEnrollmentKey(ctx, k); !client.IsNotFound(err) {
			return fmt.Errorf("la clave %d no se revocó (%v)", k, err)
		}
		groups, err := c.ListGroups(ctx)
		if err != nil {
			return err
		}
		for _, g := range groups {
			if g.Name == "tf-soporte" || g.Name == "tf-ventas" {
				return fmt.Errorf("el grupo %s sigue existiendo", g.Name)
			}
		}
		return nil
	}
}
