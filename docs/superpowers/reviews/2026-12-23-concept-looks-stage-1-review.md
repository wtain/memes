# Concept looks, stage 1: review

One fresh-context review of `eeba4c33..9cb939a5`, then one fix pass. Critical findings: none.

## Fixed

- Approved images could become impossible to see or reject (look deleted, or centre moved away). Candidates now always
  list images approved into the look or into a deleted look.
- Adding a group to a concept re-approved images it had rejected. Those now start unticked and marked.
- A large group was unworkable: Apply reloaded only the first 100 images, and threshold lines were drawn after the last
  loaded image. Apply now reloads what was loaded, and a line appears only once reached.
- A double click on "Delete concept" or "Delete this look" deleted it. Cancel now takes the first button's place.
- A run started from the admin page where the feature is off stayed open.

## Deferred (minor)

- Kind defaults to `subject` and cannot be changed after creation.
- Unapplied ticks are lost on switching look or page, without a warning.
- Dismiss is one click with no undo.
- No command removes the old `CONCEPT` tags, and `build_concept_embeddings` can recreate them until stage 3.
- `metal` and `it` show the menu entry; its page only says the request failed.
- Thumbnails are cropped and cannot be enlarged.
- "Use proposed" uses saved decisions only, not unapplied ticks.
- Re-running the job while a group is open invalidates that panel.

## Set aside

- A distant reject lowers the proposed possible line to the farthest approval: it follows the specified formula and the
  value can be edited.
- Member counts include images deactivated since the last apply: refreshed by the next apply, and stage 3 covers it.
- Two tabs creating the same name at once get a 500 instead of 409: single-owner dev tool.
- Matching new images, the "Possibly" section, shipping the tables to prod: stages 2 and 3.
