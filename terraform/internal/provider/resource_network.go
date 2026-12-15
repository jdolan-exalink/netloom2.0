package provider

import (
	"context"

	"github.com/hashicorp/terraform-plugin-framework-validators/int64validator"
	"github.com/hashicorp/terraform-plugin-framework-validators/stringvalidator"
	"github.com/hashicorp/terraform-plugin-framework/path"
	"github.com/hashicorp/terraform-plugin-framework/resource"
	"github.com/hashicorp/terraform-plugin-framework/resource/schema"
	"github.com/hashicorp/terraform-plugin-framework/resource/schema/booldefault"
	"github.com/hashicorp/terraform-plugin-framework/resource/schema/int64planmodifier"
	"github.com/hashicorp/terraform-plugin-framework/resource/schema/planmodifier"
	"github.com/hashicorp/terraform-plugin-framework/resource/schema/stringdefault"
	"github.com/hashicorp/terraform-plugin-framework/resource/schema/stringplanmodifier"
	"github.com/hashicorp/terraform-plugin-framework/schema/validator"
	"github.com/hashicorp/terraform-plugin-framework/types"

	"github.com/jdolan-exalink/netloom2.0/terraform/internal/client"
)

type networkResource struct{ c *client.Client }

func newNetworkResource() resource.Resource { return &networkResource{} }

type networkModel struct {
	ID            types.String `tfsdk:"id"`
	Name          types.String `tfsdk:"name"`
	Subnet        types.String `tfsdk:"subnet"`
	Description   types.String `tfsdk:"description"`
	NetworkType   types.String `tfsdk:"network_type"`
	Remediation   types.Bool   `tfsdk:"remediation"`
	NATEnabled    types.Bool   `tfsdk:"nat_enabled"`
	GatewayPeerID types.Int64  `tfsdk:"gateway_peer_id"`
	GatewayIP     types.String `tfsdk:"gateway_ip"`
	BackupPeerID  types.Int64  `tfsdk:"backup_peer_id"`
	OpenToAll     types.Bool   `tfsdk:"open_to_all"`
	OrgID         types.Int64  `tfsdk:"org_id"`
}

func (r *networkResource) Metadata(_ context.Context, req resource.MetadataRequest, resp *resource.MetadataResponse) {
	resp.TypeName = req.ProviderTypeName + "_network"
}

func (r *networkResource) Schema(_ context.Context, _ resource.SchemaRequest, resp *resource.SchemaResponse) {
	resp.Schema = schema.Schema{
		Description: "A network (zone): a destination people's devices reach through the VPN, e.g. Planta = 10.10.10.0/24.",
		Attributes: map[string]schema.Attribute{
			"id":     schema.StringAttribute{Computed: true, PlanModifiers: []planmodifier.String{stringplanmodifier.UseStateForUnknown()}},
			"name":   schema.StringAttribute{Required: true},
			"subnet": schema.StringAttribute{Required: true, Description: "CIDR. Changing it creates a new network.", PlanModifiers: []planmodifier.String{stringplanmodifier.RequiresReplace()}},
			"description": schema.StringAttribute{Optional: true, Validators: []validator.String{stringvalidator.LengthAtLeast(1)},
				Description: "Leave it out for no description (an empty string is not allowed)."},
			"network_type": schema.StringAttribute{
				Optional: true, Computed: true, Default: stringdefault.StaticString("lan"),
				Validators:  []validator.String{stringvalidator.OneOf("lan", "vpn")},
				Description: "lan (behind a site or the hub) or vpn.",
			},
			"open_to_all": schema.BoolAttribute{Optional: true, Computed: true, Default: booldefault.StaticBool(true),
				Description: "Everyone in the organization reaches it (the \"All\" group, as the dashboard does for new networks). Set false to grant access only with netloom_group_network."},
			"remediation": schema.BoolAttribute{Optional: true, Computed: true, Default: booldefault.StaticBool(false),
				Description: "Reachable by devices in posture quarantine (update or antivirus servers)."},
			"nat_enabled": schema.BoolAttribute{Optional: true, Computed: true, Default: booldefault.StaticBool(true)},
			"gateway_peer_id": schema.Int64Attribute{Optional: true,
				Description: "Site (peer) that routes this network. During a route failover this keeps the primary site."},
			"gateway_ip": schema.StringAttribute{Optional: true, Description: "Next hop inside the site's LAN, if not the site itself."},
			"backup_peer_id": schema.Int64Attribute{Optional: true, Description: "Backup site for route failover. Needs gateway_peer_id; not with gateway_ip.",
				Validators: []validator.Int64{
					int64validator.AlsoRequires(path.MatchRoot("gateway_peer_id")),
					int64validator.ConflictsWith(path.MatchRoot("gateway_ip")),
				}},
			"org_id": schema.Int64Attribute{Computed: true, PlanModifiers: []planmodifier.Int64{int64planmodifier.UseStateForUnknown()}},
		},
	}
}

func (r *networkResource) Configure(_ context.Context, req resource.ConfigureRequest, resp *resource.ConfigureResponse) {
	r.c = clientFrom(req.ProviderData, &resp.Diagnostics)
}

func (m *networkModel) fill(n *client.Network) {
	m.ID = idString(n.ID)
	m.Name = types.StringValue(n.Name)
	m.Subnet = types.StringValue(n.Subnet)
	m.Description = fromStrPtr(n.Description)
	m.NetworkType = types.StringValue(n.NetworkType)
	m.Remediation = types.BoolValue(n.Remediation)
	m.NATEnabled = types.BoolValue(n.NATEnabled)
	m.GatewayPeerID = fromInt64Ptr(n.GatewayPeerID())
	m.GatewayIP = fromStrPtr(n.GatewayIP)
	m.BackupPeerID = fromInt64Ptr(n.BackupPeerID)
	m.OrgID = types.Int64Value(n.OrgID)
}

