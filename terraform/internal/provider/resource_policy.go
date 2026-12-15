package provider

import (
	"context"

	"github.com/hashicorp/terraform-plugin-framework-validators/int64validator"
	"github.com/hashicorp/terraform-plugin-framework-validators/stringvalidator"
	"github.com/hashicorp/terraform-plugin-framework/path"
	"github.com/hashicorp/terraform-plugin-framework/resource"
	"github.com/hashicorp/terraform-plugin-framework/resource/schema"
	"github.com/hashicorp/terraform-plugin-framework/resource/schema/booldefault"
	"github.com/hashicorp/terraform-plugin-framework/resource/schema/stringdefault"
	"github.com/hashicorp/terraform-plugin-framework/schema/validator"
	"github.com/hashicorp/terraform-plugin-framework/types"

	"github.com/jdolan-exalink/netloom2.0/terraform/internal/client"
)

type policyResource struct{ c *client.Client }

func newPolicyResource() resource.Resource { return &policyResource{} }

type policyModel struct {
	ID            types.String `tfsdk:"id"`
	SourceGroupID types.Int64  `tfsdk:"source_group_id"`
	DestGroupID   types.Int64  `tfsdk:"dest_group_id"`
	DestIPGroupID types.Int64  `tfsdk:"dest_ip_group_id"`
	Direction     types.String `tfsdk:"direction"`
	Action        types.String `tfsdk:"action"`
	Enabled       types.Bool   `tfsdk:"enabled"`
}

func (r *policyResource) Metadata(_ context.Context, req resource.MetadataRequest, resp *resource.MetadataResponse) {
	resp.TypeName = req.ProviderTypeName + "_policy"
}

func (r *policyResource) Schema(_ context.Context, _ resource.SchemaRequest, resp *resource.SchemaResponse) {
	dest := path.Expressions{path.MatchRoot("dest_group_id"), path.MatchRoot("dest_ip_group_id")}
	resp.Schema = schema.Schema{
		Description: "A firewall policy between groups: source group → destination group or IP group. Changing source or destination creates a new policy.",
		Attributes: map[string]schema.Attribute{
			"id":              schema.StringAttribute{Computed: true, PlanModifiers: keepID},
			"source_group_id": schema.Int64Attribute{Required: true, PlanModifiers: replaceInt},
			"dest_group_id": schema.Int64Attribute{Optional: true, PlanModifiers: replaceInt,
				Validators: []validator.Int64{int64validator.ExactlyOneOf(dest...)}},
			"dest_ip_group_id": schema.Int64Attribute{Optional: true, PlanModifiers: replaceInt},
			"direction": schema.StringAttribute{Optional: true, Computed: true, Default: stringdefault.StaticString("both"),
				Validators: []validator.String{stringvalidator.OneOf("outbound", "inbound", "both")}},
			"action": schema.StringAttribute{Optional: true, Computed: true, Default: stringdefault.StaticString("allow"),
				Validators: []validator.String{stringvalidator.OneOf("allow", "deny")}},
			"enabled": schema.BoolAttribute{Optional: true, Computed: true, Default: booldefault.StaticBool(true)},
		},
	}
}

func (r *policyResource) Configure(_ context.Context, req resource.ConfigureRequest, resp *resource.ConfigureResponse) {
	r.c = clientFrom(req.ProviderData, &resp.Diagnostics)
}

func (m *policyModel) fill(p *client.Policy) {
	m.ID = idString(p.ID)
	m.SourceGroupID = types.Int64Value(p.SourceGroupID)
	m.DestGroupID = fromInt64Ptr(p.DestGroupID)
	m.DestIPGroupID = fromInt64Ptr(p.DestIPGroupID)
	m.Direction = types.StringValue(p.Direction)
	m.Action = types.StringValue(p.Action)
	m.Enabled = types.BoolValue(p.Enabled)
}

func (r *policyResource) Create(ctx context.Context, req resource.CreateRequest, resp *resource.CreateResponse) {
	var plan policyModel
	resp.Diagnostics.Append(req.Plan.Get(ctx, &plan)...)
	if resp.Diagnostics.HasError() {
		return
	}
	p, err := r.c.CreatePolicy(ctx, client.PolicyInput{
		SourceGroupID: plan.SourceGroupID.ValueInt64(), DestGroupID: int64Ptr(plan.DestGroupID),
		DestIPGroupID: int64Ptr(plan.DestIPGroupID), Direction: plan.Direction.ValueString(),
		Action: plan.Action.ValueString(), Enabled: plan.Enabled.ValueBool(),
	})
	err = applied(err, &resp.Diagnostics)
	if err != nil {
		resp.Diagnostics.AddError("No se pudo crear la política", err.Error())
		return
	}
	plan.fill(p)
	resp.Diagnostics.Append(resp.State.Set(ctx, plan)...)
}

func (r *policyResource) Read(ctx context.Context, req resource.ReadRequest, resp *resource.ReadResponse) {
	var state policyModel
	resp.Diagnostics.Append(req.State.Get(ctx, &state)...)
	if resp.Diagnostics.HasError() {
		return
	}
	id, err := parseID(state.ID.ValueString())
	if err != nil {
		resp.Diagnostics.AddError("ID inválido", err.Error())
		return
	}
	p, err := r.c.GetPolicy(ctx, id)
	if client.IsNotFound(err) {
		resp.State.RemoveResource(ctx)
		return
	}
	if err != nil {
		resp.Diagnostics.AddError("No se pudo leer la política", err.Error())
		return
	}
	state.fill(p)
	resp.Diagnostics.Append(resp.State.Set(ctx, state)...)
}

func (r *policyResource) Update(ctx context.Context, req resource.UpdateRequest, resp *resource.UpdateResponse) {
	var plan, state policyModel
	resp.Diagnostics.Append(req.Plan.Get(ctx, &plan)...)
	resp.Diagnostics.Append(req.State.Get(ctx, &state)...)
	if resp.Diagnostics.HasError() {
		return
	}
	id, _ := parseID(state.ID.ValueString())
	p, err := r.c.UpdatePolicy(ctx, id, plan.Direction.ValueString(), plan.Action.ValueString(), plan.Enabled.ValueBool())
	err = applied(err, &resp.Diagnostics)
	if err != nil {
		resp.Diagnostics.AddError("No se pudo actualizar la política", err.Error())
		return
	}
	plan.fill(p)
	resp.Diagnostics.Append(resp.State.Set(ctx, plan)...)
}

func (r *policyResource) Delete(ctx context.Context, req resource.DeleteRequest, resp *resource.DeleteResponse) {
	var state policyModel
	resp.Diagnostics.Append(req.State.Get(ctx, &state)...)
	if resp.Diagnostics.HasError() {
		return
	}
	id, _ := parseID(state.ID.ValueString())
	if err := applied(r.c.DeletePolicy(ctx, id), &resp.Diagnostics); err != nil && !client.IsNotFound(err) {
		resp.Diagnostics.AddError("No se pudo borrar la política", err.Error())
	}
}

func (r *policyResource) ImportState(ctx context.Context, req resource.ImportStateRequest, resp *resource.ImportStateResponse) {
	if _, err := parseID(req.ID); err != nil {
		resp.Diagnostics.AddError("ID inválido", err.Error())
		return
	}
	resp.Diagnostics.Append(resp.State.SetAttribute(ctx, path.Root("id"), req.ID)...)
}
