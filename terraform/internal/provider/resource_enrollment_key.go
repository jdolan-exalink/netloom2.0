package provider

import (
	"context"

	"github.com/hashicorp/terraform-plugin-framework-validators/int64validator"
	"github.com/hashicorp/terraform-plugin-framework-validators/stringvalidator"
	"github.com/hashicorp/terraform-plugin-framework/attr"
	"github.com/hashicorp/terraform-plugin-framework/path"
	"github.com/hashicorp/terraform-plugin-framework/resource"
	"github.com/hashicorp/terraform-plugin-framework/resource/schema"
	"github.com/hashicorp/terraform-plugin-framework/resource/schema/booldefault"
	"github.com/hashicorp/terraform-plugin-framework/resource/schema/boolplanmodifier"
	"github.com/hashicorp/terraform-plugin-framework/resource/schema/int64default"
	"github.com/hashicorp/terraform-plugin-framework/resource/schema/int64planmodifier"
	"github.com/hashicorp/terraform-plugin-framework/resource/schema/planmodifier"
	"github.com/hashicorp/terraform-plugin-framework/resource/schema/setplanmodifier"
	"github.com/hashicorp/terraform-plugin-framework/resource/schema/stringdefault"
	"github.com/hashicorp/terraform-plugin-framework/resource/schema/stringplanmodifier"
	"github.com/hashicorp/terraform-plugin-framework/schema/validator"
	"github.com/hashicorp/terraform-plugin-framework/types"

	"github.com/jdolan-exalink/netloom2.0/terraform/internal/client"
)

type enrollmentKeyResource struct{ c *client.Client }

func newEnrollmentKeyResource() resource.Resource { return &enrollmentKeyResource{} }

type enrollmentKeyModel struct {
	ID             types.String `tfsdk:"id"`
	Name           types.String `tfsdk:"name"`
	Reusable       types.Bool   `tfsdk:"reusable"`
	MaxUses        types.Int64  `tfsdk:"max_uses"`
	ExpiresInHours types.Int64  `tfsdk:"expires_in_hours"`
	GroupIDs       types.Set    `tfsdk:"group_ids"`
	TunnelMode     types.String `tfsdk:"tunnel_mode"`
	DeviceType     types.String `tfsdk:"device_type"`
	OverlayID      types.Int64  `tfsdk:"overlay_id"`
	Preapproved    types.Bool   `tfsdk:"preapproved"`
	Key            types.String `tfsdk:"key"`
	KeyPrefix      types.String `tfsdk:"key_prefix"`
	ExpiresAt      types.String `tfsdk:"expires_at"`
}

func (r *enrollmentKeyResource) Metadata(_ context.Context, req resource.MetadataRequest, resp *resource.MetadataResponse) {
	resp.TypeName = req.ProviderTypeName + "_enrollment_key"
}

