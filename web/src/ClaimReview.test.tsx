import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { ClaimReview } from "./ClaimReview";
import type { ClaimReviewEntry } from "./types";

const passage = "😄\r\n研究結果\r\nA";
const source = { id: "s1", kind: "source", data: { abstract: "Only an abstract", title: "A" } };
const artifact = {
  id: "a1",
  role: "evidence",
  project_id: "p",
  source_record_id: source.id,
  path: "article.txt",
  sha256: "a".repeat(64),
  current: true,
};
const preview = {
  artifact_id: artifact.id,
  path: artifact.path,
  sha256: artifact.sha256,
  text: passage,
  truncated: false,
};
const review: ClaimReviewEntry = {
  id: "r1",
  claim_id: "c1",
  source_id: source.id,
  current: true,
  verdict: "partial",
  rationale: "One group",
  locator: "Page 5",
  recorded_at: "2026-01-04",
  start: 3,
  end: 7,
};
const props = {
  projectId: "p",
  revision: "v1",
  claimId: "c1",
  source,
  canReview: true,
  locale: "en" as const,
  onSaved: async () => {},
};
const response = (data: unknown = { ok: true }, status = 200) =>
  new Response(JSON.stringify(data), { status });
const expand = () => fireEvent.click(screen.getByRole("button", { name: /Review passage/ }));
const save = () => screen.getByRole("button", { name: "Save review" });
const set = (el: HTMLElement, value: string) => fireEvent.change(el, { target: { value } });
function select(textarea: HTMLElement, start: number, end: number) {
  textarea.focus();
  (textarea as HTMLTextAreaElement).setSelectionRange(start, end);
  fireEvent.select(textarea);
}
afterEach(() => {
  vi.restoreAllMocks();
});

it("reads only on expand and saves exact raw Unicode offsets, not the passage", async () => {
  const onSaved = vi.fn(async () => {});
  const request = vi
    .spyOn(globalThis, "fetch")
    .mockResolvedValueOnce(response({ ok: true, preview }))
    .mockResolvedValueOnce(response());
  render(<ClaimReview {...props} artifact={artifact} onSaved={onSaved} review={review} />);
  expect(screen.getByText("Partly supports")).toBeVisible();
  expect(screen.getByRole("button")).toHaveTextContent("Selected passage · Partly supports");
  expect(request).not.toHaveBeenCalled();
  expand();
  const area = await screen.findByLabelText("Saved text");
  expect(request.mock.calls[0][0]).toBe("/api/v1/projects/p/artifacts/a1/text");
  expect(screen.getByText("研究結果")).toBeVisible();
  set(screen.getByRole("combobox"), "contradicted");
  set(screen.getByLabelText(/Reason/), "Opposite direction");
  expect(save()).toBeDisabled();
  select(area, 3, 9);
  expect(screen.getByLabelText("Location or page")).toHaveValue("Characters 4–10");
  set(screen.getByLabelText("Location or page"), "p. 8");
  expect(request).toHaveBeenCalledTimes(1);
  fireEvent.click(save());
  await waitFor(() => expect(onSaved).toHaveBeenCalledTimes(1));
  expect(request.mock.calls[1][0]).toBe("/api/v1/projects/p/claim-review");
  expect(JSON.parse(String(request.mock.calls[1][1]?.body))).toEqual({
    claim_id: "c1",
    source_id: "s1",
    expected_revision: "v1",
    previous_id: "r1",
    verdict: "contradicted",
    start: 3,
    end: 10,
    locator: "p. 8",
    rationale: "Opposite direction",
  });
});

