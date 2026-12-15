package provider

import (
	"context"

	"github.com/hashicorp/terraform-plugin-framework-validators/stringvalidator"
	"github.com/hashicorp/terraform-plugin-framework/path"
	"github.com/hashicorp/terraform-plugin-framework/resource"
	"github.com/hashicorp/terraform-plugin-framework/resource/schema"
	"github.com/hashicorp/terraform-plugin-framework/resource/schema/int64planmodifier"
	"github.com/hashicorp/terraform-plugin-framework/resource/schema/planmodifier"
	"github.com/hashicorp/terraform-plugin-framework/resource/schema/stringdefault"
	"github.com/hashicorp/terraform-plugin-framework/resource/schema/stringplanmodifier"
	"github.com/hashicorp/terraform-plugin-framework/schema/validator"
	"github.com/hashicorp/terraform-plugin-framework/types"

	"github.com/jdolan-exalink/netloom2.0/terraform/internal/client"
)

var replaceInt = []planmodifier.Int64{int64planmodifier.RequiresReplace()}
var keepID = []planmodifier.String{stringplanmodifier.UseStateForUnknown()}

// ---- netloom_group_network --------------------------------------------------------------------

type groupNetworkResource struct{ c *client.Client }

func newGroupNetworkResource() resource.Resource { return &groupNetworkResource{} }

type groupNetworkModel struct {
	ID        types.String `tfsdk:"id"`
	GroupID   types.Int64  `tfsdk:"group_id"`
	NetworkID types.Int64  `tfsdk:"network_id"`
	Action    types.String `tfsdk:"action"`
}

func (r *groupNetworkResource) Metadata(_ context.Context, req resource.MetadataRequest, resp *resource.MetadataResponse) {
	resp.TypeName = req.ProviderTypeName + "_group_network"
}

func (r *groupNetworkResource) Schema(_ context.Context, _ resource.SchemaRequest, resp *resource.SchemaResponse) {
	resp.Schema = schema.Schema{
		Description: "What a group reaches: group → network, allow or deny (deny wins over allow from other groups). Import as <group_id>/<network_id>.",
		Attributes: map[string]schema.Attribute{
			"id":         schema.StringAttribute{Computed: true, PlanModifiers: keepID},
			"group_id":   schema.Int64Attribute{Required: true, PlanModifiers: replaceInt},
			"network_id": schema.Int64Attribute{Required: true, PlanModifiers: replaceInt},
			"action": schema.StringAttribute{
				Optional: true, Computed: true, Default: stringdefault.StaticString("allow"),
				Validators:    []validator.String{stringvalidator.OneOf("allow", "deny")},
				PlanModifiers: []planmodifier.String{stringplanmodifier.RequiresReplace()},
			},
		},
	}
}

func (r *groupNetworkResource) Configure(_ context.Context, req resource.ConfigureRequest, resp *resource.ConfigureResponse) {
	r.c = clientFrom(req.ProviderData, &resp.Diagnostics)
}

func (r *groupNetworkResource) Create(ctx context.Context, req resource.CreateRequest, resp *resource.CreateResponse) {
	var plan groupNetworkModel
	resp.Diagnostics.Append(req.Plan.Get(ctx, &plan)...)
	if resp.Diagnostics.HasError() {
		return
	}
	a, err := r.c.AssignGroupNetwork(ctx, plan.GroupID.ValueInt64(), plan.NetworkID.ValueInt64(), plan.Action.ValueString())
	err = applied(err, &resp.Diagnostics)
	if err != nil {
		resp.Diagnostics.AddError("No se pudo dar acceso del grupo a la red", err.Error())
		return
	}
	plan.ID = pairString(plan.GroupID.ValueInt64(), a.NetworkID)
	plan.Action = types.StringValue(a.Action)
	resp.Diagnostics.Append(resp.State.Set(ctx, plan)...)
}

func (r *groupNetworkResource) Read(ctx context.Context, req resource.ReadRequest, resp *resource.ReadResponse) {
	var state groupNetworkModel
	resp.Diagnostics.Append(req.State.Get(ctx, &state)...)
	if resp.Diagnostics.HasError() {
		return
	}
	g, n, err := parsePair(state.ID.ValueString())
	if err != nil {
		resp.Diagnostics.AddError("ID inválido", err.Error())
		return
	}
	a, err := r.c.GetGroupNetwork(ctx, g, n)
	if client.IsNotFound(err) {
		resp.State.RemoveResource(ctx)
		return
	}
	if err != nil {
		resp.Diagnostics.AddError("No se pudo leer el acceso", err.Error())
		return
	}
	state.GroupID, state.NetworkID, state.Action = types.Int64Value(g), types.Int64Value(n), types.StringValue(a.Action)
	resp.Diagnostics.Append(resp.State.Set(ctx, state)...)
}

func (r *groupNetworkResource) Update(ctx context.Context, req resource.UpdateRequest, resp *resource.UpdateResponse) {
	resp.Diagnostics.AddError("Cambio no soportado", "todo cambio reemplaza el acceso")
}

