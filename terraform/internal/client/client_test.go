package client

import (
	"context"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"io"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
)

type seen struct {
	method, path, auth, org, body string
}

func server(t *testing.T, status int, reply string, got *seen) *httptest.Server {
	t.Helper()
	return httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		b, _ := io.ReadAll(r.Body)
		*got = seen{r.Method, r.URL.Path, r.Header.Get("Authorization"), r.Header.Get("X-Netloom-Org"), string(b)}
		w.Header().Set("Content-Type", "application/json")
		w.WriteHeader(status)
		_, _ = io.WriteString(w, reply)
	}))
}

func TestSendsTheTokenAndTheOrganization(t *testing.T) {
	var got seen
	s := server(t, 201, `{"id": 7, "name": "Planta", "subnet": "10.10.10.0/24", "network_type": "lan", "nat_enabled": true}`, &got)
	defer s.Close()
	c, err := New(Config{URL: s.URL + "/", Token: "nlt_abc", Organization: "2"})
	if err != nil {
		t.Fatal(err)
	}
	n, err := c.CreateNetwork(context.Background(), NetworkInput{Name: "Planta", Subnet: "10.10.10.0/24", NetworkType: "lan", NATEnabled: true})
	if err != nil {
		t.Fatal(err)
	}
	if n.ID != 7 || got.method != "POST" || got.path != "/api/networks" || got.auth != "Bearer nlt_abc" || got.org != "2" {
		t.Fatalf("got %+v / %+v", n, got)
	}
	var body map[string]any
	_ = json.Unmarshal([]byte(got.body), &body)
	if body["subnet"] != "10.10.10.0/24" || body["nat_enabled"] != true {
		t.Fatalf("body %s", got.body)
	}
}

func TestErrorsCarryTheServerDetail(t *testing.T) {
	var got seen
	s := server(t, 409, `{"detail": "La subred se superpone con Ventas"}`, &got)
	defer s.Close()
	c, _ := New(Config{URL: s.URL, Token: "t"})
	_, err := c.CreateGroup(context.Background(), GroupInput{Name: "x"})
	if err == nil || !strings.Contains(err.Error(), "La subred se superpone con Ventas") || !strings.Contains(err.Error(), "409") {
		t.Fatalf("err %v", err)
	}
	if IsNotFound(err) {
		t.Fatal("409 is not 404")
	}
}

func TestValidationErrorsAreReadable(t *testing.T) {
	var got seen
	s := server(t, 422, `{"detail": [{"loc": ["body", "subnet"], "msg": "Value error, subred inválida"}]}`, &got)
	defer s.Close()
	c, _ := New(Config{URL: s.URL, Token: "t"})
	_, err := c.CreateNetwork(context.Background(), NetworkInput{Name: "x", Subnet: "x"})
	if err == nil || !strings.Contains(err.Error(), "subnet: subred inválida") {
		t.Fatalf("err %v", err)
	}
}

func TestNotFound(t *testing.T) {
	var got seen
	s := server(t, 404, `{"detail": "Network not found"}`, &got)
	defer s.Close()
	c, _ := New(Config{URL: s.URL, Token: "t"})
	_, err := c.GetNetwork(context.Background(), 9)
	if !IsNotFound(err) {
		t.Fatalf("err %v", err)
	}
}

func TestRequiresURLAndToken(t *testing.T) {
	if _, err := New(Config{URL: "", Token: "t"}); err == nil {
		t.Fatal("missing url")
	}
	if _, err := New(Config{URL: "https://x", Token: ""}); err == nil {
		t.Fatal("missing token")
	}
	if _, err := New(Config{URL: "ftp://x", Token: "t"}); err == nil {
		t.Fatal("bad scheme")
	}
}

