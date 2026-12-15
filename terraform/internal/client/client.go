// Package client talks to the NetLoom dashboard API with a personal API token (docs/CLI.md).
package client

import (
	"bytes"
	"context"
	"crypto/sha256"
	"crypto/tls"
	"crypto/x509"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net/http"
	"net/url"
	"strings"
	"time"
)

// Config is the provider's connection settings.
type Config struct {
	URL          string
	Token        string
	CertSHA256   string // pins the server certificate (self-signed), like netloomctl
	Insecure     bool
	Organization string // superadmins on a multitenant server: X-Netloom-Org
	UserAgent    string
}

// Client is safe for concurrent use.
type Client struct {
	base  string
	token string
	org   string
	ua    string
	http  *http.Client
}

// APIError is a non-2xx answer.
type APIError struct {
	Status int
	Detail string
}

func (e *APIError) Error() string {
	return fmt.Sprintf("NetLoom respondió %d: %s", e.Status, e.Detail)
}

// ApplyPending: the server saved the change but could not apply it to WireGuard yet (503
// {"saved": true}); it retries on its own. The object returned with it is the saved one.
type ApplyPending struct{ Detail string }

func (e *ApplyPending) Error() string { return e.Detail }

// IsApplyPending reports a change that was saved but not yet applied.
func IsApplyPending(err error) bool {
	var e *ApplyPending
	return errors.As(err, &e)
}

// IsNotFound reports a 404 (or an object the API lists as gone).
func IsNotFound(err error) bool {
	var e *APIError
	return errors.As(err, &e) && e.Status == http.StatusNotFound
}

func notFound(what string) error {
	return &APIError{Status: http.StatusNotFound, Detail: what + " no encontrado"}
}

// New validates the settings and builds the HTTP client.
func New(cfg Config) (*Client, error) {
	base := strings.TrimRight(strings.TrimSpace(cfg.URL), "/")
	if base == "" {
		return nil, errors.New("falta la URL de NetLoom (url o NETLOOM_URL)")
	}
	u, err := url.Parse(base)
	if err != nil || (u.Scheme != "https" && u.Scheme != "http") || u.Host == "" {
		return nil, fmt.Errorf("URL de NetLoom inválida: %q", cfg.URL)
	}
	if strings.TrimSpace(cfg.Token) == "" {
		return nil, errors.New("falta el token de API (token o NETLOOM_TOKEN)")
	}
	tlsCfg := &tls.Config{MinVersion: tls.VersionTLS12}
	if pin := strings.ToLower(strings.NewReplacer(":", "", " ", "").Replace(cfg.CertSHA256)); pin != "" {
		want, err := hex.DecodeString(pin)
		if err != nil || len(want) != sha256.Size {
			return nil, errors.New("cert_sha256 inválida: 64 dígitos hexadecimales (los dos puntos se aceptan)")
		}
		// The pin replaces CA validation: the certificate must be exactly this one.
		tlsCfg.InsecureSkipVerify = true //nolint:gosec // verified below by fingerprint
		tlsCfg.VerifyPeerCertificate = func(raw [][]byte, _ [][]*x509.Certificate) error {
			if len(raw) == 0 {
				return errors.New("el servidor no presentó certificado")
			}
			got := sha256.Sum256(raw[0])
			if !bytes.Equal(got[:], want) {
				return errors.New("la huella SHA-256 del certificado no coincide con cert_sha256")
			}
			return nil
		}
	} else if cfg.Insecure {
		tlsCfg.InsecureSkipVerify = true //nolint:gosec // explicit opt-in, for tests
	}
	ua := cfg.UserAgent
	if ua == "" {
		ua = "terraform-provider-netloom"
	}
	return &Client{
		base:  base,
		token: strings.TrimSpace(cfg.Token),
		org:   strings.TrimSpace(cfg.Organization),
		ua:    ua,
		http: &http.Client{
			Timeout:   60 * time.Second,
			Transport: &http.Transport{TLSClientConfig: tlsCfg, Proxy: http.ProxyFromEnvironment},
			// A redirect would carry the token elsewhere.
			CheckRedirect: func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse },
		},
	}, nil
}

