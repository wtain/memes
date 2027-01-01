# Archived documents and scripts

Documents that no longer describe the system, and scripts that are no longer used, are deleted from the tree. Git history is the archive; there is no `archive/` folder.

All files removed by the December 2026 cleanup exist at commit `f3c4d5d5` (tag `docs-archive-2026-12`):

```sh
git show f3c4d5d5:documents/system.md                  # read one file
git ls-tree -r --name-only f3c4d5d5 docs/ documents/   # list what was there
```

Older documents (and code comments) may still name a removed path. Read it with the command above.

For a file deleted later (see "Closing an epic or a spec" in `CLAUDE.md`), find the commit that removed it and read the version before it:

```sh
git log --diff-filter=D --format=%h -1 -- <path>
git show <that-commit>^:<path>
```

## Removed scripts

Old experiments and one-off helpers, kept here in case one is useful again. They also exist at commit `f3c4d5d5`. To bring one back:

```sh
git restore --source=f3c4d5d5 -- batch/experimental/compare_dirs.py
python -m batch.experimental.compare_dirs        # from the repo root
```

They are restored as they were and are not maintained: most predate schema and API changes, and many have workstation paths hardcoded. **Read a script before running it**: some move files or write to the database.

| Script (`batch/experimental/`) | What it did | Changes files or data |
|---|---|---|
| `analyse_untagged_descriptions.py` | Word frequencies in the descriptions of untagged images | no |
| `assess_concepts.py` | Prints concept pairs whose embeddings are very similar | no |
| `check_unsorted.py` | Counts file names present both in a library folder and an unsorted folder | no |
| `clusterization.py` | HDBSCAN trial over the image embeddings | no |
| `compare_dirs.py` | Finds files of a directory that are not registered and lists similar images | no |
| `describe_image_example.py` | Asks Ollama `llava` for a JSON description of two sample images | no |
| `discover.py` | Matches OCR text against a hand-written band keyword list | no |
| `download_images_selenium.py` | Downloads Google Images results with Selenium | downloads files |
| `embed.py` | Scores images against a list of CLIP text labels; needs `embeddingutils/embeddings.py` | **writes to the database** |
| `find_duplicates.py` | Groups near-identical images by embedding distance | **renames library files** |
| `find_new_images.py` | Moves files of `BASE_PATH` that have no database row into `moved/` | **moves library files** |
| `ollama_describe_images.py` | Runs the YOLO animal and object detector over all images | no |
| `register_images.py` | Unfinished: lists registered file names | no |

Removed with the legacy rules engine; they exist at commit `f89c4f3b` (restore the same way, with `--source=f89c4f3b`). The spot checks need `rules/engine.py`, which is removed too.

| File | What it did |
|---|---|
| `rules/engine.py`, `tests/rules/test_engine.py` | The old regex/substring tagging engine and its tests |
| `batch/experimental/detect_embeddings.py` | Scored one image (hardcoded workstation path) against CLIP text labels with `transformers`; at commit `f5cd7330` |
| `batch/tools/convert_rules.py` | One-off converter of `rules.general.json` into the YAML tagging files |
| `batch/tools/spot_check_{band,burzum,losses,mem,metal_losses}.py` | Compared the old engine with `ConceptTagger` on single words |

| Other file | What it did |
|---|---|
| `embeddingutils/embeddings.py` | CLIP text-label scorer used by `embed.py` |
| `Storage/create_db_from_models.py` | Created the tables straight from the models; use Alembic instead |
