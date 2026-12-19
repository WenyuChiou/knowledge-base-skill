import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { it, expect, vi } from "vitest";
import * as client from "./api";
import { PaperImport } from "./PaperImport";

const preview = {
  preview_id: "v1",
  first_gap: "Find primary source",
  total: 5,
  gaps: 4,
  drafts: 1,
  destination: ".research/projects/study/.paper",
  files: { "claims.yml": "a".repeat(64) },
};
const props = {
  project: "study",
  title: "My study",
  namespace: "ws",
  locale: "zh-TW" as const,
  onSaved: vi.fn(async () => {}),
};

function select(files = [new File(["claims: []"], "claims.yml")]) {
  fireEvent.click(screen.getByText("匯入研究檔案"));
  fireEvent.change(screen.getByLabelText("選擇交接檔案"), {
    target: { files },
  });
}

it("previews locally before writing once with the same selection, project and confirmation", async () => {
  const call = vi
    .spyOn(client, "api")
    .mockResolvedValueOnce(preview)
    .mockResolvedValueOnce({ ok: true });
  render(<PaperImport {...props} />);
  select();
  const button = await screen.findByRole("button", { name: "確認匯入" });
  expect(screen.getByText(/Find primary source/)).toBeVisible();
  expect(screen.getByText(/My study/)).toBeVisible();
  expect(screen.getByText("證據缺口 4")).toBeVisible();
  expect(screen.getByText("草稿 1")).toBeVisible();
  expect(call).toHaveBeenCalledTimes(1);
  const body = {
    workspace_instance_id: "ws",
    files: [{ name: "claims.yml", content: btoa("claims: []") }],
  };
  expect(call.mock.calls[0][0]).toBe("/projects/study/paper-import-preview");
  expect(call.mock.calls[0][1]).toEqual(body);
  fireEvent.click(button);
  await waitFor(() => expect(props.onSaved).toHaveBeenCalledTimes(1));
  expect(call.mock.calls[1][0]).toBe("/projects/study/paper-import-apply");
  expect(call.mock.calls[1][1]).toEqual({ ...body, preview_id: "v1" });
  expect(
    screen.queryByRole("button", { name: "確認匯入" }),
  ).not.toBeInTheDocument();
});

it("discarding preview never applies a file", async () => {
  const call = vi.spyOn(client, "api").mockResolvedValue(preview);
  render(<PaperImport {...props} />);
  select();
  await screen.findByRole("button", { name: "確認匯入" });
  fireEvent.click(screen.getByRole("button", { name: "取消" }));
  expect(screen.queryByText(/Find primary source/)).not.toBeInTheDocument();
  expect(call).toHaveBeenCalledTimes(1);
});

it("rejects oversized selections before reading or sending", async () => {
  const call = vi.spyOn(client, "api");
  render(<PaperImport {...props} />);
  select([new File([new Uint8Array(1048577)], "claims.yml")]);
  expect(await screen.findByRole("alert")).toHaveTextContent("1 MiB");
  expect(call).not.toHaveBeenCalled();
});

it("invalidates stale previews and never prints private server diagnostics", async () => {
  const call = vi
    .spyOn(client, "api")
    .mockResolvedValueOnce(preview)
    .mockRejectedValueOnce(
      new client.ApiError("Private payload", "revision_conflict", 409),
    );
  render(<PaperImport {...props} />);
  select();
  fireEvent.click(await screen.findByRole("button", { name: "確認匯入" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("重新");
  expect(screen.queryByText("Private payload")).not.toBeInTheDocument();
  expect(
    screen.queryByRole("button", { name: "確認匯入" }),
  ).not.toBeInTheDocument();
  expect(call).toHaveBeenCalledTimes(2);
});
