# AI Legal Compliance & Contract Auditor

Scans real-estate sales agreements for the legally required clauses, signatures
and tax disclosures that are missing — and is built so that the AI layer
**cannot** be the reason something is missed.

**Stack:** Python 3.11+ · LlamaIndex (hierarchical node parsing) · Anthropic
Claude API (Opus 5) · Pydantic · Rich

```bash
make install
make doctor     # what will and won't run here
make demo       # audit a contract with 11 seeded defects
```

> ### Not legal advice
>
> This is an automated **completeness check** against a configured checklist. It
> is not legal advice, it is not a substitute for review by a licensed attorney
> in the relevant jurisdiction, and a PASS verdict is not a representation that
> an agreement is lawful or enforceable. The bundled rule packs cite real
> statutes but encode one reasonable reading of them; every pack says so in its
> own header, and every report carries this disclaimer.

---

## The key challenge: a fallback the AI cannot defeat

The brief asks for "a deterministic fallback system so the AI never misses a
critical legal loophole." The design answer is that the model is **never in the
path that decides whether a requirement was examined**, and it is given
authority in one direction only:

> **The model may escalate a concern. It may never clear a deterministic failure
> on a critical requirement.**

Two independent detectors run over every requirement:

| | Deterministic engine | Claude review |
|---|---|---|
| What it does | Mechanically executes every check in every loaded pack | Judges whether present language actually does the job |
| Can it miss a requirement? | **No** — it evaluates all of them, always | Yes: context limits, refusals, outages, malformed output |
| Can it judge adequacy? | No | Yes |
| Runs with no API key? | **Yes** | No |
| Authority | Final on critical failures | Escalate only |

### The merge policy

`lca policy` prints this table, so the safety argument is inspectable rather than
buried in a docstring:

| Deterministic | Model | Critical | Major | Advisory |
|---|---|---|---|---|
| PASS | satisfied | PASS | PASS | PASS |
| PASS | not satisfied | REVIEW | REVIEW | REVIEW |
| PASS | concerns only | REVIEW | PASS | PASS |
| PASS | unavailable | PASS\* | PASS\* | PASS\* |
| FAIL | satisfied | **FAIL** | REVIEW | PASS |
| FAIL | not satisfied | FAIL | FAIL | FAIL |
| FAIL | unavailable | FAIL | FAIL | FAIL |

\* the run is marked degraded at the report level.

The cell that matters is **FAIL / satisfied / critical → FAIL**. A confident
model with verified quotes still cannot close a critical finding; only a human
can. Everything else is detail.

### Four more guards

1. **Evidence is required to clear, never to flag.** A model claim that
   something is *present* must be backed by a quote found verbatim in the
   document. A claim that something is *absent* needs no quote — demanding one
   would suppress exactly the findings that matter. Fabricated or paraphrased
   quotes are discarded, and a "satisfied" verdict resting only on them is
   downgraded.
2. **The review is blind.** The model is never shown the deterministic verdict.
   Telling it would be cheaper and would focus its attention, but a model told
   "the regex found nothing" overwhelmingly agrees — which collapses two
   detectors into one. Independence *is* the value.
3. **Applicability gates fail open.** If the year built can't be read, the
   pre-1978 lead-paint rule is treated as **applicable**, never skipped. An
   unreadable fact must not silently remove a critical requirement from scope.
4. **Critical requirements must be checkable offline.** The schema rejects any
   critical requirement without a *required* deterministic check — an AI-only
   critical rule has no fallback, which defeats the whole design.

### What that buys you

The demo runs with **no API key at all** and still returns a blocking verdict:

```
$ lca audit samples/defective_agreement.txt ; echo "exit $?"

╭────── defective_agreement.txt - 1 page(s), 4,791 chars ──────╮
│ BLOCK  6 critical requirement(s) failed. Do not execute      │
│ until resolved.                                              │
╰──────────────────────────────────────────────────────────────╯
! Semantic review did not run: No Claude credential found...
! 3 critical requirement(s) passed on deterministic evidence alone:
  CORE-PARTIES-001, CORE-PROPERTY-001, CORE-PRICE-001
exit 2
```

Two things to notice. The audit **completed** and reached BLOCK with zero AI. And
it volunteered its own weakness: three critical requirements passed on pattern
matching alone, and the report names them rather than letting a clean-looking
PASS imply more scrutiny than actually happened.

Exit codes make it usable as a pipeline gate: `0` pass, `1` needs review, `2`
critical failure, `3` could not audit.

---

## Architecture

