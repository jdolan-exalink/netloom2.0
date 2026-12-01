import { render } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { Badge } from "./badge";

describe("Badge", () => {
  it("is inline so it can live inside a paragraph (no hydration warning)", () => {
    const { container } = render(<p>Firewall <Badge>activo</Badge></p>);
    expect(container.querySelector("p > span")).not.toBeNull();
  });
});