func (r *groupNetworkResource) Delete(ctx context.Context, req resource.DeleteRequest, resp *resource.DeleteResponse) {
	var state groupNetworkModel
	resp.Diagnostics.Append(req.State.Get(ctx, &state)...)
	if resp.Diagnostics.HasError() {
		return
	}
	g, n, _ := parsePair(state.ID.ValueString())
	if err := applied(r.c.RemoveGroupNetwork(ctx, g, n), &resp.Diagnostics); err != nil && !client.IsNotFound(err) {
		resp.Diagnostics.AddError("No se pudo quitar el acceso", err.Error())
	}
}

func (r *groupNetworkResource) ImportState(ctx context.Context, req resource.ImportStateRequest, resp *resource.ImportStateResponse) {
	if _, _, err := parsePair(req.ID); err != nil {
		resp.Diagnostics.AddError("ID inválido", err.Error())
		return
	}
	resp.Diagnostics.Append(resp.State.SetAttribute(ctx, path.Root("id"), req.ID)...)
}

// ---- netloom_user_group -----------------------------------------------------------------------

type userGroupResource struct{ c *client.Client }

func newUserGroupResource() resource.Resource { return &userGroupResource{} }

type userGroupModel struct {
	ID      types.String `tfsdk:"id"`
	UserID  types.Int64  `tfsdk:"user_id"`
	GroupID types.Int64  `tfsdk:"group_id"`
}

func (r *userGroupResource) Metadata(_ context.Context, req resource.MetadataRequest, resp *resource.MetadataResponse) {
	resp.TypeName = req.ProviderTypeName + "_user_group"
}

func (r *userGroupResource) Schema(_ context.Context, _ resource.SchemaRequest, resp *resource.SchemaResponse) {
	resp.Schema = schema.Schema{
		Description: "A person in a group. People come from SSO, SCIM or Active Directory; look them up with the netloom_user data source. Import as <user_id>/<group_id>.",
		Attributes: map[string]schema.Attribute{
			"id":       schema.StringAttribute{Computed: true, PlanModifiers: keepID},
			"user_id":  schema.Int64Attribute{Required: true, PlanModifiers: replaceInt},
			"group_id": schema.Int64Attribute{Required: true, PlanModifiers: replaceInt},
		},
	}
}

func (r *userGroupResource) Configure(_ context.Context, req resource.ConfigureRequest, resp *resource.ConfigureResponse) {
	r.c = clientFrom(req.ProviderData, &resp.Diagnostics)
}

func (r *userGroupResource) Create(ctx context.Context, req resource.CreateRequest, resp *resource.CreateResponse) {
	var plan userGroupModel
	resp.Diagnostics.Append(req.Plan.Get(ctx, &plan)...)
	if resp.Diagnostics.HasError() {
		return
	}
	if err := applied(r.c.AddUserGroup(ctx, plan.UserID.ValueInt64(), plan.GroupID.ValueInt64()), &resp.Diagnostics); err != nil {
		resp.Diagnostics.AddError("No se pudo agregar la persona al grupo", err.Error())
		return
	}
	plan.ID = pairString(plan.UserID.ValueInt64(), plan.GroupID.ValueInt64())
	resp.Diagnostics.Append(resp.State.Set(ctx, plan)...)
}

func (r *userGroupResource) Read(ctx context.Context, req resource.ReadRequest, resp *resource.ReadResponse) {
	var state userGroupModel
	resp.Diagnostics.Append(req.State.Get(ctx, &state)...)
	if resp.Diagnostics.HasError() {
		return
	}
	u, g, err := parsePair(state.ID.ValueString())
	if err != nil {
		resp.Diagnostics.AddError("ID inválido", err.Error())
		return
	}
	ok, err := r.c.HasUserGroup(ctx, u, g)
	if client.IsNotFound(err) || (err == nil && !ok) {
		resp.State.RemoveResource(ctx)
		return
	}
	if err != nil {
		resp.Diagnostics.AddError("No se pudo leer los grupos de la persona", err.Error())
		return
	}
	state.UserID, state.GroupID = types.Int64Value(u), types.Int64Value(g)
	resp.Diagnostics.Append(resp.State.Set(ctx, state)...)
}

func (r *userGroupResource) Update(ctx context.Context, req resource.UpdateRequest, resp *resource.UpdateResponse) {
	resp.Diagnostics.AddError("Cambio no soportado", "todo cambio reemplaza la pertenencia")
}

func (r *userGroupResource) Delete(ctx context.Context, req resource.DeleteRequest, resp *resource.DeleteResponse) {
	var state userGroupModel
	resp.Diagnostics.Append(req.State.Get(ctx, &state)...)
	if resp.Diagnostics.HasError() {
		return
	}
	u, g, _ := parsePair(state.ID.ValueString())
	if err := applied(r.c.RemoveUserGroup(ctx, u, g), &resp.Diagnostics); err != nil && !client.IsNotFound(err) {
		resp.Diagnostics.AddError("No se pudo sacar la persona del grupo", err.Error())
	}
}

func (r *userGroupResource) ImportState(ctx context.Context, req resource.ImportStateRequest, resp *resource.ImportStateResponse) {
	if _, _, err := parsePair(req.ID); err != nil {
		resp.Diagnostics.AddError("ID inválido", err.Error())
		return
	}
	resp.Diagnostics.Append(resp.State.SetAttribute(ctx, path.Root("id"), req.ID)...)
}
