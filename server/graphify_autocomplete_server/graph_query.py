"""Fast local retriever over Graphify knowledge graphs and generated docs."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable, Optional

from .graphify_reader import (
    DocumentSection,
    GraphEdge,
    GraphNode,
    GraphifySnapshot,
    normalize_rel_path,
    tokenize_identifiers,
)


@dataclass
class RetrievedGraphContext:
    """Structured context extracted from Graphify artifacts for one completion."""

    file_nodes: list[GraphNode] = field(default_factory=list)
    neighbor_nodes: list[GraphNode] = field(default_factory=list)
    relevant_edges: list[GraphEdge] = field(default_factory=list)
    god_nodes: list[GraphNode] = field(default_factory=list)
    doc_excerpts: list[DocumentSection] = field(default_factory=list)
    docs_used: list[str] = field(default_factory=list)
    communities_matched: list[str] = field(default_factory=list)
    rendered_text: str = ""


def _format_node(node: GraphNode) -> str:
    loc = node.source_file
    if loc and node.line:
        loc = f"{loc}:{node.line}"
    parts = [f"- `{node.label}` ({node.kind})"]
    if loc:
        parts.append(f"[{loc}]")
    if node.community:
        parts.append(f"community={node.community}")
    if node.summary:
        summary = node.summary.replace("\n", " ")[:140]
        parts.append(f"— {summary}")
    return " ".join(parts)


def _format_edge(edge: GraphEdge, nodes_by_id: dict[str, GraphNode]) -> str:
    src = nodes_by_id.get(edge.source)
    dst = nodes_by_id.get(edge.target)
    src_name = src.label if src else edge.source
    dst_name = dst.label if dst else edge.target
    dst_file = f" ({dst.source_file})" if dst and dst.source_file else ""
    return f"- {src_name} --[{edge.relation} | {edge.confidence}]--> {dst_name}{dst_file}"


class GraphRetriever:
    """Retrieves relevant nodes, relationships, and doc sections for a cursor."""

    def retrieve(
        self,
        snapshot: GraphifySnapshot,
        file_path: str,
        prefix: str,
        suffix: str = "",
        intent_tokens: Iterable[str] = (),
        max_chars: int = 6000,
    ) -> RetrievedGraphContext:
        if not snapshot.available:
            return RetrievedGraphContext(
                rendered_text="(No graphify-out/ directory found in workspace.)"
            )

        rel_file = normalize_rel_path(file_path, snapshot.workspace_root)
        basename = Path(rel_file).name if rel_file else ""

        # 1. Seed nodes from the active file
        file_nodes = list(snapshot.nodes_by_file.get(rel_file, ()))
        if not file_nodes and basename:
            # Fallback match if graphify stored a slightly different prefix
            file_nodes = [
                n
                for n in snapshot.nodes_by_basename.get(basename, ())
                if not rel_file or n.source_file.endswith(rel_file) or rel_file.endswith(n.source_file)
            ]

        # 2. Seed nodes from tokens near cursor + active task/goal tokens
        tail_prefix = "\n".join(prefix.splitlines()[-40:])
        head_suffix = "\n".join(suffix.splitlines()[:15])
        cursor_tokens = tokenize_identifiers(f"{tail_prefix}\n{head_suffix}")
        query_tokens = list(dict.fromkeys([*cursor_tokens, *intent_tokens]))

        token_scores: dict[str, int] = {}
        node_lookup_scores: dict[str, float] = {}

        for idx, tok in enumerate(query_tokens[:60]):
            token_scores[tok] = max(1, 5 - (idx // 12))
            for node in snapshot.nodes_by_token.get(tok, ())[:12]:
                # Exact label match gets a strong boost
                bonus = 4.0 if node.label.lower() == tok else 1.5
                node_lookup_scores[node.id] = node_lookup_scores.get(node.id, 0.0) + bonus

        for fn in file_nodes:
            node_lookup_scores[fn.id] = node_lookup_scores.get(fn.id, 0.0) + 10.0

        ranked_seeds = sorted(
            node_lookup_scores.items(), key=lambda kv: kv[1], reverse=True
        )[:18]
        seed_ids = [nid for nid, _ in ranked_seeds]

        # 3. Expand 1-hop relationships from seed nodes
        seen_edges: set[tuple[str, str, str]] = set()
        relevant_edges: list[GraphEdge] = []
        neighbor_ids: dict[str, float] = {}

        for sid in seed_ids:
            for edge in snapshot.outgoing.get(sid, ()):
                key = (edge.source, edge.target, edge.relation)
                if key not in seen_edges:
                    seen_edges.add(key)
                    relevant_edges.append(edge)
                    score = 3.0 if edge.confidence == "EXTRACTED" else 1.5
                    neighbor_ids[edge.target] = neighbor_ids.get(edge.target, 0.0) + score
            for edge in snapshot.incoming.get(sid, ()):
                key = (edge.source, edge.target, edge.relation)
                if key not in seen_edges:
                    seen_edges.add(key)
                    relevant_edges.append(edge)
                    score = 2.5 if edge.confidence == "EXTRACTED" else 1.2
                    neighbor_ids[edge.source] = neighbor_ids.get(edge.source, 0.0) + score

        # Sort edges prioritizing current file and EXTRACTED confidence
        file_node_ids = {n.id for n in file_nodes}
        relevant_edges.sort(
            key=lambda e: (
                e.source in file_node_ids or e.target in file_node_ids,
                e.confidence == "EXTRACTED",
                e.weight,
            ),
            reverse=True,
        )
        relevant_edges = relevant_edges[:24]

        neighbor_nodes: list[GraphNode] = []
        for nid, _ in sorted(neighbor_ids.items(), key=lambda kv: kv[1], reverse=True):
            if nid in file_node_ids:
                continue
            node = snapshot.nodes_by_id.get(nid)
            if node is not None:
                neighbor_nodes.append(node)
            if len(neighbor_nodes) >= 14:
                break

        # Also include top token-matched external nodes not yet listed
        seen_nids = file_node_ids | {n.id for n in neighbor_nodes}
        for nid in seed_ids:
            if len(neighbor_nodes) >= 18:
                break
            if nid not in seen_nids:
                node = snapshot.nodes_by_id.get(nid)
                if node is not None:
                    neighbor_nodes.append(node)
                    seen_nids.add(nid)

        communities_matched = sorted(
            {
                n.community
                for n in [*file_nodes, *neighbor_nodes]
                if n.community
            }
        )

        # 4. Score and select relevant sections across ALL Graphify docs (GRAPH_REPORT.md, wiki/*.md, obsidian/*.md)
        doc_candidates: list[tuple[float, DocumentSection]] = []
        query_tok_set = set(query_tokens)
        file_stem = Path(rel_file).stem.lower() if rel_file else ""
        community_tokens = {c.lower() for c in communities_matched}

        for doc_path, doc in snapshot.documents.items():
            is_report = doc_path.upper() == "GRAPH_REPORT.MD"
            for sec in doc.sections:
                if not sec.content:
                    continue
                overlap = len(sec.tokens & query_tok_set)
                score = float(overlap) * 2.0
                if is_report:
                    score += 1.5
                    heading_low = sec.heading.lower()
                    if any(k in heading_low for k in ("god node", "summary", "overview", "architecture")):
                        score += 2.0
                if file_stem and (file_stem in sec.tokens or file_stem in doc_path.lower()):
                    score += 4.0
                if rel_file and rel_file.lower() in sec.content.lower():
                    score += 5.0
                if community_tokens and any(
                    f"community_{c}" in doc_path.lower() or c in sec.heading.lower()
                    for c in community_tokens
                ):
                    score += 3.5
                if score > 0:
                    doc_candidates.append((score, sec))

        doc_candidates.sort(key=lambda item: item[0], reverse=True)
        selected_docs: list[DocumentSection] = []
        seen_doc_keys: set[tuple[str, str]] = set()
        for _, sec in doc_candidates:
            key = (sec.doc_path, sec.heading)
            if key in seen_doc_keys:
                continue
            seen_doc_keys.add(key)
            selected_docs.append(sec)
            if len(selected_docs) >= 6:
                break

        docs_used = sorted({sec.doc_path for sec in selected_docs})
        god_nodes = snapshot.god_nodes[:6]

        rendered = self._render_context(
            snapshot=snapshot,
            rel_file=rel_file,
            file_nodes=file_nodes[:12],
            neighbor_nodes=neighbor_nodes,
            relevant_edges=relevant_edges,
            god_nodes=god_nodes,
            doc_excerpts=selected_docs,
            max_chars=max_chars,
        )

        return RetrievedGraphContext(
            file_nodes=file_nodes[:12],
            neighbor_nodes=neighbor_nodes,
            relevant_edges=relevant_edges,
            god_nodes=god_nodes,
            doc_excerpts=selected_docs,
            docs_used=docs_used,
            communities_matched=communities_matched,
            rendered_text=rendered,
        )

    def _render_context(
        self,
        snapshot: GraphifySnapshot,
        rel_file: str,
        file_nodes: list[GraphNode],
        neighbor_nodes: list[GraphNode],
        relevant_edges: list[GraphEdge],
        god_nodes: list[GraphNode],
        doc_excerpts: list[DocumentSection],
        max_chars: int,
    ) -> str:
        blocks: list[str] = []

        if file_nodes:
            lines = [f"### Symbols in `{rel_file}`"]
            lines.extend(_format_node(n) for n in file_nodes)
            blocks.append("\n".join(lines))

        if neighbor_nodes:
            lines = ["### Related Codebase Nodes (Graphify 1-hop / Query Match)"]
            lines.extend(_format_node(n) for n in neighbor_nodes)
            blocks.append("\n".join(lines))

        if relevant_edges:
            lines = ["### Graph Relationships"]
            lines.extend(_format_edge(e, snapshot.nodes_by_id) for e in relevant_edges)
            blocks.append("\n".join(lines))

        if doc_excerpts:
            lines = ["### Relevant Graphify Documentation (`GRAPH_REPORT.md` / `wiki/`)"]
            for sec in doc_excerpts:
                snippet = sec.content.strip()
                if len(snippet) > 650:
                    snippet = snippet[:647] + "..."
                lines.append(f"[{sec.doc_path} :: {sec.heading}]\n{snippet}")
            blocks.append("\n\n".join(lines))

        if god_nodes:
            lines = ["### Core Architectural Hubs (God Nodes)"]
            lines.extend(_format_node(n) for n in god_nodes[:5])
            blocks.append("\n".join(lines))

        # Assemble within max_chars budget
        out_parts: list[str] = []
        used = 0
        for block in blocks:
            addition = block + "\n\n"
            if used + len(addition) <= max_chars:
                out_parts.append(block)
                used += len(addition)
            else:
                remaining = max_chars - used
                if remaining > 180:
                    out_parts.append(block[: remaining - 4] + "\n...")
                break

        return "\n\n".join(out_parts).strip()
