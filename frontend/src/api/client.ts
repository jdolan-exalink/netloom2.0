import axios from "axios";
import { getCookie } from "@/lib/utils";
import { MFA_SETUP_EVENT, ORG_HEADER, getActiveOrg } from "@/lib/roles";

const client = axios.create({
  baseURL: "/api",
  withCredentials: true,
});

// Attach CSRF token on every mutating request
client.interceptors.request.use((config) => {
  if (config.method && !["get", "head", "options"].includes(config.method.toLowerCase())) {
    const csrf = getCookie("csrf_token");
    if (csrf) {
      config.headers["x-csrf-token"] = csrf;
    }
  }
  return config;
});

// Superadmin's active organization (the server ignores it for everyone else).
client.interceptors.request.use((config) => {
  const org = getActiveOrg();
  if (org !== null) config.headers[ORG_HEADER] = String(org);
  return config;
});

// Redirect to login on 401
client.interceptors.response.use(
  (res) => res,
  (err) => {
    if (err.response?.status === 401) {
      // Don't redirect or log error for /auth/me - expected when not logged in
      const url = err.config?.url || "";
      if (url === "/auth/me") {
        return Promise.reject(err);
      }
      // Don't redirect if already on login page
      if (!window.location.pathname.startsWith("/login")) {
        window.location.href = "/login";
      }
    }
    // The server now requires MFA and this admin has none: the app shows the setup screen.
    if (err.response?.status === 403 && err.response?.data?.detail === "mfa_setup_required") {
      window.dispatchEvent(new Event(MFA_SETUP_EVENT));
    }
    return Promise.reject(err);
  }
);

export default client;
