// terraform-provider-netloom: NetLoom networks, groups, access and enrollment keys as code
// (docs/TERRAFORM.md).
package main

import (
	"context"
	"flag"
	"log"

	"github.com/hashicorp/terraform-plugin-framework/providerserver"

	"github.com/jdolan-exalink/netloom2.0/terraform/internal/provider"
)

// version is set by the release build (-ldflags "-X main.version=...").
var version = "dev"

func main() {
	var debug bool
	flag.BoolVar(&debug, "debug", false, "run with support for debuggers like delve")
	flag.Parse()
	err := providerserver.Serve(context.Background(), provider.New(version), providerserver.ServeOpts{
		Address: "registry.terraform.io/jdolan-exalink/netloom",
		Debug:   debug,
	})
	if err != nil {
		log.Fatal(err)
	}
}
