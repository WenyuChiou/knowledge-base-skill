import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { expect, it, vi } from "vitest";
import { ClaimReview } from "./ClaimReview";

const source = {
  id: "s1",
  kind: "source",
  data: {
    title: "Test source",
    abstract: "No benefit for adults. A benefit for children.",
  },
};
const props = {
  projectId: "p",
  revision: "v1",
  claimId: "c",
  source,
  canReview: true,
  locale: "en" as const,
  onSaved: async () => {},
};
const open = () =>
  fireEvent.click(screen.getByRole("button", { name: /Review passage/ }));
const set = (field: HTMLElement, value: string) =>
  fireEvent.change(field, { target: { value } });
const use = () => screen.queryByRole("button", { name: "Use this passage" });
const save = () => screen.getByRole("button", { name: "Save review" });
function find(value: string) {
  fireEvent.click(screen.getByText("Find exact quote"));
  const field = screen.getByLabelText("Quote to find");
  set(field, value);
  return field;
}

it("distinguishes identical phrases in context and sends only the chosen raw Unicode range", async () => {
  const phrase = "Go 😃\n試驗";
  const prefix = "🌿\r\nNo Go 😃\r\n試驗 in adults.\r\nYes ";
  const raw = prefix + "Go 😃\r\n試驗" + " in children.";
  const artifact = {
    id: "a",
    role: "evidence",
    project_id: "p",
    source_record_id: source.id,
    path: "study.txt",
    current: true,
    sha256: "e".repeat(64),
  };
  const preview = {
    artifact_id: "a",
    path: artifact.path,
    sha256: artifact.sha256,
    text: raw,
    truncated: false,
  };
  const request = vi
    .spyOn(globalThis, "fetch")
    .mockResolvedValueOnce(new Response(JSON.stringify({ ok: true, preview })))
    .mockResolvedValueOnce(new Response(JSON.stringify({ ok: true })));
  render(<ClaimReview {...props} artifact={artifact} />);
  open();
  const area = (await screen.findByLabelText(
    "Saved text",
  )) as HTMLTextAreaElement;
  expect(
    screen.getByText("Find exact quote").closest("details"),
  ).not.toHaveAttribute("open");
  find(phrase);
  const mark = () => screen.getByText("Go 😃 試驗", { selector: "mark" });
  expect(mark().previousSibling?.textContent).toMatch(/No $/);
  expect(screen.getByRole("status")).toHaveTextContent(/Multiple matches/);
  expect(screen.queryByLabelText("Location or page")).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Next match" }));
  expect(mark().previousSibling?.textContent).toMatch(/Yes $/);
  expect(mark().nextSibling?.textContent).toMatch(/in children/);
  fireEvent.click(screen.getByRole("button", { name: "Previous match" }));
  expect(mark().previousSibling?.textContent).toMatch(/No $/);
  fireEvent.click(screen.getByRole("button", { name: "Next match" }));
  fireEvent.click(use()!);
  expect(area.value.slice(area.selectionStart, area.selectionEnd)).toBe(phrase);
  expect(request).toHaveBeenCalledTimes(1);
  expect(screen.getByRole("combobox")).toHaveValue("");
  expect(save()).toBeDisabled();
  const start = Array.from(prefix).length;
  const end = start + Array.from("Go 😃\r\n試驗").length;
  expect(screen.getByLabelText("Location or page")).toHaveValue(
    `Characters ${start + 1}–${end}`,
  );
  set(screen.getByRole("combobox"), "partial");
  set(screen.getByLabelText(/Reason/), "Only children");
  fireEvent.click(save());
  await waitFor(() => expect(request).toHaveBeenCalledTimes(2));
  expect(JSON.parse(String(request.mock.calls[1][1]?.body))).toEqual({
    claim_id: "c",
    source_id: "s1",
    expected_revision: "v1",
    previous_id: null,
    start,
    end,
    locator: `Characters ${start + 1}–${end}`,
    verdict: "partial",
    rationale: "Only children",
  });
});

