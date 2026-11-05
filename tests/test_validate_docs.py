"""Test contract drift with synthetic schemas, identifiers, and request templates."""

from copy import deepcopy
import json
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch

from openapi_spec_validator import OpenAPIV31SpecValidator

from scripts.inspect_api import operation_document, request_template
from scripts.validate_docs import validate_project


PATH = "/events/{eventId}"
SPEC = {
    "openapi": "3.1.0",
    "info": {"title": "Synthetic API", "version": "1"},
    "servers": [{"url": "https://api.example.test"}],
    "security": [{"AppKey": []}],
    "paths": {
        PATH: {
            "parameters": [{"$ref": "#/components/parameters/EventId"}],
            "post": {
                "operationId": "queryEvent",
                "parameters": [
                    {"name": "page", "in": "query", "schema": {"type": "integer"}},
                    {"name": "X-Region", "in": "header", "required": True, "schema": {"type": "string"}},
                ],
                "requestBody": {"content": {"application/json": {"schema": {"$ref": "#/components/schemas/Lookup"}}}},
                "responses": {"200": {"$ref": "#/components/responses/Event"}},
            },
        }
    },
    "components": {
        "securitySchemes": {"AppKey": {"type": "apiKey", "in": "header", "name": "X-App-Key"}},
        "parameters": {"EventId": {"name": "eventId", "in": "path", "required": True, "schema": {"type": "integer"}}},
        "responses": {"Event": {"description": "Synthetic event", "content": {"application/json": {"schema": {"$ref": "#/components/schemas/Event"}}}}},
        "schemas": {
            "Lookup": {"type": "object", "required": ["ids"], "properties": {"ids": {"type": "array", "items": {"type": "integer"}}}},
            "Event": {"type": "object", "properties": {"id": {"type": "integer"}, "related": {"$ref": "#/components/schemas/Event"}}},
            "Unused": {"type": "string"},
        },
    },
}
ENTRY = {
    "operationId": "queryEvent", "method": "post", "path": PATH, "server": "https://api.example.test",
    "summary": "Query a synthetic event", "pathValues": {"eventId": "${EVENT_ID}"},
    "query": {"page": 1}, "headers": {"X-Region": "TEST", "X-App-Key": "${APP_KEY}", "Accept": "application/json"},
    "body": {"ids": ["${EVENT_ID}"]}, "contractBasis": "synthetic", "notes": "",
}
CATALOG = {
    "spec": "openapi.json",
    "variables": {"EVENT_ID": {"type": "integer"}, "APP_KEY": {"type": "string"}},
    "operations": [ENTRY],
}
CLIENT = {
    "schemaVersion": 2, "observedOpenApi": "openapi.json", "observedCatalog": "catalog.json",
    "endpoints": [{"id": "queryEvent", "method": "POST", "path": PATH,
                   "host": "https://api.example.test", "contractBasis": "standalone_replayed"}],
}


class ContractTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(__file__).resolve().parent / "synthetic"
        self.spec = deepcopy(SPEC)
        self.catalog = deepcopy(CATALOG)
        self.client = deepcopy(CLIENT)

    @property
    def entry(self):
        return self.catalog["operations"][0]

    def validate(self):
        documents = {"openapi.json": self.spec, "catalog.json": self.catalog, "client-contracts.json": self.client}
        with patch("scripts.validate_docs.read_json", side_effect=lambda path: deepcopy(documents[path.name])):
            return validate_project(self.root)

    def assert_failure(self, fragment):
        report = self.validate()
        self.assertTrue(any(fragment in error for error in report.errors), report.errors)

    def test_typed_templates_and_local_component_references(self):
        report = self.validate()
        self.assertEqual(report.errors, [])
        self.assertEqual((report.operations, report.catalog_requests, report.client_endpoints), (1, 1, 1))

    def test_missing_contract_is_reported(self):
        with patch("scripts.validate_docs.read_json", side_effect=ValueError("Cannot read JSON file")):
            self.assertIn("Cannot read JSON file", validate_project(self.root).errors[0])

    def test_wrong_body_type_and_missing_required_field(self):
        for body, error in (({"ids": ["wrong"]}, "not of type 'integer'"), ({}, "'ids' is a required property"), (None, "body template is required")):
            with self.subTest(body=body):
                self.entry["body"] = body
                self.assert_failure(error)

    def test_unused_broken_reference_is_rejected(self):
        self.spec["components"]["schemas"]["Unused"] = {"$ref": "#/components/schemas/Missing"}
        self.assert_failure("Broken reference")

    def test_remote_reference_is_rejected_before_library_resolution(self):
        self.spec["components"]["schemas"]["Unused"] = {"$ref": "https://example.invalid/schema.json"}
        with patch("scripts.validate_docs.OpenAPIV31SpecValidator") as validator:
            self.assert_failure("External reference")
            validator.assert_not_called()

    def test_catalog_routing_drift(self):
        for field, value, error in (
            ("operationId", "wrong", "operationId must match"), ("method", "get", "No matching documented"),
            ("path", "/missing", "No matching documented"), ("server", "https://wrong.example.test", "server does not match"),
        ):
            with self.subTest(field=field):
                self.catalog = deepcopy(CATALOG)
                self.entry[field] = value
                self.assert_failure(error)

    def test_missing_and_duplicate_catalog_operations(self):
        self.catalog["operations"] = []
        self.assert_failure("no valid catalog request")
        self.catalog["operations"] = [deepcopy(ENTRY), deepcopy(ENTRY)]
        self.assert_failure("Duplicate catalog operation")

    def test_placeholder_names_and_whole_value_requirement(self):
        for value, error in (("${UNKNOWN}", "Undeclared template variable"), ("prefix-${EVENT_ID}", "whole JSON value")):
            with self.subTest(value=value):
                self.entry["pathValues"]["eventId"] = value
                self.assert_failure(error)

    def test_placeholder_type_is_checked_against_schema(self):
        self.catalog["variables"]["EVENT_ID"]["type"] = "string"
        self.assert_failure("not of type 'integer'")

    def test_required_headers_are_case_insensitive(self):
        self.entry["headers"]["x-region"] = self.entry["headers"].pop("X-Region")
        self.assertEqual(self.validate().errors, [])
        self.entry["headers"].pop("x-region")
        self.assert_failure("Missing required header")

    def test_unknown_parameter_and_path_value_are_rejected(self):
        self.entry["query"]["unknown"] = 1
        self.assert_failure("Undocumented query parameter")
        self.entry["query"].pop("unknown")
        self.entry["pathValues"]["unknown"] = 1
        self.assert_failure("Undocumented path parameter")

    def test_capture_file_templates_are_rejected(self):
        self.entry["bodyFile"] = "captured.json"
        self.assert_failure("without capture file references")

    def test_source_manifest_requires_separate_evidence_levels(self):
        self.client["endpoints"][0]["contractBasis"] = "verified"
        self.assert_failure("contract basis")
        self.client["endpoints"][0]["contractBasis"] = "public_client_source_only"
        self.client["endpoints"][0]["id"] = "sourceOnly"
        self.assertEqual(self.validate().errors, [])
        self.client["endpoints"][0]["contractBasis"] = "standalone_replayed"
        self.assert_failure("does not match OpenAPI")

    def test_client_manifest_duplicate_and_routing_drift(self):
        self.client["endpoints"].append(deepcopy(self.client["endpoints"][0]))
        self.assert_failure("unique")
        self.client = deepcopy(CLIENT)
        self.client["endpoints"][0]["path"] = "/wrong"
        self.assert_failure("does not match OpenAPI")

    def test_inspector_retains_inheritance_and_transitive_references(self):
        before = deepcopy(self.spec)
        result = operation_document(self.spec, self.entry)
        OpenAPIV31SpecValidator(result).validate()
        self.assertEqual(result["servers"], self.spec["servers"])
        self.assertEqual(result["security"], self.spec["security"])
        self.assertEqual(result["paths"][PATH]["parameters"], self.spec["paths"][PATH]["parameters"])
        self.assertEqual(set(result["components"]["schemas"]), {"Event", "Lookup"})
        self.assertEqual(set(result["components"]["parameters"]), {"EventId"})
        self.assertEqual(set(result["components"]["responses"]), {"Event"})
        self.assertEqual(self.spec, before)

    def test_inspector_drops_other_operations(self):
        self.spec["paths"][PATH]["get"] = {"operationId": "other", "responses": {"200": {"description": "Other"}}}
        result = operation_document(self.spec, self.entry)
        self.assertNotIn("get", result["paths"][PATH])
        self.assertIn("post", result["paths"][PATH])

    def test_request_output_has_only_used_variable_definitions(self):
        self.catalog["variables"]["UNUSED"] = {"type": "boolean"}
        result = request_template(self.catalog, self.entry)
        self.assertEqual(set(result["variables"]), {"EVENT_ID", "APP_KEY"})
        self.assertEqual(result["body"], {"ids": ["${EVENT_ID}"]})

    def test_cli_list_request_and_invalid_arguments(self):
        inspector = Path(__file__).resolve().parents[1] / "scripts" / "inspect_api.py"
        def run(*args):
            return subprocess.run([sys.executable, "-B", str(inspector), *args],
                                  text=True, capture_output=True)
        listing = run()
        self.assertEqual(listing.returncode, 0, listing.stderr)
        self.assertIn("getMarketPrices", listing.stdout)
        request = run("getMarketPrices", "--request")
        self.assertEqual(request.returncode, 0, request.stderr)
        self.assertEqual(json.loads(request.stdout)["body"], {"marketIds": ["${MARKET_ID}"]})
        for args in (("--request",), ("unknown",), ("getMarketPrices", "--example")):
            with self.subTest(args=args):
                self.assertEqual(run(*args).returncode, 2)


if __name__ == "__main__":
    unittest.main()
