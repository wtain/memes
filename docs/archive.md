# Archived documents

Documents that no longer describe the system are deleted from the tree. Git history is the archive; there is no `archive/` folder.

All files removed by the December 2026 cleanup exist at commit `f3c4d5d5` (tag `docs-archive-2026-12`):

```sh
git show f3c4d5d5:documents/system.md                  # read one file
git ls-tree -r --name-only f3c4d5d5 docs/ documents/   # list what was there
```

Older documents (and code comments) may still name a removed path. Read it with the command above.