it("bounds selections and reasons by code points, then requires refresh after a conflict", async () => {
  const request = vi
    .spyOn(globalThis, "fetch")
    .mockResolvedValue(response({ ok: false, error: "internal detail" }, 409));
  render(<ClaimReview {...props} source={{ ...source, data: { abstract: "   " + "𝄞".repeat(1501) } }} />);
  expand();
  const area = screen.getByLabelText("Saved abstract");
  set(screen.getByRole("combobox"), "supported");
  set(screen.getByLabelText(/Reason/), "OK");
  select(area, 0, 3);
  expect(save()).toBeDisabled();
  select(area, 3, 3005);
  expect(save()).toBeDisabled();
  select(area, 3, 3003);
  expect(save()).toBeEnabled();
  set(screen.getByLabelText(/Reason/), "字".repeat(601));
  expect(save()).toBeDisabled();
  set(screen.getByLabelText(/Reason/), "🧪".repeat(600));
  fireEvent.click(save());
  expect(await screen.findByRole("alert")).toHaveTextContent(/project changed/);
  expect(save()).toBeDisabled();
  expect(request).toHaveBeenCalledTimes(1);
});

it("offers only an explicit insufficient finding without a passage", async () => {
  const request = vi.spyOn(globalThis, "fetch").mockResolvedValue(response());
  render(<ClaimReview {...props} source={{ ...source, data: { summary: "Generated text" } }} />);
  expand();
  expect(screen.queryByText(/Generated text/)).not.toBeInTheDocument();
  expect(screen.getByRole("option", { name: "Supports" })).toBeDisabled();
  set(screen.getByRole("combobox"), "insufficient");
  expect(save()).toBeDisabled();
  set(screen.getByLabelText(/Reason/), "No original");
  fireEvent.click(save());
  await screen.findByText("Review saved");
  expect(JSON.parse(String(request.mock.calls[0][1]?.body))).toMatchObject({
    previous_id: null,
    verdict: "insufficient",
    start: null,
    end: null,
    locator: "",
  });
});

it.each(["sha256", "artifact_id"])(
  "rejects mismatched %s without falling back to an abstract",
  async (key) => {
    vi.spyOn(globalThis, "fetch")
      .mockResolvedValueOnce(response({ ok: true, preview: { ...preview, [key]: "mismatch" } }))
      .mockResolvedValueOnce(response({ ok: true, preview }));
    render(<ClaimReview {...props} artifact={artifact} review={{ ...review, current: false }} />);
    expand();
    await screen.findByRole("alert");
    expect(screen.queryByLabelText("Saved abstract")).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Retry" }));
    expect(await screen.findByLabelText("Saved text")).toBeVisible();
    expect(screen.queryByText("研究結果")).not.toBeInTheDocument();
  },
);

it("clears a draft and aborts pending reads on project changes", async () => {
  let resolve!: (r: Response) => void;
  const request = vi.spyOn(globalThis, "fetch").mockImplementationOnce(
    () =>
      new Promise((r) => {
        resolve = r;
      }),
  );
  const { rerender } = render(<ClaimReview {...props} artifact={artifact} />);
  expand();
  set(screen.getByLabelText(/Reason/), "old draft");
  rerender(<ClaimReview {...props} projectId="other" />);
  expect(request.mock.calls[0][1]?.signal?.aborted).toBe(true);
  await act(async () => resolve(response({ ok: true, preview })));
  expand();
  expect(screen.getByLabelText(/Reason/)).toHaveValue("");
  expect(screen.queryByLabelText("Saved text")).not.toBeInTheDocument();
});

it.each(["zh-TW", "zh-CN"] as const)(
  "leaves prior reviews readable without human approval in %s",
  (locale) => {
    render(<ClaimReview {...props} locale={locale} canReview={false} review={review} />);
    fireEvent.click(screen.getByRole("button"));
    expect(screen.getByText("One group")).toBeVisible();
    expect(screen.getByText("research-hub open --human-approvals")).toBeVisible();
    expect(screen.queryByRole("combobox")).not.toBeInTheDocument();
  },
);