func (r *enrollmentKeyResource) Schema(_ context.Context, _ resource.SchemaRequest, resp *resource.SchemaResponse) {
	rs := []planmodifier.String{stringplanmodifier.RequiresReplace()}
	rb := []planmodifier.Bool{boolplanmodifier.RequiresReplace()}
	resp.Schema = schema.Schema{
		Description: "An enrollment key for servers and routers (netloom-agent, cloud-init). Keys cannot be edited: any change creates a new key and revokes the old one. The key itself is only known when created; an imported key has no `key`.",
		Attributes: map[string]schema.Attribute{
			"id": schema.StringAttribute{Computed: true, PlanModifiers: keepID},
			"name": schema.StringAttribute{Required: true, PlanModifiers: rs, Validators: []validator.String{
				stringvalidator.LengthBetween(1, 80), stringvalidator.RegexMatches(trimmed, "sin espacios al principio ni al final")}},
			"reusable": schema.BoolAttribute{Optional: true, Computed: true, Default: booldefault.StaticBool(false), PlanModifiers: rb,
				Description: "Usable by more than one machine (autoscaling groups)."},
			"max_uses": schema.Int64Attribute{Optional: true, Computed: true,
				PlanModifiers: []planmodifier.Int64{int64planmodifier.UseStateForUnknown(), int64planmodifier.RequiresReplace()},
				Validators:    []validator.Int64{int64validator.Between(1, 10000)},
				Description:   "Machines that can use it. A key that is not reusable is always 1; empty on a reusable key = no limit."},
			"expires_in_hours": schema.Int64Attribute{Optional: true, Computed: true, Default: int64default.StaticInt64(24), PlanModifiers: replaceInt,
				Validators:  []validator.Int64{int64validator.Between(0, 24*365)},
				Description: "Hours until it expires; 0 = never. Default 24."},
			"group_ids": schema.SetAttribute{ElementType: types.Int64Type, Optional: true,
				PlanModifiers: []planmodifier.Set{setplanmodifier.RequiresReplace()},
				Description:   "Groups the enrolled machines join."},
			"tunnel_mode": schema.StringAttribute{Optional: true, Computed: true, Default: stringdefault.StaticString("split"), PlanModifiers: rs,
				Validators: []validator.String{stringvalidator.OneOf("split", "full")}},
			"device_type": schema.StringAttribute{Optional: true, Computed: true, Default: stringdefault.StaticString("server"), PlanModifiers: rs,
				Validators: []validator.String{stringvalidator.OneOf("server", "laptop", "router")}},
			"overlay_id": schema.Int64Attribute{Optional: true, PlanModifiers: replaceInt, Description: "VPN network to join; empty = the default one."},
			"preapproved": schema.BoolAttribute{Optional: true, Computed: true, Default: booldefault.StaticBool(true), PlanModifiers: rb,
				Description: "Machines joining with it skip device approval."},
			"key":        schema.StringAttribute{Computed: true, Sensitive: true, PlanModifiers: keepID, Description: "The key (nle_...). Only known at creation."},
			"key_prefix": schema.StringAttribute{Computed: true, PlanModifiers: keepID},
			"expires_at": schema.StringAttribute{Computed: true, PlanModifiers: keepID},
		},
	}
}

// ValidateConfig: the API forces max_uses = 1 on a key that is not reusable.
func (r *enrollmentKeyResource) ValidateConfig(ctx context.Context, req resource.ValidateConfigRequest, resp *resource.ValidateConfigResponse) {
	var m enrollmentKeyModel
	resp.Diagnostics.Append(req.Config.Get(ctx, &m)...)
	if resp.Diagnostics.HasError() || m.Reusable.IsUnknown() || m.MaxUses.IsNull() || m.MaxUses.IsUnknown() {
		return
	}
	if !m.Reusable.ValueBool() && m.MaxUses.ValueInt64() != 1 {
		resp.Diagnostics.AddAttributeError(path.Root("max_uses"), "max_uses inválido",
			"una clave que no es reutilizable sirve para un solo equipo: poné reusable = true o sacá max_uses")
	}
}

func (r *enrollmentKeyResource) Configure(_ context.Context, req resource.ConfigureRequest, resp *resource.ConfigureResponse) {
	r.c = clientFrom(req.ProviderData, &resp.Diagnostics)
}

func (m *enrollmentKeyModel) fill(k *client.EnrollmentKey) {
	m.ID = idString(k.ID)
	m.Name = types.StringValue(k.Name)
	m.Reusable = types.BoolValue(k.Reusable)
	m.MaxUses = fromInt64Ptr(k.MaxUses)
	m.TunnelMode = types.StringValue(k.TunnelMode)
	m.DeviceType = types.StringValue(k.DeviceType)
	m.OverlayID = fromInt64Ptr(k.OverlayID)
	m.Preapproved = types.BoolValue(k.Preapproved)
	m.KeyPrefix = types.StringValue(k.KeyPrefix)
	m.ExpiresAt = fromStrPtr(k.ExpiresAt)
	if len(k.GroupIDs) > 0 || !m.GroupIDs.IsNull() {
		elems := make([]attr.Value, 0, len(k.GroupIDs))
		for _, g := range k.GroupIDs {
			elems = append(elems, types.Int64Value(g))
		}
		m.GroupIDs = types.SetValueMust(types.Int64Type, elems)
	}
	if k.Key != "" {
		m.Key = types.StringValue(k.Key)
	} else if m.Key.IsUnknown() {
		m.Key = types.StringNull()
	}
}

