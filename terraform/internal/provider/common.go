package provider

import (
	"fmt"
	"regexp"
	"strconv"
	"strings"

	"github.com/hashicorp/terraform-plugin-framework/diag"
	"github.com/hashicorp/terraform-plugin-framework/types"

	"github.com/jdolan-exalink/netloom2.0/terraform/internal/client"
)

// trimmed: the API strips surrounding spaces, which would make the result differ from the plan.
var trimmed = regexp.MustCompile(`^\S(.*\S)?$`)

func clientFrom(data any, diags *diag.Diagnostics) *client.Client {
	if data == nil {
		return nil // ValidateConfig: the provider is not configured yet
	}
	c, ok := data.(*client.Client)
	if !ok {
		diags.AddError("Configuración del provider inesperada", fmt.Sprintf("se esperaba *client.Client, llegó %T", data))
		return nil
	}
	return c
}

func parseID(s string) (int64, error) {
	id, err := strconv.ParseInt(strings.TrimSpace(s), 10, 64)
	if err != nil || id <= 0 {
		return 0, fmt.Errorf("ID inválido %q: un número", s)
	}
	return id, nil
}

// parsePair reads "a/b" import IDs.
func parsePair(s string) (int64, int64, error) {
	parts := strings.Split(s, "/")
	if len(parts) != 2 {
		return 0, 0, fmt.Errorf("ID inválido %q: se espera <id>/<id>", s)
	}
	a, err := parseID(parts[0])
	if err != nil {
		return 0, 0, err
	}
	b, err := parseID(parts[1])
	if err != nil {
		return 0, 0, err
	}
	return a, b, nil
}

func idString(id int64) types.String { return types.StringValue(strconv.FormatInt(id, 10)) }

func pairString(a, b int64) types.String { return types.StringValue(fmt.Sprintf("%d/%d", a, b)) }

func strPtr(v types.String) *string {
	if v.IsNull() || v.IsUnknown() {
		return nil
	}
	s := v.ValueString()
	return &s
}

func fromStrPtr(p *string) types.String {
	if p == nil || *p == "" {
		return types.StringNull()
	}
	return types.StringValue(*p)
}

func int64Ptr(v types.Int64) *int64 {
	if v.IsNull() || v.IsUnknown() {
		return nil
	}
	i := v.ValueInt64()
	return &i
}

func fromInt64Ptr(p *int64) types.Int64 {
	if p == nil {
		return types.Int64Null()
	}
	return types.Int64Value(*p)
}

// applied turns a saved-but-not-yet-applied change into a warning: the object exists and NetLoom
// retries the WireGuard apply on its own, so Terraform must record it.
func applied(err error, diags *diag.Diagnostics) error {
	if client.IsApplyPending(err) {
		diags.AddWarning("Guardado en NetLoom; aplicación pendiente en WireGuard",
			err.Error()+". NetLoom reintenta aplicarlo solo; revisá el estado del servidor si persiste.")
		return nil
	}
	return err
}