func (c *Client) do(ctx context.Context, method, path string, in, out any) error {
	var body io.Reader
	if in != nil {
		b, err := json.Marshal(in)
		if err != nil {
			return err
		}
		body = bytes.NewReader(b)
	}
	req, err := http.NewRequestWithContext(ctx, method, c.base+path, body)
	if err != nil {
		return err
	}
	req.Header.Set("Authorization", "Bearer "+c.token)
	req.Header.Set("Accept", "application/json")
	req.Header.Set("User-Agent", c.ua)
	if in != nil {
		req.Header.Set("Content-Type", "application/json")
	}
	if c.org != "" {
		req.Header.Set("X-Netloom-Org", c.org)
	}
	resp, err := c.http.Do(req)
	if err != nil {
		if strings.Contains(err.Error(), "huella") || strings.Contains(err.Error(), "certificate") {
			return fmt.Errorf("TLS con %s: %w", c.base, err)
		}
		return fmt.Errorf("no se pudo conectar con %s: %w", c.base, err)
	}
	defer resp.Body.Close()
	data, _ := io.ReadAll(io.LimitReader(resp.Body, 8<<20))
	if resp.StatusCode == http.StatusServiceUnavailable {
		var p struct {
			Saved bool `json:"saved"`
		}
		if json.Unmarshal(data, &p) == nil && p.Saved {
			return &ApplyPending{Detail: detail(data)}
		}
	}
	if resp.StatusCode < 200 || resp.StatusCode > 299 {
		return &APIError{Status: resp.StatusCode, Detail: detail(data)}
	}
	if out == nil || len(data) == 0 {
		return nil
	}
	if err := json.Unmarshal(data, out); err != nil {
		return fmt.Errorf("respuesta inesperada de %s %s: %w", method, path, err)
	}
	return nil
}

// detail reads FastAPI's {"detail": "..."} or its 422 list.
func detail(data []byte) string {
	var v struct {
		Detail json.RawMessage `json:"detail"`
	}
	if json.Unmarshal(data, &v) != nil || len(v.Detail) == 0 {
		s := strings.TrimSpace(string(data))
		if len(s) > 300 {
			s = s[:300]
		}
		return s
	}
	var text string
	if json.Unmarshal(v.Detail, &text) == nil {
		return text
	}
	var items []struct {
		Loc []any  `json:"loc"`
		Msg string `json:"msg"`
	}
	if json.Unmarshal(v.Detail, &items) == nil && len(items) > 0 {
		parts := make([]string, 0, len(items))
		for _, it := range items {
			msg := strings.TrimPrefix(it.Msg, "Value error, ")
			if n := len(it.Loc); n > 0 {
				if field, ok := it.Loc[n-1].(string); ok && field != "body" {
					msg = field + ": " + msg
				}
			}
			parts = append(parts, msg)
		}
		return strings.Join(parts, "; ")
	}
	return string(v.Detail)
}

// ---- networks ---------------------------------------------------------------------------------

type Network struct {
	ID               int64   `json:"id"`
	Name             string  `json:"name"`
	Subnet           string  `json:"subnet"`
	Description      *string `json:"description"`
	NetworkType      string  `json:"network_type"`
	IsDefault        bool    `json:"is_default"`
	Remediation      bool    `json:"remediation"`
	NATEnabled       bool    `json:"nat_enabled"`
	PeerID           *int64  `json:"peer_id"`
	GatewayIP        *string `json:"gateway_ip"`
	BackupPeerID     *int64  `json:"backup_peer_id"`
	FailoverFromPeer *int64  `json:"failover_from_peer_id"`
	OrgID            int64   `json:"org_id"`
}

// GatewayPeerID is the primary gateway site: during a failover the API reports the backup in
// use as peer_id and the primary as failover_from_peer_id.
func (n *Network) GatewayPeerID() *int64 {
	if n.FailoverFromPeer != nil {
		return n.FailoverFromPeer
	}
	return n.PeerID
}

type NetworkInput struct {
	Name         string  `json:"name"`
	Subnet       string  `json:"subnet,omitempty"`
	Description  *string `json:"description"`
	NetworkType  string  `json:"network_type"`
	Remediation  bool    `json:"remediation"`
	NATEnabled   bool    `json:"nat_enabled"`
	PeerID       *int64  `json:"peer_id"`
	GatewayIP    *string `json:"gateway_ip"`
	BackupPeerID *int64  `json:"backup_peer_id,omitempty"`
}

