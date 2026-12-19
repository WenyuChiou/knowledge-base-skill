import { fireEvent, render, screen } from "@testing-library/react";
import { expect, it, vi } from "vitest";
import { deferPanel } from "./deferPanel";

function Form({ project }: { project: string }) {
  return <input aria-label={project} />;
}

it("loads on first use and keeps a draft and fresh props across page switches", async () => {
  const load = vi.fn(async () => Form);
  const Deferred = deferPanel(load);
  const view = (active: boolean, project: string) => (
    <div hidden={!active}>
      <Deferred when={active} project={project} />
    </div>
  );
  const { rerender } = render(view(false, "Draft"));
  expect(load).not.toHaveBeenCalled();
  rerender(view(true, "Draft"));
  expect(screen.getByRole("status")).toBeVisible();
  const input = await screen.findByRole("textbox", { name: "Draft" });
  fireEvent.change(input, { target: { value: "Unsaved" } });
  rerender(view(false, "Revised"));
  expect(input).not.toBeVisible();
  rerender(view(true, "Revised"));
  expect(screen.getByRole("textbox", { name: "Revised" })).toHaveValue("Unsaved");
  expect(load).toHaveBeenCalledTimes(1);
});

it("reports an unavailable tool without leaking import errors and retries locally", async () => {
  const load = vi.fn(async () => Form).mockRejectedValueOnce(new Error("private path"));
  const Deferred = deferPanel(load);
  render(<Deferred project="Draft" locale="zh-TW" />);
  expect(await screen.findByRole("alert")).toHaveTextContent("無法載入");
  expect(document.body).not.toHaveTextContent("private path");
  fireEvent.click(screen.getByRole("button", { name: "再試一次" }));
  expect(await screen.findByRole("textbox", { name: "Draft" })).toBeVisible();
  expect(load).toHaveBeenCalledTimes(2);
});
