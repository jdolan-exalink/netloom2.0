import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

describe("test harness", () => {
  it("runs assertions", () => {
    expect(1 + 1).toBe(2);
  });

  it("renders React into jsdom", () => {
    render(<span>hola</span>);
    expect(screen.getByText("hola")).toBeInTheDocument();
  });
});