it("keeps the reason on a concurrent review but requires checking the newer selection", () => {
  const { rerender } = render(<ClaimReview {...props} />);
  expand();
  select(screen.getByLabelText("Saved abstract"), 0, 4);
  set(screen.getByRole("combobox"), "supported");
  set(screen.getByLabelText(/Reason/), "my draft");
  expect(save()).toBeEnabled();
  rerender(<ClaimReview {...props} revision="new" review={review} />);
  expect(screen.getByLabelText(/Reason/)).toHaveValue("my draft");
  expect(save()).toBeDisabled();
  expect(screen.getByRole("alert")).toHaveTextContent("project changed");
  fireEvent.click(screen.getByRole("button", { name: "Check latest version" }));
  expect(save()).toBeDisabled();
  select(screen.getByLabelText("Saved abstract"), 0, 6);
  expect(save()).toBeEnabled();
});

it("selects a saved passage by keyboard without splitting an emoji or CRLF", () => {
  render(<ClaimReview {...props} source={{ ...source, data: {abstract: passage} }} />);
  expand();
  const area = screen.getByLabelText("Saved abstract") as HTMLTextAreaElement;
  area.focus();
  area.setSelectionRange(0, 0);
  fireEvent.keyDown(area, { key: "ArrowRight", shiftKey: true });
  expect(screen.getByLabelText("Location or page")).toHaveValue("Characters 1–1");
  expect(area.selectionEnd).toBe(2);
  fireEvent.keyDown(area, { key: "End", ctrlKey: true });
  fireEvent.keyDown(area, { key: "Home", shiftKey: true });
  expect(screen.getByLabelText("Location or page")).toHaveValue("Characters 10–10");
  fireEvent.keyDown(area, { key: "Home", shiftKey: true, ctrlKey: true });
  expect(screen.getByLabelText("Location or page")).toHaveValue("Characters 1–10");
  fireEvent.keyDown(area, { key: "ArrowRight" });
  fireEvent.keyDown(area, { key: "ArrowLeft", shiftKey: true });
  expect(screen.getByLabelText("Location or page")).toHaveValue("Characters 10–10");
});

it("keeps a draft when saved text becomes unavailable and requires a fresh selection after recovery", async () => {
  const request = vi.spyOn(globalThis, "fetch").mockImplementation(async () => response({ ok: true, preview }));
  const { rerender } = render(<ClaimReview {...props} artifact={artifact} />);
  expand();
  select(await screen.findByLabelText("Saved text"), 3, 7);
  set(screen.getByRole("combobox"), "supported");
  set(screen.getByLabelText(/Reason/), "in progress");
  expect(save()).toBeEnabled();

  rerender(<ClaimReview {...props} artifact={{ ...artifact, current: false }} />);
  expect(screen.getByLabelText(/Reason/)).toHaveValue("in progress");
  expect(screen.queryByLabelText("Saved text")).not.toBeInTheDocument();
  expect(screen.queryByLabelText("Saved abstract")).not.toBeInTheDocument();
  expect(screen.queryByText("研究結果")).not.toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Check latest version" })).toBeVisible();
  expect(save()).toBeDisabled();
  expect(request).toHaveBeenCalledTimes(1);

  // A file can become available again without changing the workspace revision.
  rerender(<ClaimReview {...props} artifact={artifact} />);
  const area = await screen.findByLabelText("Saved text");
  expect(request).toHaveBeenCalledTimes(2);
  expect(screen.getByLabelText(/Reason/)).toHaveValue("in progress");
  expect(screen.queryByLabelText("Location or page")).not.toBeInTheDocument();
  expect(save()).toBeDisabled();
  fireEvent.click(screen.getByRole("button", { name: "Check latest version" }));
  expect(save()).toBeDisabled();
  select(area, 3, 7);
  expect(save()).toBeEnabled();
});

it.each([
  ["en", "Abstract only", "Supports", "How does this abstract passage relate to the claim?"],
  ["zh-TW", "僅摘要", "支持", "這段摘要如何回應主張？"],
  ["zh-CN", "仅摘要", "支持", "这段摘要如何回应论点？"],
] as const)("identifies an abstract review even when the source declares full text in %s", (locale, scope, outcome, question) => {
  const declared = { ...source, data: { ...source.data, reading_scope: "full-text" } };
  render(<ClaimReview {...props} locale={locale} source={declared} review={{ ...review, verdict: "supported" }} />);
  const toggle = screen.getByRole("button");
  expect(toggle).toHaveTextContent(scope + " · " + outcome);
  fireEvent.click(toggle);
  expect(screen.getByRole("combobox", { name: question })).toBeVisible();
});

