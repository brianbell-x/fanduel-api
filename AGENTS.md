# Agent instructions

- Read README.md and list operations with python scripts/inspect_api.py before changing a contract.
- Inspect only the required operation; use --request for its typed request template.
- Keep openapi.json, catalog.json, and client-contracts.json consistent when endpoints or request shapes change.
- Preserve inherited servers, parameters, security, and transitive component references in inspector output.
- Replace whole-value template placeholders with values of the declared JSON type; obtain current entity IDs through discovery.
- Preserve market IDs as opaque strings. Join price rows by marketId and runners by selectionId and handicap; never join by array position.
- Keep quote serialization separate from price joins. Preserve quote references, leg and group identities, features, limits, and extra charges.
- Inspect each requested quote combination and its failures; do not infer every outcome from HTTP status, top-level success, or the first combination.
- Keep source-derived contracts separate from observed OpenAPI operations. Preserve uncertainty about authentication, requiredness, regional routing, and empty-array item shapes.
- Preserve unknown response fields and optionality; do not derive closed enums or universal required fields from limited observations.
- Keep credentials, cookies, device identifiers, account data, captures, research output, virtualenvs, and caches out of source.
- Use synthetic fixtures and local references for offline tests. Do not issue live account mutations or wager requests during validation.
- Run python scripts/validate_docs.py and python -m unittest discover -s tests -v after changes.
- Use passive voice in persistent documentation and direct commands in agent instructions.
