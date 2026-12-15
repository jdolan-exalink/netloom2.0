package provider

import (
	"context"
	"fmt"
	"strings"

	"github.com/hashicorp/terraform-plugin-framework/datasource"
	"github.com/hashicorp/terraform-plugin-framework/datasource/schema"
	"github.com/hashicorp/terraform-plugin-framework/types"

	"github.com/jdolan-exalink/netloom2.0/terraform/internal/client"
)

// ---- data "netloom_network" -------------------------------------------------------------------

type networkDataSource struct{ c *client.Client }

func newNetworkDataSource() datasource.DataSource { return &networkDataSource{} }

type networkDataModel struct {
	ID     types.String `tfsdk:"id"`
	Name   types.String `tfsdk:"name"`
	Subnet types.String `tfsdk:"subnet"`
}

func (d *networkDataSource) Metadata(_ context.Context, req datasource.MetadataRequest, resp *datasource.MetadataResponse) {
	resp.TypeName = req.ProviderTypeName + "_network"
}

func (d *networkDataSource) Schema(_ context.Context, _ datasource.SchemaRequest, resp *datasource.SchemaResponse) {
	resp.Schema = schema.Schema{
		Description: "Looks up a network by name (exact, case-insensitive).",
		Attributes: map[string]schema.Attribute{
			"name":   schema.StringAttribute{Required: true},
			"id":     schema.StringAttribute{Computed: true},
			"subnet": schema.StringAttribute{Computed: true},
		},
	}
}

func (d *networkDataSource) Configure(_ context.Context, req datasource.ConfigureRequest, resp *datasource.ConfigureResponse) {
	d.c = clientFrom(req.ProviderData, &resp.Diagnostics)
}

func (d *networkDataSource) Read(ctx context.Context, req datasource.ReadRequest, resp *datasource.ReadResponse) {
	var m networkDataModel
	resp.Diagnostics.Append(req.Config.Get(ctx, &m)...)
	if resp.Diagnostics.HasError() {
		return
	}
	all, err := d.c.ListNetworks(ctx)
	if err != nil {
		resp.Diagnostics.AddError("No se pudieron leer las redes", err.Error())
		return
	}
	var found []client.Network
	for _, n := range all {
		if strings.EqualFold(n.Name, m.Name.ValueString()) {
			found = append(found, n)
		}
	}
	if len(found) != 1 {
		resp.Diagnostics.AddError("Red no encontrada", fmt.Sprintf("hay %d redes llamadas %q", len(found), m.Name.ValueString()))
		return
	}
	m.ID, m.Subnet = idString(found[0].ID), types.StringValue(found[0].Subnet)
	resp.Diagnostics.Append(resp.State.Set(ctx, m)...)
}

// ---- data "netloom_group" ---------------------------------------------------------------------

type groupDataSource struct{ c *client.Client }

func newGroupDataSource() datasource.DataSource { return &groupDataSource{} }

type groupDataModel struct {
	ID          types.String `tfsdk:"id"`
	Name        types.String `tfsdk:"name"`
	Description types.String `tfsdk:"description"`
}

func (d *groupDataSource) Metadata(_ context.Context, req datasource.MetadataRequest, resp *datasource.MetadataResponse) {
	resp.TypeName = req.ProviderTypeName + "_group"
}

func (d *groupDataSource) Schema(_ context.Context, _ datasource.SchemaRequest, resp *datasource.SchemaResponse) {
	resp.Schema = schema.Schema{
		Description: "Looks up a group by name (exact, case-insensitive), e.g. one synced from the directory.",
		Attributes: map[string]schema.Attribute{
			"name":        schema.StringAttribute{Required: true},
			"id":          schema.StringAttribute{Computed: true},
			"description": schema.StringAttribute{Computed: true},
		},
	}
}

func (d *groupDataSource) Configure(_ context.Context, req datasource.ConfigureRequest, resp *datasource.ConfigureResponse) {
	d.c = clientFrom(req.ProviderData, &resp.Diagnostics)
}

func (d *groupDataSource) Read(ctx context.Context, req datasource.ReadRequest, resp *datasource.ReadResponse) {
	var m groupDataModel
	resp.Diagnostics.Append(req.Config.Get(ctx, &m)...)
	if resp.Diagnostics.HasError() {
		return
	}
	all, err := d.c.ListGroups(ctx)
	if err != nil {
		resp.Diagnostics.AddError("No se pudieron leer los grupos", err.Error())
		return
	}
	var found []client.Group
	for _, g := range all {
		if strings.EqualFold(g.Name, m.Name.ValueString()) {
			found = append(found, g)
		}
	}
	if len(found) != 1 {
		resp.Diagnostics.AddError("Grupo no encontrado", fmt.Sprintf("hay %d grupos llamados %q", len(found), m.Name.ValueString()))
		return
	}
	m.ID, m.Description = idString(found[0].ID), fromStrPtr(found[0].Description)
	resp.Diagnostics.Append(resp.State.Set(ctx, m)...)
}

// ---- data "netloom_user" ----------------------------------------------------------------------

type userDataSource struct{ c *client.Client }

func newUserDataSource() datasource.DataSource { return &userDataSource{} }

type userDataModel struct {
	ID       types.String `tfsdk:"id"`
	Username types.String `tfsdk:"username"`
	Email    types.String `tfsdk:"email"`
	Active   types.Bool   `tfsdk:"is_active"`
}

func (d *userDataSource) Metadata(_ context.Context, req datasource.MetadataRequest, resp *datasource.MetadataResponse) {
	resp.TypeName = req.ProviderTypeName + "_user"
}

func (d *userDataSource) Schema(_ context.Context, _ datasource.SchemaRequest, resp *datasource.SchemaResponse) {
	resp.Schema = schema.Schema{
		Description: "Looks up a person by username or email (case-insensitive).",
		Attributes: map[string]schema.Attribute{
			"username":  schema.StringAttribute{Required: true, Description: "Username or email."},
			"id":        schema.StringAttribute{Computed: true},
			"email":     schema.StringAttribute{Computed: true},
			"is_active": schema.BoolAttribute{Computed: true},
		},
	}
}

func (d *userDataSource) Configure(_ context.Context, req datasource.ConfigureRequest, resp *datasource.ConfigureResponse) {
	d.c = clientFrom(req.ProviderData, &resp.Diagnostics)
}

func (d *userDataSource) Read(ctx context.Context, req datasource.ReadRequest, resp *datasource.ReadResponse) {
	var m userDataModel
	resp.Diagnostics.Append(req.Config.Get(ctx, &m)...)
	if resp.Diagnostics.HasError() {
		return
	}
	all, err := d.c.SearchUsers(ctx, m.Username.ValueString())
	if err != nil {
		resp.Diagnostics.AddError("No se pudieron leer las personas", err.Error())
		return
	}
	want := m.Username.ValueString()
	var found []client.User
	for _, u := range all {
		if strings.EqualFold(u.Username, want) || (u.Email != nil && strings.EqualFold(*u.Email, want)) {
			found = append(found, u)
		}
	}
	if len(found) != 1 {
		resp.Diagnostics.AddError("Persona no encontrada", fmt.Sprintf("hay %d personas con usuario o correo %q", len(found), want))
		return
	}
	u := found[0]
	m.ID, m.Email, m.Active = idString(u.ID), fromStrPtr(u.Email), types.BoolValue(u.IsActive)
	resp.Diagnostics.Append(resp.State.Set(ctx, m)...)
}