func (r *enrollmentKeyResource) Create(ctx context.Context, req resource.CreateRequest, resp *resource.CreateResponse) {
	var plan enrollmentKeyModel
	resp.Diagnostics.Append(req.Plan.Get(ctx, &plan)...)
	if resp.Diagnostics.HasError() {
		return
	}
	var groups []int64
	if !plan.GroupIDs.IsNull() && !plan.GroupIDs.IsUnknown() {
		resp.Diagnostics.Append(plan.GroupIDs.ElementsAs(ctx, &groups, false)...)
		if resp.Diagnostics.HasError() {
			return
		}
	}
	var expires *int64
	if h := plan.ExpiresInHours.ValueInt64(); h > 0 {
		expires = &h
	}
	k, err := r.c.CreateEnrollmentKey(ctx, client.EnrollmentKeyInput{
		Name: plan.Name.ValueString(), Reusable: plan.Reusable.ValueBool(), MaxUses: int64Ptr(plan.MaxUses),
		ExpiresInHours: expires, GroupIDs: groups, TunnelMode: plan.TunnelMode.ValueString(),
		DeviceType: plan.DeviceType.ValueString(), OverlayID: int64Ptr(plan.OverlayID), Preapproved: plan.Preapproved.ValueBool(),
	})
	err = applied(err, &resp.Diagnostics)
	if err != nil {
		resp.Diagnostics.AddError("No se pudo crear la clave de alta", err.Error())
		return
	}
	plan.fill(k)
	resp.Diagnostics.Append(resp.State.Set(ctx, plan)...)
}

func (r *enrollmentKeyResource) Read(ctx context.Context, req resource.ReadRequest, resp *resource.ReadResponse) {
	var state enrollmentKeyModel
	resp.Diagnostics.Append(req.State.Get(ctx, &state)...)
	if resp.Diagnostics.HasError() {
		return
	}
	id, err := parseID(state.ID.ValueString())
	if err != nil {
		resp.Diagnostics.AddError("ID inválido", err.Error())
		return
	}
	k, err := r.c.GetEnrollmentKey(ctx, id)
	if client.IsNotFound(err) {
		resp.State.RemoveResource(ctx)
		return
	}
	if err != nil {
		resp.Diagnostics.AddError("No se pudo leer la clave de alta", err.Error())
		return
	}
	state.fill(k)
	if state.ExpiresInHours.IsNull() {
		// Imported: the lifetime it was created with, from its dates.
		state.ExpiresInHours = types.Int64Value(k.LifetimeHours())
	}
	resp.Diagnostics.Append(resp.State.Set(ctx, state)...)
}

func (r *enrollmentKeyResource) Update(ctx context.Context, req resource.UpdateRequest, resp *resource.UpdateResponse) {
	resp.Diagnostics.AddError("Cambio no soportado", "las claves de alta no se editan: todo cambio crea una nueva")
}

func (r *enrollmentKeyResource) Delete(ctx context.Context, req resource.DeleteRequest, resp *resource.DeleteResponse) {
	var state enrollmentKeyModel
	resp.Diagnostics.Append(req.State.Get(ctx, &state)...)
	if resp.Diagnostics.HasError() {
		return
	}
	id, _ := parseID(state.ID.ValueString())
	if err := applied(r.c.RevokeEnrollmentKey(ctx, id), &resp.Diagnostics); err != nil && !client.IsNotFound(err) {
		resp.Diagnostics.AddError("No se pudo revocar la clave de alta", err.Error())
	}
}

func (r *enrollmentKeyResource) ImportState(ctx context.Context, req resource.ImportStateRequest, resp *resource.ImportStateResponse) {
	if _, err := parseID(req.ID); err != nil {
		resp.Diagnostics.AddError("ID inválido", err.Error())
		return
	}
	resp.Diagnostics.Append(resp.State.SetAttribute(ctx, path.Root("id"), req.ID)...)
}