it("labels an abstract saved through intake, without reading the file until expanded", async () => {
  const request = vi.spyOn(globalThis, "fetch").mockResolvedValue(response({ ok: true, preview }));
  const intake = { ...source, data: { reading_scope: "abstract" } };
  render(<ClaimReview {...props} source={intake} artifact={artifact} review={review} />);
  expect(screen.getByRole("button")).toHaveTextContent("Abstract only · Partly supports");
  expect(request).not.toHaveBeenCalled();
  expand();
  expect(await screen.findByLabelText("Saved abstract")).toHaveValue("😄\n研究結果\nA");
  expect(screen.getByText("研究結果")).toBeVisible();
});

it("keeps an invalidated finding in history without crediting it to the new source", () => {
  const prior = { ...review, verdict: "supported" as const };
  const { rerender } = render(<ClaimReview {...props} review={prior} />);
  const toggle = screen.getByRole("button");
  expect(toggle).toHaveTextContent("Supports");
  rerender(<ClaimReview {...props} review={{...prior, current: false}} />);
  expect(toggle).toHaveTextContent("Needs review");
  expect(toggle).not.toHaveTextContent(/Supports|Abstract only/);
  expand();
  expect(screen.getByText("Previous review").parentElement).toHaveTextContent("Supports");
  expect(screen.getByText("One group")).toBeVisible();
  expect(screen.getByText(/Check the current claim against the source again/)).toBeVisible();
  expect(screen.queryByRole("blockquote")).not.toBeInTheDocument();
  expect(save()).toBeDisabled();
});

it("does not credit a previous finding to an excluded source", () => {
  render(<ClaimReview {...props} excluded review={review} />);
  expect(screen.getByRole("button")).not.toHaveTextContent("Partly supports");
  expand();
  expect(screen.queryByRole("blockquote")).not.toBeInTheDocument();
  expect(screen.getByText(/Restore this source/)).toBeVisible();
});

it("does not imply a passage was read for an insufficient review without a selection", () => {
  const noPassage = { ...review, verdict: "insufficient" as const, start: undefined, end: undefined, locator: "" };
  render(<ClaimReview {...props} review={noPassage} />);
  const toggle = screen.getByRole("button");
  expect(toggle).toHaveTextContent("Insufficient evidence");
  expect(toggle).not.toHaveTextContent(/Abstract only|Selected passage/);
});

it("keeps a failed preview out of the support badge across collapse until a matching read", async () => {
  vi.spyOn(globalThis, "fetch")
    .mockResolvedValueOnce(response({ ok: true, preview: { ...preview, sha256: "wrong" } }))
    .mockResolvedValueOnce(response({ ok: true, preview }));
  render(<ClaimReview {...props} artifact={artifact} review={{ ...review, verdict: "supported" }} />);
  const toggle = screen.getByRole("button");
  expand();
  await screen.findByRole("alert");
  expect(toggle).toHaveTextContent("Needs review");
  expand();
  expect(toggle).not.toHaveTextContent("Supports");
  expand();
  await screen.findByLabelText("Saved text");
  expect(toggle).toHaveTextContent("Selected passage · Supports");
});

it("does not substitute abstract text for a missing saved file", () => {
  const missing = { ...source, data: { ...source.data, intake: { artifact_id: "missing" } } };
  render(<ClaimReview {...props} source={missing} review={review} />);
  expect(screen.getByRole("button")).toHaveTextContent("Needs review");
  expand();
  expect(screen.queryByLabelText("Saved abstract")).not.toBeInTheDocument();
  expect(screen.getByRole("option", { name: "Supports" })).toBeDisabled();
});