func (r *networkResource) Create(ctx context.Context, req resource.CreateRequest, resp *resource.CreateResponse) {
	var plan networkModel
	resp.Diagnostics.Append(req.Plan.Get(ctx, &plan)...)
	if resp.Diagnostics.HasError() {
		return
	}
	n, err := r.c.CreateNetwork(ctx, client.NetworkInput{
		Name: plan.Name.ValueString(), Subnet: plan.Subnet.ValueString(), Description: strPtr(plan.Description),
		NetworkType: plan.NetworkType.ValueString(), Remediation: plan.Remediation.ValueBool(),
		NATEnabled: plan.NATEnabled.ValueBool(), PeerID: int64Ptr(plan.GatewayPeerID), GatewayIP: strPtr(plan.GatewayIP),
		BackupPeerID: int64Ptr(plan.BackupPeerID),
	})
	err = applied(err, &resp.Diagnostics)
	if n == nil {
		resp.Diagnostics.AddError("No se pudo crear la red", err.Error())
		return
	}
	want := plan.OpenToAll.ValueBool()
	plan.fill(n)
	plan.OpenToAll = types.BoolValue(true) // the API opens every new network to All
	if err == nil && !want {
		if err = applied(r.c.SetOpenToAll(ctx, n, false), &resp.Diagnostics); err == nil {
			plan.OpenToAll = types.BoolValue(false)
		}
	}
	// Created but not finished: keep it in the state (Terraform marks it tainted) instead of
	// leaving an untracked network behind.
	resp.Diagnostics.Append(resp.State.Set(ctx, plan)...)
	if err != nil {
		resp.Diagnostics.AddError("La red se creó pero no se pudo terminar de configurar", err.Error())
	}
}

func (r *networkResource) Read(ctx context.Context, req resource.ReadRequest, resp *resource.ReadResponse) {
	var state networkModel
	resp.Diagnostics.Append(req.State.Get(ctx, &state)...)
	if resp.Diagnostics.HasError() {
		return
	}
	id, err := parseID(state.ID.ValueString())
	if err != nil {
		resp.Diagnostics.AddError("ID inválido", err.Error())
		return
	}
	n, err := r.c.GetNetwork(ctx, id)
	if client.IsNotFound(err) {
		resp.State.RemoveResource(ctx)
		return
	}
	if err != nil {
		resp.Diagnostics.AddError("No se pudo leer la red", err.Error())
		return
	}
	state.fill(n)
	open, err := r.c.OpenToAll(ctx, n)
	if err != nil {
		resp.Diagnostics.AddError("No se pudo leer el acceso de All a la red", err.Error())
		return
	}
	state.OpenToAll = types.BoolValue(open)
	resp.Diagnostics.Append(resp.State.Set(ctx, state)...)
}

func (r *networkResource) Update(ctx context.Context, req resource.UpdateRequest, resp *resource.UpdateResponse) {
	var plan, state networkModel
	resp.Diagnostics.Append(req.Plan.Get(ctx, &plan)...)
	resp.Diagnostics.Append(req.State.Get(ctx, &state)...)
	if resp.Diagnostics.HasError() {
		return
	}
	id, _ := parseID(state.ID.ValueString())
	fields := map[string]any{
		"name": plan.Name.ValueString(), "description": strPtr(plan.Description),
		"network_type": plan.NetworkType.ValueString(), "remediation": plan.Remediation.ValueBool(),
		"nat_enabled": plan.NATEnabled.ValueBool(), "gateway_ip": strPtr(plan.GatewayIP),
		"backup_peer_id": int64Ptr(plan.BackupPeerID),
	}
	// The gateway is only sent when it changes: during a failover the API holds the backup in
	// peer_id, and re-sending the primary would end the failover by hand.
	if !plan.GatewayPeerID.Equal(state.GatewayPeerID) {
		fields["peer_id"] = int64Ptr(plan.GatewayPeerID)
	}
	n, err := r.c.UpdateNetwork(ctx, id, fields)
	err = applied(err, &resp.Diagnostics)
	if err != nil {
		resp.Diagnostics.AddError("No se pudo actualizar la red", err.Error())
		return
	}
	if !plan.OpenToAll.Equal(state.OpenToAll) {
		if err := applied(r.c.SetOpenToAll(ctx, n, plan.OpenToAll.ValueBool()), &resp.Diagnostics); err != nil {
			resp.Diagnostics.AddError("No se pudo cambiar el acceso de All a la red", err.Error())
			return
		}
	}
	plan.fill(n)
	resp.Diagnostics.Append(resp.State.Set(ctx, plan)...)
}

func (r *networkResource) Delete(ctx context.Context, req resource.DeleteRequest, resp *resource.DeleteResponse) {
	var state networkModel
	resp.Diagnostics.Append(req.State.Get(ctx, &state)...)
	if resp.Diagnostics.HasError() {
		return
	}
	id, _ := parseID(state.ID.ValueString())
	if err := applied(r.c.DeleteNetwork(ctx, id), &resp.Diagnostics); err != nil && !client.IsNotFound(err) {
		resp.Diagnostics.AddError("No se pudo borrar la red", err.Error())
	}
}

func (r *networkResource) ImportState(ctx context.Context, req resource.ImportStateRequest, resp *resource.ImportStateResponse) {
	if _, err := parseID(req.ID); err != nil {
		resp.Diagnostics.AddError("ID inválido", err.Error())
		return
	}
	resp.Diagnostics.Append(resp.State.SetAttribute(ctx, path.Root("id"), req.ID)...)
}
