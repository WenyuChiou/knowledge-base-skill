import {
  act,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { expect, it, vi } from "vitest";
import { ClaimReview } from "./ClaimReview";
import { LiteratureLibrary } from "./LiteratureLibrary";
import { translator } from "./i18n";

const source = {
  kind: "source",
  id: "s1",
  data: {
    title: "Treatment A > B",
    doi: "https://doi.org/10.1234/Study",
    year: "2024",
    abstract: "Private local text",
    identity_status: "unverified",
  },
};
const props = {
  projectId: "study",
  source,
  claimId: "c1",
  canReview: false,
  locale: "en" as const,
  onSaved: vi.fn(),
};
const record = {
  provider_doi: "10.1234/study",
  doi: "10.1234/study",
  title: "Treatment A > B",
  year: 2024,
  abstract: "Provider abstract",
};
function lookup(changes = {}, provider = "crossref") {
  return Response.json({
    ok: true,
    found: true,
    provider,
    result: { ...record, ...changes },
  });
}
const open = () => fireEvent.click(screen.getByText("Check DOI metadata"));
const check = () =>
  fireEvent.click(screen.getByRole("button", { name: "Compare metadata" }));
const review = () =>
  fireEvent.click(screen.getByRole("button", { name: "Review passage" }));

it("discloses providers before sending only a DOI, without promoting a source or claim", async () => {
  const request = vi.spyOn(globalThis, "fetch").mockResolvedValue(lookup());
  render(<ClaimReview {...props} />);
  review();
  open();
  expect(screen.getByText(/Crossref.*OpenAlex/)).toBeVisible();
  expect(screen.getByText("10.1234/study")).toBeVisible();
  expect(request).not.toHaveBeenCalled();
  check();
  expect(await screen.findByText("DOI, title and year match")).toBeVisible();
  expect(screen.getByText(/does not verify the claim/)).toBeVisible();
  expect(screen.queryByText(record.abstract)).toBeNull();
  expect(screen.getByText(/Source identity is unverified/)).toBeVisible();
  expect(request).toHaveBeenCalledTimes(1);
  expect(request.mock.calls[0][0]).toBe("/api/v1/projects/study/lookup-doi");
  expect(JSON.parse(String(request.mock.calls[0][1]?.body))).toEqual({
    doi: "10.1234/study",
  });
  expect(source.data.identity_status).toBe("unverified");
  expect(props.onSaved).not.toHaveBeenCalled();
});

it.each([
  { provider_doi: null },
  { provider_doi: undefined },
  { title: "" },
  { year: null },
] as const)(
  "does not treat a missing provider field as confirmation: %j",
  async (missing) => {
    vi.spyOn(globalThis, "fetch").mockResolvedValue(lookup(missing));
    render(<ClaimReview {...props} />);
    review();
    open();
    check();
    expect(await screen.findByText("Incomplete metadata")).toBeVisible();
    expect(screen.getByText("Unavailable")).toBeVisible();
    expect(screen.queryByText(/year match/)).toBeNull();
  },
);

it("shows the actual differing fields for an OpenAlex response, including opposite title symbols", async () => {
  vi.spyOn(globalThis, "fetch").mockResolvedValue(
    lookup(
      { title: "Treatment A < B", year: 2023, provider_doi: "10.1234/other" },
      "openalex",
    ),
  );
  render(<ClaimReview {...props} />);
  review();
  open();
  check();
  expect(await screen.findByText("Metadata differs")).toBeVisible();
  for (const field of [
    "Treatment A > B",
    "Treatment A < B",
    "2023",
    "2024",
    "10.1234/other",
  ]) {
    expect(screen.getByText(field)).toBeVisible();
  }
  expect(
    screen.getByRole("status", { name: "Check DOI metadata" }),
  ).toHaveTextContent("OpenAlex");
});

it("fences late results and clears comparisons when a selected paper changes", async () => {
  let finish!: (r: Response) => void;
  const request = vi.spyOn(globalThis, "fetch").mockImplementationOnce(
    () =>
      new Promise((r) => {
        finish = r;
      }),
  );
  const { rerender } = render(<ClaimReview {...props} />);
  review();
  open();
  check();
  expect(
    screen.getByRole("status", { name: "Check DOI metadata" }),
  ).toHaveTextContent("Comparing");
  rerender(
    <ClaimReview
      {...props}
      source={{ ...source, data: { ...source.data, title: "Different study" } }}
    />,
  );
  expect(request.mock.calls[0][1]?.signal?.aborted).toBe(true);
  await act(async () => finish(lookup()));
  expect(screen.queryByText(/year match/)).toBeNull();
  expect(screen.queryByText(/Metadata differs/)).toBeNull();
  expect(request).toHaveBeenCalledTimes(1);
});

it("distinguishes provider failure from no result and allows an explicit retry", async () => {
  const request = vi
    .spyOn(globalThis, "fetch")
    .mockRejectedValueOnce(new Error("Private failure details"))
    .mockResolvedValueOnce(
      Response.json({ ok: true, found: false, result: null }),
    );
  render(<ClaimReview {...props} />);
  review();
  open();
  check();
  expect(await screen.findByRole("alert")).toHaveTextContent(
    "Lookup unavailable",
  );
  expect(screen.queryByText(/Private failure/)).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "Retry" }));
  await waitFor(() =>
    expect(
      screen.getByRole("status", { name: "Check DOI metadata" }),
    ).toHaveTextContent("No record returned"),
  );
  expect(request).toHaveBeenCalledTimes(2);
});

