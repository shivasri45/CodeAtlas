"""Verify the gold evidence or run the four retrieval modes."""

import argparse
import asyncio
import json
from pathlib import Path
import sys

from backend.core.config import get_settings
from backend.core.database import AsyncSessionLocal, engine
from backend.evaluation.dataset import load_dataset, verify_evidence
from backend.evaluation.results import create_record, save_record
from backend.evaluation.runner import run_benchmark
from backend.llm import create_llm_provider
from backend.retrieval.embedder import SentenceTransformerEmbedder


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repository", action="append", default=[], metavar="NAME=PATH",
                        help="Use a local Git clone for this benchmark project")
    parser.add_argument("--verify-only", action="store_true", help="Hash-check labels and ancestry using local clones")
    parser.add_argument("--llm", action="store_true", help="Generate answers with the configured LLM provider")
    parser.add_argument("--output-dir", type=Path, help="Override the evaluation result directory")
    parser.add_argument("--top-k", type=int, default=5, choices=range(1, 13))
    options = parser.parse_args()
    dataset = load_dataset()
    paths = {}
    for value in options.repository:
        name, delimiter, path = value.partition("=")
        if not delimiter or not path or name not in dataset.repositories:
            parser.error("Repository overrides must use a known NAME=PATH")
        paths[name] = Path(path)
    if options.verify_only:
        if paths.keys() != dataset.repositories.keys():
            parser.error("Verification requires local clones for both benchmark repositories")
        await asyncio.to_thread(verify_evidence, dataset, paths)
        print(f"Verified {len(dataset.questions)} questions against pinned Git blobs")
        return

    provider = create_llm_provider() if options.llm else None
    embedder = SentenceTransformerEmbedder(get_settings().embedding_model)
    record = create_record("llm" if options.llm else "off", len(dataset.questions))
    try:
        async with AsyncSessionLocal() as db:
            result = await run_benchmark(
                db, AsyncSessionLocal, dataset, embedder, provider, options.top_k, paths,
                progress=lambda count: print(f"{count}/{len(dataset.questions)} checked", file=sys.stderr),
            )
    finally:
        await engine.dispose()
    record.update(result, status="completed", completed_questions=len(dataset.questions))
    output = save_record(record, options.output_dir)
    print(json.dumps({"output": str(output.resolve()), "modes": result["modes"]}, indent=2))


if __name__ == "__main__":
    asyncio.run(main())
