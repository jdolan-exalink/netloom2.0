import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { LegacyHttpSwitch } from "./LegacyHttpSwitch";

describe("LegacyHttpSwitch (puerto 7771)", () => {
  it("warns that it is insecure even while off", () => {
    render(<LegacyHttpSwitch value={false} port={7771} onChange={vi.fn()} />);
    expect(screen.getByRole("switch", { name: /API HTTP sin cifrar/ })).toHaveAttribute("aria-checked", "false");
    expect(screen.getByText(/Todo viaja sin cifrar/)).toBeInTheDocument();
  });

  it("asks for confirmation before turning it on", async () => {
    const onChange = vi.fn();
    render(<LegacyHttpSwitch value={false} port={7771} onChange={onChange} />);
    await userEvent.click(screen.getByRole("switch", { name: /API HTTP sin cifrar/ }));
    const dialog = screen.getByRole("dialog");
    expect(dialog).toHaveTextContent("7771");
    expect(dialog).toHaveTextContent(/claves privadas/);
    expect(onChange).not.toHaveBeenCalled();
    await userEvent.click(within(dialog).getByRole("button", { name: "Activar igual" }));
    expect(onChange).toHaveBeenCalledWith(true);
  });

  it("turns off without asking", async () => {
    const onChange = vi.fn();
    render(<LegacyHttpSwitch value={true} port={7771} onChange={onChange} />);
    expect(screen.getByRole("alert")).toHaveTextContent(/activo/i);
    await userEvent.click(screen.getByRole("switch", { name: /API HTTP sin cifrar/ }));
    expect(onChange).toHaveBeenCalledWith(false);
  });
});
