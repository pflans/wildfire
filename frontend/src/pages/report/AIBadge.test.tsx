import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { AIBadge } from "./AIBadge";

describe("AI badge", () => {
  it.each([
    ["ai", "AI", "blue", "No one has changed it."],
    ["ai-edited-by-human", "AI, edited", "override", "then edited by a person."],
    ["stale", "AI, stale", "warn", "from older findings or scores."],
  ])("shows %s as a tag with a tooltip", (state, label, tone, tip) => {
    render(<AIBadge state={state} />);
    expect(screen.getByText(label)).toHaveClass("tag", tone);
    const tooltip = screen.getByRole("tooltip", { hidden: true });
    expect(tooltip).toHaveTextContent(tip);
    expect(screen.getByText(label).parentElement).toHaveAttribute("aria-describedby", tooltip.id);
  });

  it.each(["human", null, undefined, "unknown"])("shows nothing for %s", (state) => {
    const { container } = render(<AIBadge state={state} />);
    expect(container).toBeEmptyDOMElement();
  });

  it("can be focused by keyboard to read its tooltip", async () => {
    render(<AIBadge state="stale" />);
    await userEvent.tab();
    expect(screen.getByText("AI, stale").parentElement).toHaveFocus();
  });
});