func (c *Client) CreateNetwork(ctx context.Context, in NetworkInput) (*Network, error) {
	var n Network
	backup := in.BackupPeerID
	in.BackupPeerID = nil // not part of the create body
	created := &n
	err := c.do(ctx, http.MethodPost, "/api/networks", in, &n)
	if IsApplyPending(err) {
		if created, err = c.findNetwork(ctx, in.Subnet, err); created == nil {
			return nil, err
		}
	} else if err != nil {
		return nil, err
	}
	if backup != nil {
		updated, uerr := c.UpdateNetwork(ctx, created.ID, map[string]any{"backup_peer_id": *backup})
		if updated == nil {
			return created, uerr
		}
		if uerr != nil {
			err = uerr
		}
		created = updated
	}
	return created, err
}

// findNetwork recovers a network saved without an answer body (the subnet is unique).
func (c *Client) findNetwork(ctx context.Context, subnet string, pending error) (*Network, error) {
	all, err := c.ListNetworks(ctx)
	if err != nil {
		return nil, fmt.Errorf("%v; y no se pudo releer la red: %w", pending, err)
	}
	for i := range all {
		if all[i].Subnet == subnet {
			return &all[i], pending
		}
	}
	return nil, fmt.Errorf("%v; la red guardada no aparece en la lista", pending)
}

func (c *Client) GetNetwork(ctx context.Context, id int64) (*Network, error) {
	var n Network
	return &n, c.do(ctx, http.MethodGet, fmt.Sprintf("/api/networks/%d", id), nil, &n)
}

func (c *Client) ListNetworks(ctx context.Context) ([]Network, error) {
	var out []Network
	return out, c.do(ctx, http.MethodGet, "/api/networks", nil, &out)
}

// UpdateNetwork sends only the given fields (PATCH).
func (c *Client) UpdateNetwork(ctx context.Context, id int64, fields map[string]any) (*Network, error) {
	var n Network
	err := c.do(ctx, http.MethodPatch, fmt.Sprintf("/api/networks/%d", id), fields, &n)
	if IsApplyPending(err) {
		return reread(c.GetNetwork(ctx, id))(err)
	}
	if err != nil {
		return nil, err
	}
	return &n, nil
}

// reread finishes a saved-but-pending change with a fresh read of the object.
func reread[T any](obj *T, rerr error) func(pending error) (*T, error) {
	return func(pending error) (*T, error) {
		if rerr != nil {
			return nil, fmt.Errorf("%v; y no se pudo releer: %w", pending, rerr)
		}
		return obj, pending
	}
}

func (c *Client) DeleteNetwork(ctx context.Context, id int64) error {
	return c.do(ctx, http.MethodDelete, fmt.Sprintf("/api/networks/%d", id), nil, nil)
}

// ---- groups -----------------------------------------------------------------------------------

type Group struct {
	ID          int64   `json:"id"`
	Name        string  `json:"name"`
	Description *string `json:"description"`
	OrgID       int64   `json:"org_id"`
}

type GroupInput struct {
	Name        string  `json:"name"`
	Description *string `json:"description"`
}

func (c *Client) CreateGroup(ctx context.Context, in GroupInput) (*Group, error) {
	var g Group
	err := c.do(ctx, http.MethodPost, "/api/groups", in, &g)
	if IsApplyPending(err) {
		all, lerr := c.ListGroups(ctx)
		if lerr != nil {
			return nil, fmt.Errorf("%v; y no se pudo releer el grupo: %w", err, lerr)
		}
		var found *Group
		for i := range all {
			if all[i].Name == in.Name && (found == nil || all[i].ID > found.ID) {
				found = &all[i]
			}
		}
		if found == nil {
			return nil, fmt.Errorf("%v; el grupo guardado no aparece en la lista", err)
		}
		return found, err
	}
	if err != nil {
		return nil, err
	}
	return &g, nil
}

func (c *Client) GetGroup(ctx context.Context, id int64) (*Group, error) {
	var g Group
	return &g, c.do(ctx, http.MethodGet, fmt.Sprintf("/api/groups/%d", id), nil, &g)
}

func (c *Client) ListGroups(ctx context.Context) ([]Group, error) {
	var out []Group
	return out, c.do(ctx, http.MethodGet, "/api/groups", nil, &out)
}

func (c *Client) UpdateGroup(ctx context.Context, id int64, in GroupInput) (*Group, error) {
	var g Group
	err := c.do(ctx, http.MethodPatch, fmt.Sprintf("/api/groups/%d", id), in, &g)
	if IsApplyPending(err) {
		return reread(c.GetGroup(ctx, id))(err)
	}
	if err != nil {
		return nil, err
	}
	return &g, nil
}