it("searches only the saved abstract literally without a request or automatic finding", () => {
  const request = vi.spyOn(globalThis, "fetch");
  render(<ClaimReview {...props} />);
  open();
  const field = find("Benefit");
  for (const value of [
    "Benefit",
    "benefit  for",
    "benefit.*",
    "benefit for adults. " + "X",
  ]) {
    set(field, value);
    expect(screen.getByRole("status")).toHaveTextContent(
      "No exact match in this saved abstract",
    );
    expect(use()).toBeNull();
  }
  set(field, "benefit for adults");
  expect(screen.getByRole("status")).toHaveTextContent(/One match/);
  expect(
    screen.getByText("benefit for adults", { selector: "mark" }).previousSibling
      ?.textContent,
  ).toBe("No ");
  set(field, "  ");
  expect(use()).toBeNull();
  expect(screen.queryByRole("mark")).not.toBeInTheDocument();
  expect(screen.getByRole("combobox")).toHaveValue("");
  expect(save()).toBeDisabled();
  expect(request).not.toHaveBeenCalled();
});

it.each([
  [
    "zh-TW",
    "尋找逐字引文",
    "要尋找的引文",
    "這份已儲存的摘要沒有完全相符的文字",
    "使用這段原文",
  ],
  [
    "zh-CN",
    "查找逐字引文",
    "要查找的引文",
    "这份已保存的摘要没有完全匹配的文字",
    "使用这段原文",
  ],
] as const)(
  "keeps %s read-only searches available without enabling decisions",
  (locale, label, input, absent, apply) => {
    render(<ClaimReview {...props} locale={locale} canReview={false} />);
    fireEvent.click(screen.getByRole("button"));
    fireEvent.click(screen.getByText(label));
    const field = screen.getByLabelText(input);
    set(field, "benefit");
    expect(screen.getByText("benefit", { selector: "mark" })).toBeVisible();
    expect(screen.queryByRole("button", { name: apply })).toBeNull();
    expect(screen.queryByRole("combobox")).toBeNull();
    set(field, "unseen");
    expect(screen.getByRole("status")).toHaveTextContent(absent);
  },
);

it("drops the query on close and prevents using stale or excluded text", () => {
  const { rerender } = render(<ClaimReview {...props} />);
  open();
  find("adults");
  expect(use()).toBeEnabled();
  rerender(<ClaimReview {...props} revision="v2" />);
  expect(use()).toBeNull();
  expect(save()).toBeDisabled();
  fireEvent.click(screen.getByRole("button", { name: "Check latest version" }));
  open();
  open();
  fireEvent.click(screen.getByText("Find exact quote"));
  const field = screen.getByLabelText("Quote to find");
  expect(field).toHaveValue("");
  set(field, "children");
  rerender(<ClaimReview {...props} revision="v2" excluded />);
  expect(use()).toBeNull();
});

it("keeps the original 1,500-character limit across CRLF and emoji", () => {
  const abstract = "🌱".repeat(1498) + "\r\nX";
  render(<ClaimReview {...props} source={{ ...source, data: { abstract } }} />);
  open();
  const field = find(abstract);
  expect(use()).toBeNull();
  expect(screen.getByText(/shorter quote/)).toBeVisible();
  set(field, abstract.slice(0, -1));
  fireEvent.click(use()!);
  expect(screen.getByLabelText("Location or page")).toHaveValue(
    "Characters 1–1500",
  );
});

it("reveals the next quote inside its context without moving the page", () => {
  render(<ClaimReview {...props} />);
  open();
  const field = find("benefit");
  const mark = screen.getByText("benefit", { selector: "mark" });
  const context = mark.parentElement!;
  const rect = (top: number, height: number) => new DOMRect(0, top, 240, height);
  vi.spyOn(context, "getBoundingClientRect").mockReturnValue(rect(400, 100));
  vi.spyOn(mark, "getBoundingClientRect").mockReturnValue(rect(640, 20));
  const scrollPage = vi.spyOn(window, "scrollTo");
  fireEvent.click(screen.getByRole("button", { name: "Next match" }));
  expect(context.scrollTop).toBe(200);
  // A match taller than the preview should reveal its start.
  vi.spyOn(mark, "getBoundingClientRect").mockReturnValue(rect(250, 200));
  set(field, "benefit for adults");
  expect(context.scrollTop).toBe(50);
  expect(scrollPage).not.toHaveBeenCalled();
});
