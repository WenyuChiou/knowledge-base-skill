# Reviewing a claim against a passage

A researcher writing a review can link sources to a claim in Evidence and open
each in Literature. In the offline demo the placeholder claim already has two
links. Neither supplies a checked passage. The previous workspace had no way to
preserve the reader's judgment at that link. Having to switch views, remember the
passage and maintain a separate note is an inferred cost, pending user testing.

## Use the evidence card

Start the familiar workspace with `research-hub open --root <workspace> --human-approvals`
and enable the local review session in the terminal. Open Evidence and expand
the review for the source under the claim. Select the relevant passage in the
saved text or abstract, check the location, choose a judgment and give a short
reason. Save once. Review each linked source independently. A later decision
adds a new entry. If another reader saved first, refresh and check that entry
before replacing it.

Readers who only want to read, link or screen sources can continue as before.
The terminal confirmation and explicit save are needed for a new human
assessment. A source with no text can still be marked insufficient. No
account, PDF extraction, new upload or external AI service is required.

## Acceptance criteria

- A fresh claim stays unverified. Local support, partial support, contradiction
  and insufficient information remain distinguishable from bibliographic
  identity, independent verification and submission approval.
- Show the saved selection again after reopening a current source, including
  Unicode text and CRLF files. Never copy passages to another record or expose
  review notes through task inputs or general MCP snapshots.
- Stale versions, missing links, a disabled human session and simultaneous
  changes cannot silently produce a current positive assessment. The location,
  reason and previous entries remain local. Unrelated edits do not invalidate
  an existing assessment.
- Loading the overview should not read passages for review or initialize
  editors. Measure startup, the transition to Evidence and test duration
  separately. Check both mobile and keyboard interaction.
