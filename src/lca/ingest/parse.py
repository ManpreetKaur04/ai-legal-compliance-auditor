"""Hierarchical parsing with LlamaIndex, and deterministic context selection.

Why hierarchical: a compliance requirement is satisfied at *clause* scale, but
evidence needs to be pinned at *sentence* scale. A single chunk size cannot do
both - chunk coarsely and the cited quote drags in half a page; chunk finely and
a disclosure split across two chunks reads as absent from each of them.
``HierarchicalNodeParser`` gives all three levels at once with parent links, so
coarse nodes go to the model and fine nodes locate the evidence.

Why lexical retrieval rather than embeddings: the retrieval step has to be
reproducible. An embedding model is another network dependency, another source
of non-determinism, and another thing that can be unavailable at audit time -
and the whole point of this project is that the audit still completes when the
network does not. Scoring is BM25-style over the requirement's own phrases,
which are already written out in the rule pack.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass, field

from llama_index.core.node_parser import HierarchicalNodeParser, get_leaf_nodes, get_root_nodes
from llama_index.core.schema import BaseNode, Document, NodeRelationship

from lca.config import CFG, ParserConfig
from lca.ingest.normalize import NormalizedDocument
from lca.ingest.outline import Section, extract_sections, section_for_offset

_TOKEN = re.compile(r"[a-z0-9]+")
#: Words too common in conveyancing text to carry retrieval signal.
_STOP = frozenset(
    [
        "a",
        "an",
        "and",
        "any",
        "are",
        "as",
        "at",
        "be",
        "been",
        "by",
        "for",
        "from",
        "has",
        "have",
        "if",
        "in",
        "is",
        "it",
        "its",
        "of",
        "on",
        "or",
        "shall",
        "such",
        "that",
        "the",
        "their",
        "them",
        "then",
        "there",
        "these",
        "this",
        "to",
        "under",
        "upon",
        "was",
        "were",
        "which",
        "will",
        "with",
        "agreement",
        "buyer",
        "seller",
        "property",
        "parties",
        "party",
        "hereby",
        "herein",
        "hereof",
    ]
)


def tokenize(text: str) -> list[str]:
    return [t for t in _TOKEN.findall(text.lower()) if t not in _STOP and len(t) > 1]


def _depth(node: BaseNode, by_id: dict[str, BaseNode], limit: int = 12) -> int:
    """Distance from the coarsest tier, 0 for a root."""
    depth = 0
    current = node
    while depth < limit:
        rel = current.relationships.get(NodeRelationship.PARENT)
        if rel is None or rel.node_id not in by_id:
            return depth
        current = by_id[rel.node_id]
        depth += 1
    return depth


def compute_spans(text: str, nodes: list[BaseNode]) -> tuple[dict[str, tuple[int, int]], int]:
    """Locate every node in the document text, and verify each span.

    ``HierarchicalNodeParser`` populates ``start_char_idx`` itself, but on this
    corpus 14 of 24 nodes came back with offsets that did not satisfy
    ``text[start:end] == node.get_content()``. Its post-processing walks a single
    monotonically advancing cursor across a node list that interleaves three
    chunk sizes, so once the cursor runs ahead of a coarse node the finer nodes
    behind it resolve to the wrong occurrence.

    Every node's content *is* findable, so spans are recomputed here with a
    cursor per hierarchy level - within a level the nodes tile the document in
    order, which makes a monotonic search unambiguous. Anything that still fails
    verification is dropped rather than reported, because a wrong page number on
    a legal finding is worse than no page number.

    Returns the verified spans and the number of nodes whose offsets had to be
    repaired.
    """
    by_id = {n.node_id: n for n in nodes}
    levels: dict[int, list[BaseNode]] = {}
    for node in nodes:
        levels.setdefault(_depth(node, by_id), []).append(node)

    spans: dict[str, tuple[int, int]] = {}
    repaired = 0
    for _, group in sorted(levels.items()):
        cursor = 0
        for node in group:
            content = node.get_content()
            if not content:
                continue
            start = node.start_char_idx
            end = node.end_char_idx
            if start is None or end is None or text[start:end] != content:
                start = text.find(content, cursor)
                if start < 0:
                    start = text.find(content)
                if start < 0:
                    continue  # unlocatable: no provenance rather than wrong provenance
                end = start + len(content)
                repaired += 1
            spans[node.node_id] = (start, end)
            cursor = max(cursor, start + 1)
    return spans, repaired


@dataclass
class ParsedContract:
    """A normalised contract plus its node hierarchy and clause outline."""

    doc: NormalizedDocument
    nodes: list[BaseNode]
    leaves: list[BaseNode]
    roots: list[BaseNode]
    sections: list[Section]
    by_id: dict[str, BaseNode] = field(default_factory=dict)
    #: Verified {node_id: (start, end)}. Guaranteed: text[start:end] == content.
    spans: dict[str, tuple[int, int]] = field(default_factory=dict)
    #: How many parser-supplied offsets had to be recomputed.
    offset_repairs: int = 0
    #: Coarse-tier nodes, the ones sent to the model as context.
    context_tier: list[BaseNode] = field(default_factory=list)
    _df: Counter = field(default_factory=Counter)
    _tokens: dict[str, list[str]] = field(default_factory=dict)

    @property
    def text(self) -> str:
        return self.doc.text

    def node(self, node_id: str) -> BaseNode | None:
        return self.by_id.get(node_id)

    def parent_of(self, node: BaseNode) -> BaseNode | None:
        rel = node.relationships.get(NodeRelationship.PARENT)
        return self.by_id.get(rel.node_id) if rel else None

    def locate(self, start: int, end: int) -> dict[str, object]:
        """Human-facing provenance for a span: page, line and clause."""
        section = section_for_offset(self.sections, start)
        return {
            "start": start,
            "end": end,
            "page": self.doc.page_for_offset(start),
            "line": self.doc.line_for_offset(start),
            "section": section.label if section else None,
        }

    def span(self, node: BaseNode) -> tuple[int, int] | None:
        return self.spans.get(node.node_id)

    def nodes_containing(self, start: int, end: int) -> list[BaseNode]:
        """Leaf nodes overlapping a character span, using verified spans only."""
        out = []
        for n in self.leaves:
            bounds = self.spans.get(n.node_id)
            if bounds is None:
                continue
            if bounds[0] < end and start < bounds[1]:
                out.append(n)
        return out

    # ------------------------------------------------------------- retrieval
    def rank_nodes(self, query_terms: list[str], limit: int) -> list[BaseNode]:
        """BM25-style ranking of the coarse tier against requirement phrases."""
        terms = [t for t in query_terms if t]
        if not terms or not self.context_tier:
            return self.context_tier[:limit]

        n_docs = len(self.context_tier)
        avg_len = sum(len(self._tokens[n.node_id]) for n in self.context_tier) / max(n_docs, 1)
        k1, b = 1.5, 0.75

        scored: list[tuple[float, int, BaseNode]] = []
        for position, node in enumerate(self.context_tier):
            tokens = self._tokens[node.node_id]
            counts = Counter(tokens)
            length = len(tokens) or 1
            score = 0.0
            for term in terms:
                tf = counts.get(term, 0)
                if not tf:
                    continue
                df = self._df.get(term, 0) or 1
                idf = math.log(1 + (n_docs - df + 0.5) / (df + 0.5))
                score += idf * (tf * (k1 + 1)) / (tf + k1 * (1 - b + b * length / avg_len))
            # position breaks ties toward the front of the document, so an
            # identical run always returns identical context.
            scored.append((score, -position, node))

        scored.sort(key=lambda s: (s[0], s[1]), reverse=True)
        top = [node for score, _, node in scored if score > 0][:limit]
        # Never hand the model an empty context: fall back to document order.
        return top or self.context_tier[:limit]


def parse_contract(doc: NormalizedDocument, cfg: ParserConfig | None = None) -> ParsedContract:
    """Build the node hierarchy and clause outline for a normalised contract."""
    cfg = cfg or CFG.parser

    document = Document(text=doc.text, metadata={"source": doc.source_name})
    parser = HierarchicalNodeParser.from_defaults(
        chunk_sizes=list(cfg.chunk_sizes), chunk_overlap=cfg.chunk_overlap
    )
    nodes = parser.get_nodes_from_documents([document])

    by_id = {n.node_id: n for n in nodes}
    leaves = get_leaf_nodes(nodes)
    roots = get_root_nodes(nodes)

    # The coarse tier is whichever nodes have no parent-of-a-parent above them,
    # i.e. the roots produced by the largest chunk size. On a short document the
    # hierarchy can collapse to a single level, so fall back to all nodes.
    context_tier = roots if len(roots) > 1 else nodes

    spans, repairs = compute_spans(doc.text, nodes)
    tokens = {n.node_id: tokenize(n.get_content()) for n in nodes}
    df: Counter = Counter()
    for node in context_tier:
        df.update(set(tokens[node.node_id]))

    return ParsedContract(
        doc=doc,
        nodes=nodes,
        leaves=leaves,
        roots=roots,
        sections=extract_sections(doc.text),
        by_id=by_id,
        spans=spans,
        offset_repairs=repairs,
        context_tier=context_tier,
        _df=df,
        _tokens=tokens,
    )


__all__ = ["ParsedContract", "compute_spans", "parse_contract", "tokenize"]
