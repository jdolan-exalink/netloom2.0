package provider

import (
	"context"
	"os"
	"strings"

	"github.com/hashicorp/terraform-plugin-framework/datasource"
	"github.com/hashicorp/terraform-plugin-framework/provider"
	"github.com/hashicorp/terraform-plugin-framework/provider/schema"
	"github.com/hashicorp/terraform-plugin-framework/resource"
	"github.com/hashicorp/terraform-plugin-framework/types"

	"github.com/jdolan-exalink/netloom2.0/terraform/internal/client"
)

var _ provider.Provider = (*netloomProvider)(nil)

type netloomProvider struct{ version string }

// New returns the provider factory.
func New(version string) func() provider.Provider {
	return func() provider.Provider { return &netloomProvider{version: version} }
}

type providerModel struct {
	URL          types.String `tfsdk:"url"`
	Token        types.String `tfsdk:"token"`
	CertSHA256   types.String `tfsdk:"cert_sha256"`
	Insecure     types.Bool   `tfsdk:"insecure"`
	Organization types.String `tfsdk:"organization"`
}

func (p *netloomProvider) Metadata(_ context.Context, _ provider.MetadataRequest, resp *provider.MetadataResponse) {
	resp.TypeName = "netloom"
	resp.Version = p.version
}

func (p *netloomProvider) Schema(_ context.Context, _ provider.SchemaRequest, resp *provider.SchemaResponse) {
	resp.Schema = schema.Schema{
		Description: "NetLoom: networks, groups, access and enrollment keys as code.",
		Attributes: map[string]schema.Attribute{
			"url":          schema.StringAttribute{Optional: true, Description: "Dashboard URL, e.g. https://vpn.example.com:7776. Env: NETLOOM_URL."},
			"token":        schema.StringAttribute{Optional: true, Sensitive: true, Description: "Personal API token (nlt_...). Env: NETLOOM_TOKEN."},
			"cert_sha256":  schema.StringAttribute{Optional: true, Description: "SHA-256 fingerprint of a self-signed server certificate to pin. Env: NETLOOM_CERT_SHA256."},
			"insecure":     schema.BoolAttribute{Optional: true, Description: "Skip TLS verification (tests only). Env: NETLOOM_INSECURE=1."},
			"organization": schema.StringAttribute{Optional: true, Description: "Superadmins on a multitenant server: organization ID to work in. Env: NETLOOM_ORG."},
		},
	}
}

func pick(v types.String, env string) string {
	if !v.IsNull() && !v.IsUnknown() && v.ValueString() != "" {
		return v.ValueString()
	}
	return os.Getenv(env)
}

func (p *netloomProvider) Configure(ctx context.Context, req provider.ConfigureRequest, resp *provider.ConfigureResponse) {
	var cfg providerModel
	resp.Diagnostics.Append(req.Config.Get(ctx, &cfg)...)
	if resp.Diagnostics.HasError() {
		return
	}
	insecure := cfg.Insecure.ValueBool()
	if cfg.Insecure.IsNull() {
		v := strings.ToLower(os.Getenv("NETLOOM_INSECURE"))
		insecure = v == "1" || v == "true"
	}
	c, err := client.New(client.Config{
		URL:          pick(cfg.URL, "NETLOOM_URL"),
		Token:        pick(cfg.Token, "NETLOOM_TOKEN"),
		CertSHA256:   pick(cfg.CertSHA256, "NETLOOM_CERT_SHA256"),
		Insecure:     insecure,
		Organization: pick(cfg.Organization, "NETLOOM_ORG"),
		UserAgent:    "terraform-provider-netloom/" + p.version,
	})
	if err != nil {
		resp.Diagnostics.AddError("No se pudo configurar el provider de NetLoom", err.Error())
		return
	}
	// One scoped call up front: a wrong organization or URL answers 404 everywhere, which reads
	// would otherwise take for "deleted" and drop from the state.
	if err := c.Check(ctx); err != nil {
		resp.Diagnostics.AddError("No se pudo conectar con NetLoom", err.Error())
		return
	}
	resp.ResourceData = c
	resp.DataSourceData = c
}

func (p *netloomProvider) Resources(context.Context) []func() resource.Resource {
	return []func() resource.Resource{
		newNetworkResource, newGroupResource, newGroupNetworkResource, newPolicyResource,
		newUserGroupResource, newEnrollmentKeyResource,
	}
}

func (p *netloomProvider) DataSources(context.Context) []func() datasource.DataSource {
	return []func() datasource.DataSource{newNetworkDataSource, newGroupDataSource, newUserDataSource}
}