func TestPinnedCertificate(t *testing.T) {
	var got seen
	s := httptest.NewTLSServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		got.path = r.URL.Path
		_, _ = io.WriteString(w, `[]`)
	}))
	defer s.Close()
	sum := sha256.Sum256(s.Certificate().Raw)
	pin := strings.ToUpper(hex.EncodeToString(sum[:]))
	// Colons and case as openssl prints them are accepted.
	var colons []string
	for i := 0; i < len(pin); i += 2 {
		colons = append(colons, pin[i:i+2])
	}
	c, err := New(Config{URL: s.URL, Token: "t", CertSHA256: strings.Join(colons, ":")})
	if err != nil {
		t.Fatal(err)
	}
	if _, err := c.ListGroups(context.Background()); err != nil {
		t.Fatalf("pinned: %v", err)
	}
	bad, _ := New(Config{URL: s.URL, Token: "t", CertSHA256: strings.Repeat("ab", 32)})
	if _, err := bad.ListGroups(context.Background()); err == nil || !strings.Contains(err.Error(), "huella") {
		t.Fatalf("wrong pin must fail: %v", err)
	}
	if _, err := New(Config{URL: s.URL, Token: "t", CertSHA256: "zz"}); err == nil {
		t.Fatal("invalid pin")
	}
}

func TestPolicyIsFoundInTheList(t *testing.T) {
	var got seen
	s := server(t, 200, `[{"id": 1, "source_group_id": 2, "direction": "both", "action": "allow", "enabled": true},
	                     {"id": 5, "source_group_id": 3, "dest_group_id": 4, "direction": "outbound", "action": "deny", "enabled": false}]`, &got)
	defer s.Close()
	c, _ := New(Config{URL: s.URL, Token: "t"})
	p, err := c.GetPolicy(context.Background(), 5)
	if err != nil || p.SourceGroupID != 3 || p.DestGroupID == nil || *p.DestGroupID != 4 || p.Enabled {
		t.Fatalf("%+v %v", p, err)
	}
	if _, err := c.GetPolicy(context.Background(), 99); !IsNotFound(err) {
		t.Fatalf("missing policy: %v", err)
	}
}

func TestNetworkDuringFailoverReportsThePrimaryGateway(t *testing.T) {
	var got seen
	s := server(t, 200, `{"id": 3, "name": "Planta", "subnet": "10.10.10.0/24", "network_type": "lan",
	  "peer_id": 12, "backup_peer_id": 12, "failover_from_peer_id": 8}`, &got)
	defer s.Close()
	c, _ := New(Config{URL: s.URL, Token: "t"})
	n, err := c.GetNetwork(context.Background(), 3)
	if err != nil || n.GatewayPeerID() == nil || *n.GatewayPeerID() != 8 {
		t.Fatalf("%+v %v", n, err)
	}
}

func TestEnrollmentKeyRevokedCountsAsGone(t *testing.T) {
	var got seen
	s := server(t, 200, `[{"id": 4, "name": "srv", "key_prefix": "nle_ab", "status": "revoked", "group_ids": []}]`, &got)
	defer s.Close()
	c, _ := New(Config{URL: s.URL, Token: "t"})
	if _, err := c.GetEnrollmentKey(context.Background(), 4); !IsNotFound(err) {
		t.Fatalf("revoked key: %v", err)
	}
}

// A WireGuard apply failure comes after the commit: 503 {"saved": true}. The object exists, so
// the client returns it (looked up) with an ApplyPending error the provider turns into a warning.
func pendingServer(t *testing.T, list string, calls *[]string) *httptest.Server {
	t.Helper()
	return httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		*calls = append(*calls, r.Method+" "+r.URL.Path)
		w.Header().Set("Content-Type", "application/json")
		if r.Method == http.MethodGet {
			_, _ = io.WriteString(w, list)
			return
		}
		w.WriteHeader(503)
		_, _ = io.WriteString(w, `{"detail": "Permisos guardados; aplicación pendiente: no wg", "saved": true, "applied": false}`)
	}))
}

