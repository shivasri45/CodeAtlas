"""Check whether Evidence Chat retrieves the reviewed source lines for Python Q&A."""

import argparse
import json
from pathlib import Path
from statistics import median
from time import perf_counter

from backend.core.config import get_settings
from backend.core.workspace import snapshot_rows
from backend.evaluation.dataset import load_dataset, verify_evidence
from backend.impact.simulator import build_nx_graph_from_rows
from backend.ingestion.snapshot import SnapshotSource
from backend.retrieval.chunker import build_symbol_chunks
from backend.retrieval.context_builder import GraphRagContextBuilder
from backend.retrieval.embedder import EmbeddingUnavailableError, create_embedder
from backend.retrieval.hybrid_index import RepositoryHybridIndex
from backend.temporal.snapshots import _build_snapshots, _inspect_repository


def evaluate(model: str, clones: Path) -> dict:
    settings = get_settings()
    dataset = load_dataset()
    paths = {name: clones / name for name in dataset.repositories}
    verify_evidence(dataset, paths)
    embedder = create_embedder(settings, model)
    cache = settings.evaluation_storage_dir / "chat-indexes"
    results = []
    for name, path in paths.items():
        questions = [q for q in dataset.questions if q.repository == name and q.kind == "qa"]
        refs = list(dict.fromkeys(q.commit for q in questions))
        _, inventory = _inspect_repository(path, refs, settings)
        snapshots, _, _ = _build_snapshots(path, inventory, {}, settings)
        for sha, snapshot in snapshots.items():
            symbols, edges = snapshot_rows(name, snapshot)
            graph, _ = build_nx_graph_from_rows(symbols, edges)
            source = SnapshotSource(path, sha, settings.max_file_size_bytes)
            index = RepositoryHybridIndex.load(cache, name, sha, embedder)
            if index is None:
                chunks = build_symbol_chunks(symbols, edges, source=source)
                index = RepositoryHybridIndex.build(name, sha, chunks, embedder)
                index.save(cache)
            by_id = {chunk.symbol_id: chunk for chunk in index.chunks}
            for question in questions:
                if question.commit != sha:
                    continue
                started = perf_counter()
                hits = index.search_for_chat(question.question, settings.rag_top_k)
                context = GraphRagContextBuilder().build_context(
                    hits, graph, by_id, source=source, query=question.question,
                    max_context_tokens=settings.rag_max_context_tokens,
                )
                covered = all(
                    any(node.file_path == span.file_path and node.start_line <= span.start_line
                        and node.end_line >= span.end_line for node in context.selected_nodes)
                    for span in question.evidence
                )
                expected = {span.symbol_id for span in question.evidence}
                rank = next((i for i, hit in enumerate(hits, 1) if hit.chunk.symbol_id in expected), None)
                results.append({
                    "question": question.id, "first_correct_rank": rank, "all_lines_present": covered,
                    "retrieval_seconds": round(perf_counter() - started, 3),
                })
    return {
        "model": model, "questions": len(results), "top_k": settings.rag_top_k,
        "context_budget": settings.rag_max_context_tokens,
        "correct_first": sum(row["first_correct_rank"] == 1 for row in results),
        "all_lines_present": sum(row["all_lines_present"] for row in results),
        "median_retrieval_seconds": median(row["retrieval_seconds"] for row in results),
        "results": results,
    }


if __name__ == "__main__":
    import torch

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--clones", type=Path, required=True, help="Directory containing itsdangerous and markupsafe Git clones")
    parser.add_argument("--model", default=get_settings().embedding_model)
    args = parser.parse_args()
    torch.set_num_threads(2)
    try:
        print(json.dumps(evaluate(args.model, args.clones), indent=2))
    except EmbeddingUnavailableError as exc:
        parser.exit(1, f"{exc}\n")