func (c *Client) DeleteGroup(ctx context.Context, id int64) error {
	return c.do(ctx, http.MethodDelete, fmt.Sprintf("/api/groups/%d", id), nil, nil)
}

// ---- group → network access -------------------------------------------------------------------

type GroupNetwork struct {
	ID        int64  `json:"id"`
	NetworkID int64  `json:"network_id"`
	Action    string `json:"action"`
}

func (c *Client) AssignGroupNetwork(ctx context.Context, groupID, networkID int64, action string) (*GroupNetwork, error) {
	var a GroupNetwork
	body := map[string]any{"network_id": networkID, "action": action}
	err := c.do(ctx, http.MethodPost, fmt.Sprintf("/api/groups/%d/networks", groupID), body, &a)
	if IsApplyPending(err) {
		return reread(c.GetGroupNetwork(ctx, groupID, networkID))(err)
	}
	if err != nil {
		return nil, err
	}
	return &a, nil
}

func (c *Client) GetGroupNetwork(ctx context.Context, groupID, networkID int64) (*GroupNetwork, error) {
	var out []GroupNetwork
	if err := c.do(ctx, http.MethodGet, fmt.Sprintf("/api/groups/%d/networks", groupID), nil, &out); err != nil {
		return nil, err
	}
	for i := range out {
		if out[i].NetworkID == networkID {
			return &out[i], nil
		}
	}
	return nil, notFound("acceso del grupo a la red")
}

func (c *Client) RemoveGroupNetwork(ctx context.Context, groupID, networkID int64) error {
	return c.do(ctx, http.MethodDelete, fmt.Sprintf("/api/groups/%d/networks/%d", groupID, networkID), nil, nil)
}

// ---- firewall policies ------------------------------------------------------------------------

type Policy struct {
	ID            int64  `json:"id"`
	SourceGroupID int64  `json:"source_group_id"`
	DestGroupID   *int64 `json:"dest_group_id"`
	DestIPGroupID *int64 `json:"dest_ip_group_id"`
	Direction     string `json:"direction"`
	Action        string `json:"action"`
	Enabled       bool   `json:"enabled"`
}

type PolicyInput struct {
	SourceGroupID int64  `json:"source_group_id"`
	DestGroupID   *int64 `json:"dest_group_id"`
	DestIPGroupID *int64 `json:"dest_ip_group_id"`
	Direction     string `json:"direction"`
	Action        string `json:"action"`
	Enabled       bool   `json:"enabled"`
}

func (c *Client) CreatePolicy(ctx context.Context, in PolicyInput) (*Policy, error) {
	var p Policy
	err := c.do(ctx, http.MethodPost, "/api/policies", in, &p)
	if IsApplyPending(err) {
		all, lerr := c.ListPolicies(ctx)
		if lerr != nil {
			return nil, fmt.Errorf("%v; y no se pudo releer la política: %w", err, lerr)
		}
		var found *Policy
		for i := range all {
			q := &all[i]
			if q.SourceGroupID == in.SourceGroupID && sameID(q.DestGroupID, in.DestGroupID) &&
				sameID(q.DestIPGroupID, in.DestIPGroupID) && q.Action == in.Action && q.Direction == in.Direction &&
				(found == nil || q.ID > found.ID) {
				found = q
			}
		}
		if found == nil {
			return nil, fmt.Errorf("%v; la política guardada no aparece en la lista", err)
		}
		return found, err
	}
	if err != nil {
		return nil, err
	}
	return &p, nil
}

func sameID(a, b *int64) bool {
	if a == nil || b == nil {
		return a == nil && b == nil
	}
	return *a == *b
}

func (c *Client) ListPolicies(ctx context.Context) ([]Policy, error) {
	var out []Policy
	return out, c.do(ctx, http.MethodGet, "/api/policies", nil, &out)
}

// GetPolicy finds the policy in the list (the API has no GET by id).
func (c *Client) GetPolicy(ctx context.Context, id int64) (*Policy, error) {
	out, err := c.ListPolicies(ctx)
	if err != nil {
		return nil, err
	}
	for i := range out {
		if out[i].ID == id {
			return &out[i], nil
		}
	}
	return nil, notFound("política")
}

