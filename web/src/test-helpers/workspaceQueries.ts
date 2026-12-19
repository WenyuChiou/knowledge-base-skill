import { screen, waitFor, within } from "@testing-library/react";

// Full-workspace role queries compute accessible names for every unrelated
// button, including inactive pages. First locate the unique visible-label
// candidate, then check its actual role, accessible name and tree inclusion.
export function getTextButton(name: string) {
  const candidate = screen.getByText(name, { selector: "button" });
  const button = within(candidate.parentElement!).getByRole("button", { name });
  if (candidate !== button) throw new Error(`Unexpected button for "${name}"`);
  return button;
}

export function findTextButton(name: string) {
  return waitFor(() => getTextButton(name));
}

// Looking up every element's labels across the whole workstation is quadratic
// in jsdom. Require a unique label and verify its relationship to the field
// inside its own row, resolving afresh after every navigation or rerender.
export function getFormField(name: string) {
  const label = screen.getByText(name, { selector: "label" });
  return within(label.parentElement!).getByLabelText(name);
}

export function findFormField(name: string) {
  return waitFor(() => getFormField(name));
}