```
contract.pdf/docx/txt
   │
   ├─ loaders      page-by-page extraction (tables included — that's where
   │               disclosure grids and signature blocks live)
   ├─ normalize    ligatures, smart quotes, soft hyphens, hyphenated line
   │               breaks, fill-in rules, running headers  →  canonical text
   ├─ parse        LlamaIndex HierarchicalNodeParser (2048/512/128) + verified
   │               character spans + clause outline
   ├─ facts        year built, property type, price, state  (fail-open gates)
   │
   ├─ LAYER 1  deterministic engine ── every check, every requirement, always
   ├─ LAYER 2  Claude review ──────── blind, structured, whole-document, cached
   ├─ verify        every model quote located verbatim or discarded
   ├─ merge         the fail-safe policy above
   └─ report        JSON + Markdown, one entry per requirement, with provenance
```

### Why hierarchical parsing

A compliance requirement is satisfied at **clause** scale, but evidence has to be
pinned at **sentence** scale. One chunk size cannot do both: chunk coarsely and
the cited quote drags in half a page; chunk finely and a disclosure split across
two chunks reads as absent from each of them. Three levels with parent links
gives both at once — coarse nodes for lexical ranking, fine nodes to locate
evidence, and `spans` to tie either back to a page and clause.

### Why lexical retrieval, not embeddings

The retrieval step has to be reproducible and has to work when the network does
not. Ranking is BM25 over the phrases the rule pack already spells out — no
embedding model, no extra service, identical results on every run.

### Why the whole document goes to the model

Sending only retrieved clauses would cost fewer tokens, but retrieval failure
would then become a **miss**: the model would report a disclosure absent because
the relevant clause was never shown to it. So the full agreement sits in the
cached system prefix and only the question varies — written to cache once, read
back at a tenth of the price for the remaining 18 requirements. Truncation only
happens above ~300k tokens, and when it does the report says so and marks the
affected findings provisional.

---

## Cleaning the document is part of the safety story

A PDF of a signed agreement does not contain the characters a regex expects:

| In the file | After normalisation | Why it matters |
|---|---|---|
| `lead-\nbased paint` | `lead-based paint` | **A phrase check would report a missing federal disclosure.** This is the single worst bug this tool can have, because it looks exactly like a real finding. |
| `certiﬁcate` (ligature) | `certificate` | pattern misses |
| `“Buyer’s”` | `"Buyer's"` | pattern misses |
| `Date: ..........` | `Date: ____` | one canonical blank marker for signature and blank-field detection |
| `transfer tax​` | `transfer tax` | invisible characters break phrase matching |
| repeated page footer | removed | a footer naming a form can make a disclosure look present on every page |

An empty extraction is a **hard stop**, not an empty audit: a scanned document
with no OCR would otherwise pass every "must not contain" check and fail every
"must contain" one, producing a confidently wrong report.

---

## Rule packs

19 requirements across 3 packs — 9 critical, 8 major, 2 advisory — as versioned,
checksummed YAML. Disclosure law is intensely local, so a new jurisdiction is a
new file, not a release. Every report cites each pack's id, version and SHA-256,
so any verdict can be reproduced or challenged later.

| Pack | Covers |
|---|---|
| `us_federal` | Lead-based paint (42 U.S.C. 4852d), FIRPTA (26 U.S.C. 1445), RESPA/TRID settlement costs, Fair Housing language |
| `ca_residential` | Transfer Disclosure Statement, Natural Hazard Disclosure, Megan's Law notice, **documentary transfer tax**, Mello-Roos, supplemental tax, detectors, water fixtures |
| `core_contract` | Parties, legal description, price, signatures with dates, closing, earnest money, contingencies |

Seven deterministic check types, chosen for what actually goes wrong:

- `any_phrase` / `all_phrases` — required language present
- `absent_phrase` / `prohibited_regex` — **language that must not be there**: a
  purported waiver of a non-waivable disclosure, discriminatory preference,
  an as-is clause disclaiming a statutory duty
- `numeric_near` — a value near an anchor. `Documentary Transfer Tax: $______`
  contains every phrase a naive checker looks for and **discloses nothing**;
  this reports the blank as its own distinct finding
- `signature_block` — structural: a labelled ruled line, `/s/`, or `X____`, with
  an optional date line. Layout is a fact; asking a model to judge it invites a
  confident answer about something it cannot see
- `cross_reference` — a disclosure incorporated by reference is only disclosed
  if the reference exists

`lca explain FED-LEAD-001` shows exactly how any requirement is checked.

