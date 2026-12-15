import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { ApprovalSwitch } from "./ApprovalSwitch";

describe("ApprovalSwitch", () => {
  it("explains what approval does and toggles it", async () => {
    const onChange = vi.fn();
    render(<ApprovalSwitch value={false} onChange={onChange} />);
    expect(screen.getByText(/otra computadora/i)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("switch", { name: "Exigir aprobación de equipos" }));
    expect(onChange).toHaveBeenCalledWith(true);
  });
});
