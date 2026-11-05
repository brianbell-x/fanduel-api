# FanDuel Sportsbook API

An unofficial, reusable reference for FanDuel Sportsbook web APIs is provided. Twenty data and quote operations are described in OpenAPI 3.1, together with request templates and an offline inspector. The contracts were reverse engineered from NJ web traffic and selected direct replays. Official support or current availability is not implied.

## Usage

Python 3.11 or later is recommended. Only the standard library is required by the inspector:

```sh
python scripts/inspect_api.py
python scripts/inspect_api.py getMarketPrices
python scripts/inspect_api.py getMarketPrices --request
```

Operation names are listed by the first command. A standalone OpenAPI slice, including inherited routing, security, and referenced components, is emitted by the second. A request template and its variable types are emitted by the third. No requests are sent, and no environment variables or credentials are read.

Whole-value `${NAME}` placeholders must be replaced using the JSON types declared in the emitted `variables` object. Numeric selection and event IDs must therefore be supplied as numbers where specified. Market IDs must be preserved as opaque strings. Current IDs should be obtained through discovery; fixed hosts and region defaults are scoped to NJ.

## Contracts

- [openapi.json](openapi.json): observed operations, parameters, request schemas, and permissive response schemas.
- [catalog.json](catalog.json): operation routing and typed request templates.
- [client-contracts.json](client-contracts.json): separately classified source-derived quote, placement, and personal-history contracts.

League events are discovered with `getContentPage`; event markets are loaded with `getEventPage`; prices are refreshed with `getMarketPrices`. Price rows are joined by market ID and runner identity, including selection ID and handicap where applicable. Quote serialization is described separately.

Response schemas were inferred from limited observations. Unknown response fields are permitted; universal requiredness, rate limits, and regional compatibility were not established. Both combinations and failures can be returned in quote responses, so each requested combination must be checked. Placement and authenticated account-history calls were not executed. Public historical-odds access was not established. Captured responses and private data are not included.

## Validation

Dependencies are required only for offline validation and tests:

```sh
python -m pip install -r requirements-dev.txt
python scripts/validate_docs.py
python -m unittest discover -s tests -v
```

Local references, catalog coverage, typed request templates, and client-manifest consistency are checked. Synthetic regression tests are used; live service behavior is not verified by these checks.