Where a statute prescribes **verbatim** wording — California's Megan's Law notice
under Civ. Code 2079.10a — exact matching is not a crude approximation of the
requirement, it *is* the requirement. The demo contract paraphrases that notice,
and the paraphrase is correctly reported as a critical failure.

---

## Bugs this build caught

Worth listing, because each one is a class of error that would have shipped as a
plausible-looking report:

1. **LlamaIndex's own character offsets were wrong for 14 of 24 nodes** (at any
   overlap setting). Its post-processing walks one monotonically advancing cursor
   across a node list interleaving three chunk sizes, so finer nodes behind the
   cursor resolve to the wrong occurrence. Since all provenance rests on
   `text[start:end] == node.get_content()`, spans are now recomputed with a
   cursor **per hierarchy level** and verified; anything still unverifiable is
   dropped, because a wrong page number on a legal finding is worse than none.
2. **A false positive on a clean contract.** A prohibited-language rule was
   written as a positive `regex` check, so "pattern did not match" — the *good*
   outcome — was scored as a failure. Now a separate `prohibited_regex` type,
   because the two report completely differently.
3. **An over-loose phrase.** `"special tax"` as evidence of a Mello-Roos
   disclosure matched the section heading `TRANSFER AND SPECIAL TAXES` on a
   contract with no such disclosure at all. Tightened to the statutory form name.
4. **A price that couldn't be read across a line break** — the regex excluded
   newlines, and templates wrap between the label and the figure constantly.
5. **Two tests that passed for the wrong reason**: they quoted the *compliant*
   sample while testing the *defective* one, so the quote failed verification and
   the test exercised the "unverified" branch instead of the critical-cannot-be-
   cleared branch it was named after.

---

## Testing

```bash
make test     # 119 passed, 1 skipped
make lint
```

The deterministic layer is held to an exact contract on the sample contracts:

- **zero false positives** on the compliant agreement (all 19 pass)
- **all 11 seeded defects found** on the defective one, **and nothing else**

`sampledata.SEEDED_DEFECTS` names each planted defect and the requirement that
should catch it, so the assertion is not "it found something" but "it found
exactly these."

The merge policy is tested cell by cell, including cases a live model would
rarely produce — a confident `satisfied` backed entirely by fabricated quotes,
every API failure mode, a refusal. The semantic path is exercised offline from
recorded reviews through the cache, so safety-critical merge logic is tested
against real output shapes with no network call and no bill.

---

## CLI

```bash
lca doctor                      # credentials, packs, what will run
lca policy                      # the merge policy table
lca packs                       # loaded packs with checksums
lca explain CA-MEGAN-001        # how one requirement is checked
lca samples                     # write the two sample agreements
lca audit agreement.pdf         # audit; writes JSON + Markdown
lca audit a.pdf --offline       # deterministic only, explicitly
lca audit a.pdf --packs us_federal core_contract
lca audit a.pdf --json-only     # machine-readable to stdout
```

## Using the AI layer

No credential is required to run anything above. To enable semantic review:

```bash
export ANTHROPIC_API_KEY=sk-ant-...     # or: ant auth login
lca doctor                              # confirms it will run
```

Reviews are cached on disk by content hash (model + prompt + requirement), so
re-auditing after fixing one clause re-reviews one requirement, and the same
contract reproduces the same report rather than a differently worded one. `lca
audit` prints the token usage and an estimated cost at list price.

Two API behaviours are handled explicitly because both would otherwise cost a
requirement its second opinion silently: `stop_reason == "refusal"` is checked
before the content is read (a refusal returns HTTP 200), and the server-side
`fallbacks` parameter is enabled by default so a policy decline is retried on a
fallback model inside the same call.

## Layout

```
src/lca/
  config.py            paths, model settings, and the safety policy
  rules/schema.py      rule-pack model — 7 check types, strict validation
  rules/loader.py      load, validate, checksum
  rules/packs/*.yaml   the checklists
  ingest/loaders.py    PDF / DOCX / TXT, page by page
  ingest/normalize.py  the transformations above, recorded in the report
  ingest/parse.py      hierarchical nodes, verified spans, BM25 ranking
  ingest/outline.py    clause structure
  ingest/facts.py      document facts + fail-open applicability gates
  detect/              the deterministic engine, signatures, numeric-near
  ai/                  client probe, prompts, structured reviewer, cache
  audit/verify.py      verbatim quote verification
  audit/merge.py       the fail-safe policy   ← the heart
  audit/report.py      JSON + Markdown
  audit/runner.py      orchestration + the completeness assertion
tests/                 119 tests
```

## Licence

MIT
