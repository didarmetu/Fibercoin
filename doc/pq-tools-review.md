# Optional tools: internal review and draft release notes

This is an internal source review, not an independent cryptographic audit
or approval for production key custody.

## Changes
- Convert JSON parser recursion errors into clean invalid-vault errors.
- Validate all archive metadata before reading any member contents.
- Accept only stored/DEFLATE compression.
- Preserve trusted-commit comparison and no-extraction verification.
- No vault-format, daemon or public-consensus changes.

## Validation
Five regression tests cover these changes. All 50 development tests passed
locally. All 50 tests also passed on the user's Mac. Manually selected CI remains pending.
Earlier 45-test results apply to the previous source version.

## Release checklist
- [x] Optional runtime has no node/RPC/transaction commands.
- [x] Encrypted storage, recovery and no-overwrite checks implemented.
- [x] Committed-source packaging and verification implemented.
- [x] Input-hardening tests passed locally.
- [x] New 50-test suite passed on the user's Mac.
- [ ] Release CI manually requested and reviewed when appropriate.
- [ ] New candidate rebuilt from the committed hardening changes.
- [ ] Independent storage-format, dependency and operational review.
- [ ] Publisher authentication and public version/tag selected.
- [ ] Public distribution authorized.

## Draft announcement — not published
Fibercoin PQ optional offline tools provide encrypted ML-DSA-44 key storage,
public-key export, backup/restore, recovery verification and passphrase changes
for macOS/Linux. They run separately from Fibercoin and change no network
consensus rules. These keys are not FBC addresses, do not control existing FBC,
and do not provide on-chain quantum protection. This is a review candidate,
not an independently audited custody product.

Historical tags remain unchanged. Native PQ/spork development stays separate.
