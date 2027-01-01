# Provenance: where a price comes from and how to check it

Each release is built from three kinds of commits. Knowing which one a field names tells you what you can check with it.

| Step | Commit or file | What it holds |
| --- | --- | --- |
| 1. Evidence | `reports/price-evidence/<provider_id>/<model_id>/<captured_at>.json` | What the official pages said when we looked: URL, HTTP status, SHA-256 of the page text, the passages the price was read from, and the change since the previous capture. |
| 2. Source commit | `data: prepare pricing source <snapshot id>` | Only `data/canonical/models.json` and that release's snapshot. These are the authoritative facts. |
| 3. Artifact commit | `data: publish pricing artifacts <snapshot id>` | Everything generated from step 2: `api/`, `huggingface/`, the Pricing V2 projection, price-change events. |

A file cannot contain the hash of the commit that holds it. That is why the metadata names the source commit (step 2) and the generated files are committed one step later (step 3).

## Fields in `api/v1/meta.json`

The repository copy, the GitHub Pages copy (`https://aicostbudget.github.io/ai-api-pricing-data/api/v1/meta.json`) and the Website's `pricing-meta.v1.json` carry the same values.

- `source_commit_sha`: the source commit (step 2). The canonical data at this commit is the data the release was built from.
- `generated_at`: the time of that source commit, in UTC. It is fixed by the commit and does not change when the files are rebuilt.
- `last_verified_at`: the most recent evidence capture time among the records.

Do not read generated files at the source commit. At that commit `api/`, `huggingface/` and the events file still hold the previous release. To cite a generated file, use the artifact commit:

```bash
git rev-list --reverse --ancestry-path --first-parent <source_commit_sha>..origin/main | head -n 1
```

## Check a release yourself

1. Read `source_commit_sha` and `generated_at` from the live `meta.json`.
2. Clone the repository and check out the artifact commit (the command above).
3. Confirm the artifact commit did not change the authoritative facts:
   `git diff <source_commit_sha> HEAD -- data/canonical/models.json` prints nothing.
4. Rebuild the public files from the committed identity and confirm they are unchanged:

   ```bash
   SOURCE_COMMIT_SHA=<source_commit_sha> python scripts/build.py --generated-at <generated_at>
   git status --porcelain -- api data
   ```

   No output means the committed `api/` and `data/` files are exactly what the build produces from this source commit.

The Pages workflow runs the same two checks before every deployment (`scripts/public_release_identity.py resolve` and `check-rebuild`) and refuses to publish when the rebuild differs from the committed files. The deployed `meta.json` is therefore the committed one.

## From a price to the page it came from

Historical captures were linked by filename. The legacy inventory preserves the original observations, including missing dates. A matching filename, model alias or shared URL does not approve any new date.

## Source governance

Run `python scripts/source_governance.py` from Dataset for an offline eligibility report. The report never fetches a URL or updates a date. Reasons overlap. A pass concerns evidence only. Existing lifecycle, access and default selection rules still apply.

1. Review the provider, exact URL, purpose and applicable terms. The registry scope digest binds each provider to its source IDs, URLs, source types and purposes. A provider default of `MANUAL_ONLY` queues human review. It grants no collection or redistribution rights. `BLOCKED` requires policy review before any grant. No wildcard, mirror, redirect or provider-wide grant is implied.
2. In `data/governance/source-policies.json`, reviewed grants use the exact registered URL as key. Record source_id, mode, storage (HASH_ONLY), public (NONE or METADATA_ONLY), basis (HTTPS), reviewer, reviewed_at and expires_at (UTC). AUTO_ALLOWED covers only the approved path. MANUAL_ONLY cannot initiate a request. No grants ship with the initial registry.
3. For an authorized check keep local capture metadata under the ignored `.local-price-evidence/` directory. Inspect each model, deployment, charge, tier boundary and condition against the primary material. A text match is only a warning signal. Record the SHA-256 of the capture file bytes and the real UTC capture time. Never publish raw captures. Independent reviewers must check the private file against that hash before approving the receipt. Public validation checks the approved digest without accessing the private file.
4. For a full timestamp-only refresh, review the candidate model and projected row in memory. Use `contract(model)` and `projection_contract(row)` for the digests. The positive fixture in `tests/test_source_governance.py` shows the exact receipt format. Each URL must identify its approved grant, source, UTC time, successful response, capture hash and complete record-to-charge map. Multiple pages can belong to one explicitly approved batch. The last capture determines the batch timestamp. A source retains its own capture time. Partial, mixed-date or disputed contracts remain in manual review.
5. The public receipt path is `data/governance/receipts/<digest(provider/model)>.json`. A separate policy review pins `approved_receipts[provider/model]` to `digest(receipt)`. This is a reviewed repository approval, not a digital signature. Never self-approve, automatically regenerate the legacy inventory, or amend evidence into a daily release. A pending receipt can only describe the same contract with its proposed verification dates. Price changes, new identities and other contract changes require separate review.
6. Run validation before preparing any release. Historical simulations may compute alternative effective dates in memory. The projection writer and validator check the approved evidence before public output. The immutable legacy inventory does not grant future collection rights.

## Known differences

- The Hugging Face `meta.json` has no commit field, and its `generated_at` is the artifact commit's time. Hugging Face commits are labelled with the GitHub artifact commit that published them.
- The 2026-10 research index on aicostbudget.com cites a source commit together with generated file paths such as `huggingface/prices.json`. Read at that commit, `huggingface/prices.json` holds the previous release. Use the artifact commit from the command above.

## Citing

Cite the source commit for the facts and the artifact commit for the generated file paths, together with the access date.