it.each([
  "",
  "file:///private/path",
  "10.1234/study?private=1",
  "10.1234/study Extra text",
])("does not offer to transmit %j as a DOI", (doi) => {
  render(
    <ClaimReview
      {...props}
      source={{ ...source, data: { ...source.data, doi } }}
    />,
  );
  review();
  expect(screen.queryByText("Check DOI metadata")).toBeNull();
});

it.each([
  ["zh-TW", "比對 DOI 書目"],
  ["zh-CN", "比对 DOI 书目"],
] as const)(
  "offers the selected source comparison in the %s reading desk",
  (locale, label) => {
    const request = vi.spyOn(globalThis, "fetch");
    render(
      <LiteratureLibrary
        locale={locale}
        projectId="study"
        sources={[source]}
        screenings={[]}
        t={translator(locale)}
        onScreen={vi.fn()}
        onPrepare={vi.fn()}
      />,
    );
    fireEvent.click(screen.getByText(label));
    expect(screen.getByText(/Crossref.*OpenAlex/)).toBeVisible();
    expect(request).not.toHaveBeenCalled();
  },
);

it("keeps a missing saved year inconclusive even if the provider supplies it", async () => {
  vi.spyOn(globalThis, "fetch").mockResolvedValue(lookup());
  render(
    <ClaimReview
      {...props}
      source={{ ...source, data: { ...source.data, year: "" } }}
    />,
  );
  review();
  open();
  check();
  expect(await screen.findByText("Incomplete metadata")).toBeVisible();
  expect(screen.getByText("Unavailable")).toBeVisible();
  expect(screen.getByText("2024")).toBeVisible();
});

it("does not offer a DOI-shaped local filename as an identifier", () => {
  render(
    <ClaimReview
      {...props}
      source={{
        ...source,
        data: {
          ...source.data,
          doi: "",
          locator_kind: "local-copy",
          locator: "10.1234/private.pdf",
        },
      }}
    />,
  );
  review();
  expect(screen.queryByText("Check DOI metadata")).toBeNull();
});

it.each([
  [
    { title: "Treatment a > b" },
    "DOI and year match. Check title capitalization.",
  ],
  [{ title: "Treatment a > b", year: 1991 }, "Metadata differs"],
  [
    { title: "Treatment a > b", provider_doi: "10.1234/other" },
    "Metadata differs",
  ],
])(
  "keeps capitalization visible without hiding other discrepancies %j",
  async (change, label) => {
    vi.spyOn(globalThis, "fetch").mockResolvedValue(lookup(change));
    render(<ClaimReview {...props} />);
    review();
    open();
    check();
    expect(await screen.findByText(label)).toBeVisible();
    expect(screen.getByText("Treatment a > b")).toBeVisible();
    expect(screen.queryByText("DOI, title and year match")).toBeNull();
  },
);
