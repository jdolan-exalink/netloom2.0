import client from "./client";

export type ApiTokenStatus = "active" | "expired" | "revoked";

export interface ApiToken {
  id: number;
  name: string;
  prefix: string;
  created_at: string;
  last_used_at: string | null;
  expires_at: string | null;
  revoked_at: string | null;
  status: ApiTokenStatus;
}

export interface ApiTokenCreate {
  name: string;
  expires_in_days: number | null;
}

// The axios client is rooted at /api.
const BASE = "/tokens";

export const tokensApi = {
  list: () => client.get<ApiToken[]>(BASE),
  create: (data: ApiTokenCreate) => client.post<ApiToken & { token: string }>(BASE, data),
  revoke: (id: number) => client.delete(`${BASE}/${id}`),
};

/** Where an admin downloads netloomctl (needs a session cookie or a token). */
export const CLI_DOWNLOAD_PATH = "/api/tokens/cli";

/** Shell lines to fetch the CLI and run a first command against this server. */
export function cliSnippet(origin: string, token = "nlt_..."): string {
  return [
    `export NETLOOM_URL=${origin}`,
    `export NETLOOM_TOKEN=${token}`,
    `curl -fsS -H "Authorization: Bearer $NETLOOM_TOKEN" "$NETLOOM_URL${CLI_DOWNLOAD_PATH}" -o netloomctl.py`,
    "python3 netloomctl.py peers list",
  ].join("\n");
}
