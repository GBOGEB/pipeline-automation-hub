# Master input

The presentations in `master_input/` are **generic twins**. They keep the slide count, the kinds and nesting of shapes, table sizes, word counts and notes of the real decks, and none of their content. Words come from a fixed list; pictures are one grey placeholder; shapes stand on a plain grid.

- Use them to test parsers, converters and dashboards. They say nothing about the real systems.
- The real decks are kept privately. `outputs/` and `PROCESSING_MANIFEST.json` are the record of the run on the real decks in September 2025, so the hashes there are those of the originals.
- To run the pipeline on the real decks, use a folder outside this repository: `python scripts/run_processing.py --input-dir <originals> --output-dir <folder>`.
- To rebuild after a change: `python scripts/generic_presentations.py --from <originals> --write`. CI refuses real slides here.
