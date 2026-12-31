# Local input folder

Put your own `.pptx` files here to run `scripts/run_processing.py`, or pass `--input-dir`. Presentations are not kept in this repository:
Git ignores them, and `tests/test_no_tracked_office_files.py` fails if an Office file is committed anywhere.

CI uses sample files made by `mission-control/pipeline_runtime/sample_inputs.py`.