func TestSavedButNotAppliedNetworkIsFound(t *testing.T) {
	var calls []string
	s := pendingServer(t, `[{"id": 1, "name": "Otra", "subnet": "10.9.0.0/24"}, {"id": 4, "name": "Planta", "subnet": "10.10.10.0/24"}]`, &calls)
	defer s.Close()
	c, _ := New(Config{URL: s.URL, Token: "t"})
	n, err := c.CreateNetwork(context.Background(), NetworkInput{Name: "Planta", Subnet: "10.10.10.0/24"})
	if n == nil || n.ID != 4 {
		t.Fatalf("network %+v (calls %v)", n, calls)
	}
	if !IsApplyPending(err) || !strings.Contains(err.Error(), "aplicación pendiente") {
		t.Fatalf("err %v", err)
	}
}

func TestSavedButNotAppliedGroupIsFound(t *testing.T) {
	var calls []string
	s := pendingServer(t, `[{"id": 1, "name": "All"}, {"id": 6, "name": "soporte"}]`, &calls)
	defer s.Close()
	c, _ := New(Config{URL: s.URL, Token: "t"})
	g, err := c.CreateGroup(context.Background(), GroupInput{Name: "soporte"})
	if g == nil || g.ID != 6 || !IsApplyPending(err) {
		t.Fatalf("%+v %v", g, err)
	}
}

func TestSavedButNotAppliedPolicyIsTheNewestMatch(t *testing.T) {
	before := `[{"id": 2, "source_group_id": 3, "dest_group_id": 4, "direction": "outbound", "action": "allow", "enabled": true},
	  {"id": 11, "source_group_id": 3, "dest_ip_group_id": 4, "direction": "both", "action": "deny", "enabled": true}]`
	after := strings.Replace(before, "[", `[{"id": 9, "source_group_id": 3, "dest_group_id": 4, "direction": "both", "action": "deny", "enabled": true},`, 1)
	posted := false
	s := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.Method == http.MethodGet {
			if posted {
				_, _ = io.WriteString(w, after)
			} else {
				_, _ = io.WriteString(w, before)
			}
			return
		}
		posted = true
		w.WriteHeader(503)
		_, _ = io.WriteString(w, `{"detail": "pendiente", "saved": true}`)
	}))
	defer s.Close()
	c, _ := New(Config{URL: s.URL, Token: "t"})
	four := int64(4)
	p, err := c.CreatePolicy(context.Background(), PolicyInput{SourceGroupID: 3, DestGroupID: &four, Direction: "both", Action: "deny", Enabled: true})
	if p == nil || p.ID != 9 || !IsApplyPending(err) {
		t.Fatalf("%+v %v", p, err)
	}
}

func TestSavedButNotAppliedUpdateRereads(t *testing.T) {
	var calls []string
	s := pendingServer(t, `{"id": 4, "name": "Planta 2", "subnet": "10.10.10.0/24"}`, &calls)
	defer s.Close()
	c, _ := New(Config{URL: s.URL, Token: "t"})
	n, err := c.UpdateNetwork(context.Background(), 4, map[string]any{"name": "Planta 2"})
	if n == nil || n.Name != "Planta 2" || !IsApplyPending(err) {
		t.Fatalf("%+v %v %v", n, err, calls)
	}
	if err := c.DeleteNetwork(context.Background(), 4); !IsApplyPending(err) {
		t.Fatalf("delete: %v", err)
	}
}

func TestOtherServerErrorsAreNotPending(t *testing.T) {
	var got seen
	s := server(t, 503, `{"detail": "leader unavailable"}`, &got)
	defer s.Close()
	c, _ := New(Config{URL: s.URL, Token: "t"})
	n, err := c.CreateNetwork(context.Background(), NetworkInput{Name: "x", Subnet: "10.0.0.0/24"})
	if n != nil || err == nil || IsApplyPending(err) {
		t.Fatalf("%+v %v", n, err)
	}
}

// ---- review fixes ----

