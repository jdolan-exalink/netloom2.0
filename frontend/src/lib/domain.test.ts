import { describe, expect, it } from "vitest";
import { isValidDomain } from "./domain";

describe("isValidDomain", () => {
  it.each(["intranet.empresa.com", "*.empresa.local", "ñandú.com.ar", "Intranet.Empresa.COM."])("accepts %s", (v) => {
    expect(isValidDomain(v)).toBe(true);
  });

  it.each(["", "intranet", "https://x.empresa.com", "x.empresa.com/login", "x.empresa.com:8443", "a b.com", "*.local", "a.*.com", "10.10.300.1", "-a.empresa.com", "under_score.empresa.com"])(
    "rejects %s",
    (v) => {
      expect(isValidDomain(v)).toBe(false);
    },
  );
});
