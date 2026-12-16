import client from "./client";

export type SmtpTls = "starttls" | "tls" | "none";

export interface SmtpSettings {
  host: string | null;
  port: number;
  tls: SmtpTls;
  username: string | null;
  has_password: boolean;
  from_address: string | null;
  configured: boolean;
  /** Public address of the panel for invitation links (null: the admin's address). */
  public_url?: string | null;
}

/** Partial update. `password`: omit to keep the saved one, "" to clear it. */
export interface SmtpUpdate {
  host?: string | null;
  port?: number;
  tls?: SmtpTls;
  username?: string | null;
  password?: string;
  from_address?: string | null;
  public_url?: string | null;
}

export const smtpApi = {
  get: () => client.get<SmtpSettings>("/system/smtp"),
  update: (data: SmtpUpdate) => client.put<SmtpSettings>("/system/smtp", data),
  test: (to: string) => client.post<{ ok: boolean }>("/system/smtp/test", { to }),
};