func recorder(t *testing.T, routes map[string]string, calls *[]string) *httptest.Server {
	t.Helper()
	return httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		key := r.Method + " " + r.URL.RequestURI()
		*calls = append(*calls, key)
		reply, ok := routes[key]
		if !ok {
			w.WriteHeader(404)
			_, _ = io.WriteString(w, `{"detail": "Not Found"}`)
			return
		}
		_, _ = io.WriteString(w, reply)
	}))
}

func TestAddingAUserToAGroupKeepsTheirOtherGroups(t *testing.T) {
	var calls []string
	s := recorder(t, map[string]string{"PUT /api/v1/users/3/groups/7": `[]`}, &calls)
	defer s.Close()
	c, _ := New(Config{URL: s.URL, Token: "t"})
	if err := c.AddUserGroup(context.Background(), 3, 7); err != nil {
		t.Fatalf("%v %v", err, calls)
	}
}

func TestUsersAreSearchedNotJustTheFirstPage(t *testing.T) {
	var calls []string
	s := recorder(t, map[string]string{"GET /api/v1/users?limit=1000&search=ana%40example.com": `[{"id": 4, "username": "ana"}]`}, &calls)
	defer s.Close()
	c, _ := New(Config{URL: s.URL, Token: "t"})
	users, err := c.SearchUsers(context.Background(), "ana@example.com")
	if err != nil || len(users) != 1 {
		t.Fatalf("%v %v %v", users, err, calls)
	}
}

func TestCheckFailsOnAWrongOrganizationOrURL(t *testing.T) {
	var calls []string
	s := recorder(t, map[string]string{"GET /api/groups": `[]`}, &calls)
	defer s.Close()
	ok, _ := New(Config{URL: s.URL, Token: "t"})
	if err := ok.Check(context.Background()); err != nil {
		t.Fatal(err)
	}
	// A 404 here is not "everything was deleted": it is a bad organization or URL.
	bad, _ := New(Config{URL: s.URL + "/wrong", Token: "t"})
	if err := bad.Check(context.Background()); err == nil || IsNotFound(err) {
		t.Fatalf("err %v", err)
	}
}

func TestCreatingAPolicyThatAlreadyExistsFailsInsteadOfAdoptingIt(t *testing.T) {
	var calls []string
	s := recorder(t, map[string]string{
		"GET /api/policies": `[{"id": 5, "source_group_id": 3, "dest_group_id": 4, "direction": "both", "action": "allow", "enabled": true}]`,
	}, &calls)
	defer s.Close()
	c, _ := New(Config{URL: s.URL, Token: "t"})
	four := int64(4)
	_, err := c.CreatePolicy(context.Background(), PolicyInput{SourceGroupID: 3, DestGroupID: &four, Direction: "both", Action: "deny", Enabled: true})
	if err == nil || !strings.Contains(err.Error(), "5") {
		t.Fatalf("err %v", err)
	}
	for _, call := range calls {
		if strings.HasPrefix(call, "POST") {
			t.Fatalf("it posted anyway: %v", calls)
		}
	}
}

func TestClearingAGroupDescriptionSendsEmpty(t *testing.T) {
	var got seen
	s := server(t, 200, `{"id": 2, "name": "g"}`, &got)
	defer s.Close()
	c, _ := New(Config{URL: s.URL, Token: "t"})
	if _, err := c.UpdateGroup(context.Background(), 2, GroupInput{Name: "g"}); err != nil {
		t.Fatal(err)
	}
	if !strings.Contains(got.body, `"description":""`) {
		t.Fatalf("body %s", got.body)
	}
}

func TestEnrollmentKeyLifetimeIsDerived(t *testing.T) {
	k := EnrollmentKey{CreatedAt: "2026-12-15T10:00:00", ExpiresAt: ptr("2026-12-17T10:00:00.123")}
	if h := k.LifetimeHours(); h != 48 {
		t.Fatalf("hours %d", h)
	}
	if h := (EnrollmentKey{CreatedAt: "2026-12-15T10:00:00"}).LifetimeHours(); h != 0 {
		t.Fatalf("never expires: %d", h)
	}
}

func ptr(s string) *string { return &s }
