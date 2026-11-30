import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it } from "vitest";
import { ThemeProvider } from "@/contexts/ThemeContext";
import { ThemePicker } from "./theme-picker";

describe("ThemePicker", () => {
  beforeEach(() => {
    localStorage.clear();
    delete document.documentElement.dataset.theme;
  });

  it("offers the three themes and applies the chosen one", async () => {
    render(<ThemeProvider><ThemePicker /></ThemeProvider>);
    const group = screen.getByRole("radiogroup");
    expect(group).toBeInTheDocument();
    expect(screen.getAllByRole("radio")).toHaveLength(3);
    await userEvent.click(screen.getByRole("radio", { name: "Dracula" }));
    expect(document.documentElement.dataset.theme).toBe("dracula");
    expect(screen.getByRole("radio", { name: "Dracula" })).toHaveAttribute("aria-checked", "true");
  });

  it("starts with ristretto applied on first mount", () => {
    render(<ThemeProvider><ThemePicker /></ThemeProvider>);
    expect(document.documentElement.dataset.theme).toBe("ristretto");
  });
});