func (c *Client) UpdatePolicy(ctx context.Context, id int64, direction, action string, enabled bool) (*Policy, error) {
	var p Policy
	body := map[string]any{"direction": direction, "action": action, "enabled": enabled}
	err := c.do(ctx, http.MethodPatch, fmt.Sprintf("/api/policies/%d", id), body, &p)
	if IsApplyPending(err) {
		return reread(c.GetPolicy(ctx, id))(err)
	}
	if err != nil {
		return nil, err
	}
	return &p, nil
}

func (c *Client) DeletePolicy(ctx context.Context, id int64) error {
	return c.do(ctx, http.MethodDelete, fmt.Sprintf("/api/policies/%d", id), nil, nil)
}

// ---- people -----------------------------------------------------------------------------------

type User struct {
	ID       int64   `json:"id"`
	Username string  `json:"username"`
	Email    *string `json:"email"`
	IsActive bool    `json:"is_active"`
	IsAdmin  bool    `json:"is_admin"`
}

func (c *Client) ListUsers(ctx context.Context) ([]User, error) {
	var out []User
	return out, c.do(ctx, http.MethodGet, "/api/v1/users", nil, &out)
}

func (c *Client) AddUserGroup(ctx context.Context, userID, groupID int64) error {
	body := map[string]any{"group_ids": []int64{groupID}}
	return c.do(ctx, http.MethodPost, fmt.Sprintf("/api/v1/users/%d/groups", userID), body, nil)
}

func (c *Client) HasUserGroup(ctx context.Context, userID, groupID int64) (bool, error) {
	var out []Group
	if err := c.do(ctx, http.MethodGet, fmt.Sprintf("/api/v1/users/%d/groups", userID), nil, &out); err != nil {
		return false, err
	}
	for _, g := range out {
		if g.ID == groupID {
			return true, nil
		}
	}
	return false, nil
}

func (c *Client) RemoveUserGroup(ctx context.Context, userID, groupID int64) error {
	return c.do(ctx, http.MethodDelete, fmt.Sprintf("/api/v1/users/%d/groups/%d", userID, groupID), nil, nil)
}

// ---- enrollment keys --------------------------------------------------------------------------

type EnrollmentKey struct {
	ID          int64   `json:"id"`
	Name        string  `json:"name"`
	KeyPrefix   string  `json:"key_prefix"`
	Key         string  `json:"key"` // only in the create answer
	Reusable    bool    `json:"reusable"`
	MaxUses     *int64  `json:"max_uses"`
	Uses        int64   `json:"uses"`
	GroupIDs    []int64 `json:"group_ids"`
	TunnelMode  string  `json:"tunnel_mode"`
	DeviceType  string  `json:"device_type"`
	OverlayID   *int64  `json:"overlay_id"`
	Preapproved bool    `json:"preapproved"`
	ExpiresAt   *string `json:"expires_at"`
	Status      string  `json:"status"`
}

type EnrollmentKeyInput struct {
	Name           string  `json:"name"`
	Reusable       bool    `json:"reusable"`
	MaxUses        *int64  `json:"max_uses"`
	ExpiresInHours *int64  `json:"expires_in_hours"`
	GroupIDs       []int64 `json:"group_ids"`
	TunnelMode     string  `json:"tunnel_mode"`
	DeviceType     string  `json:"device_type"`
	OverlayID      *int64  `json:"overlay_id"`
	Preapproved    bool    `json:"preapproved"`
}

func (c *Client) CreateEnrollmentKey(ctx context.Context, in EnrollmentKeyInput) (*EnrollmentKey, error) {
	if in.GroupIDs == nil {
		in.GroupIDs = []int64{}
	}
	var k EnrollmentKey
	return &k, c.do(ctx, http.MethodPost, "/api/enrollment-keys", in, &k)
}

// GetEnrollmentKey finds the key in the list; a revoked key counts as gone.
func (c *Client) GetEnrollmentKey(ctx context.Context, id int64) (*EnrollmentKey, error) {
	var out []EnrollmentKey
	if err := c.do(ctx, http.MethodGet, "/api/enrollment-keys", nil, &out); err != nil {
		return nil, err
	}
	for i := range out {
		if out[i].ID == id && out[i].Status != "revoked" {
			return &out[i], nil
		}
	}
	return nil, notFound("clave de alta")
}

func (c *Client) RevokeEnrollmentKey(ctx context.Context, id int64) error {
	return c.do(ctx, http.MethodDelete, fmt.Sprintf("/api/enrollment-keys/%d", id), nil, nil)
}
