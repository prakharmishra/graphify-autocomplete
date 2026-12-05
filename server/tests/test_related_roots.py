"""Related project graphs: config resolution and cross-repo retrieval."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from graphify_autocomplete_server.app import AutocompleteAgent
from graphify_autocomplete_server.config import (
    ServerConfig,
    load_workspace_overrides,
    resolve_related_roots,
)
from graphify_autocomplete_server.graph_query import RetrievedGraphContext
from graphify_autocomplete_server.intent_reader import IntentContext
from graphify_autocomplete_server.prompt_builder import build_prompt
from graphify_autocomplete_server.protocol import CompletionRequest


def _write_json(path: Path, payload: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload), encoding="utf-8")


def _order_service_graph() -> dict:
    return {
        "nodes": [
            {
                "id": "CreateOrderRequest",
                "label": "CreateOrderRequest",
                "type": "class",
                "source_file": "src/CreateOrderRequest.java",
                "line": 12,
                "summary": "Order creation payload",
            },
            {
                "id": "amount",
                "label": "amount",
                "type": "field",
                "source_file": "src/CreateOrderRequest.java",
                "line": 18,
                "summary": "int amount",
            },
            {
                "id": "HealthStatus",
                "label": "HealthStatus",
                "type": "class",
                "source_file": "src/HealthStatus.java",
                "line": 3,
                "summary": "Service health probe",
            },
        ],
        "links": [
            {
                "source": "CreateOrderRequest",
                "target": "amount",
                "relation": "has_field",
                "confidence": "EXTRACTED",
            }
        ],
    }


def _frontend_graph() -> dict:
    return {
        "nodes": [
            {
                "id": "CheckoutButton",
                "label": "CheckoutButton",
                "type": "class",
                "source_file": "src/CheckoutButton.ts",
                "line": 1,
                "summary": "Checkout button component",
            }
        ],
        "links": [],
    }


def _completion(workspace: Path) -> CompletionRequest:
    return CompletionRequest(
        workspace_root=str(workspace),
        file_path="src/CreateOrderRequest.ts",
        language="typescript",
        prefix="export class CreateOrderRequest {\n  ",
        suffix="\n}",
    )


class RelatedRootResolutionTest(unittest.TestCase):
    def test_merges_shared_local_and_env_and_skips_duplicates(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            frontend = root / "frontend"
            frontend.mkdir()
            order = root / "order-service"
            order.mkdir()
            gateway = root / "api-gateway"
            gateway.mkdir()
            _write_json(
                frontend / ".graphify-autocomplete.json",
                {
                    "related_roots": [
                        "../order-service",
                        {"path": str(frontend), "name": "self"},
                    ]
                },
            )
            _write_json(
                frontend / ".graphify-autocomplete.local.json",
                {
                    "graphify_dir": "custom-out",
                    "related_roots": [
                        "../order-service",
                        {"path": "../api-gateway", "name": "gateway", "graphify_dir": "docs/graph"},
                    ],
                },
            )

            overrides = load_workspace_overrides(frontend)
            self.assertEqual(overrides["graphify_dir"], "custom-out")
            resolved = resolve_related_roots(
                frontend,
                overrides,
                extra_paths=("../order-service", str(gateway)),
                default_graphify_dir="graphify-out",
            )
            labels = [item.label for item in resolved]
            self.assertEqual(labels, ["order-service", "gateway"])
            self.assertEqual(resolved[0].path, order.resolve())
            self.assertEqual(resolved[0].graphify_dir, "custom-out")
            self.assertEqual(resolved[1].path, gateway.resolve())
            self.assertEqual(resolved[1].graphify_dir, "docs/graph")


class RelatedContextTest(unittest.TestCase):
    def _make_repos(self, root: Path, related: bool) -> Path:
        frontend = root / "frontend"
        order = root / "order-service"
        _write_json(frontend / "graphify-out" / "graph.json", _frontend_graph())
        _write_json(order / "graphify-out" / "graph.json", _order_service_graph())
        if related:
            _write_json(
                frontend / ".graphify-autocomplete.json",
                {"related_roots": ["../order-service"]},
            )
        return frontend

    def test_without_related_roots_omits_sibling_type(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            frontend = self._make_repos(Path(raw), related=False)
            agent = AutocompleteAgent(ServerConfig(provider="mock"))
            result = agent.inspect_context(_completion(frontend))
            related = result["retrieved_related"]["rendered_text"]
            local = result["retrieved_graph"]["rendered_text"]
            self.assertEqual(result["related_roots"], [])
            self.assertEqual(related, "")
            self.assertNotIn("amount", local)
            self.assertNotIn("CreateOrderRequest", local)

    def test_related_root_includes_class_and_field(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            frontend = self._make_repos(Path(raw), related=True)
            agent = AutocompleteAgent(ServerConfig(provider="mock"))
            result = agent.inspect_context(_completion(frontend))
            rendered = result["retrieved_related"]["rendered_text"]
            self.assertEqual(len(result["related_roots"]), 1)
            self.assertTrue(result["related_roots"][0]["graphify_available"])
            self.assertIn("order-service", rendered)
            self.assertIn("CreateOrderRequest", rendered)
            self.assertIn("amount", rendered)
            self.assertNotIn("HealthStatus", rendered)
            self.assertIn("order-service: CreateOrderRequest", result["retrieved_related"]["nodes"])
            self.assertIn("order-service: amount", result["retrieved_related"]["nodes"])

    def test_missing_related_root_does_not_fail(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            frontend = Path(raw) / "frontend"
            _write_json(frontend / "graphify-out" / "graph.json", _frontend_graph())
            _write_json(
                frontend / ".graphify-autocomplete.json",
                {"related_roots": ["../does-not-exist"]},
            )
            agent = AutocompleteAgent(ServerConfig(provider="mock"))
            result = agent.inspect_context(_completion(frontend))
            self.assertEqual(len(result["related_roots"]), 1)
            self.assertFalse(result["related_roots"][0]["graphify_available"])
            self.assertEqual(result["related_roots"][0]["nodes"], 0)
            self.assertEqual(result["retrieved_related"]["rendered_text"], "")

    def test_env_related_root_is_used_without_config_file(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            frontend = root / "frontend"
            _write_json(frontend / "graphify-out" / "graph.json", _frontend_graph())
            _write_json((root / "order-service") / "graphify-out" / "graph.json", _order_service_graph())
            agent = AutocompleteAgent(
                ServerConfig(provider="mock", related_roots_env=("../order-service",))
            )
            result = agent.inspect_context(_completion(frontend))
            self.assertIn("CreateOrderRequest", result["retrieved_related"]["rendered_text"])
            health = agent.health()
            info = health["workspaces"][str(frontend.resolve())]
            self.assertEqual(info["related_roots"][0]["nodes"], 3)


class RelatedPromptTest(unittest.TestCase):
    def test_prompt_includes_related_section(self) -> None:
        req = CompletionRequest(
            workspace_root="/tmp/frontend",
            file_path="src/CreateOrderRequest.ts",
            prefix="export class CreateOrderRequest {\n  ",
            suffix="\n}",
            language="typescript",
        )
        built = build_prompt(
            req=req,
            graph_ctx=RetrievedGraphContext(rendered_text="local graph"),
            intent_ctx=IntentContext(found=False),
            related_ctx=RetrievedGraphContext(
                rendered_text="order-service: `CreateOrderRequest` (class)"
            ),
        )
        self.assertIn("## Related Project Graphs", built.user_prompt)
        self.assertIn("CreateOrderRequest", built.user_prompt)
        self.assertIn("related project graph", built.system_prompt)


if __name__ == "__main__":
    unittest.main()
