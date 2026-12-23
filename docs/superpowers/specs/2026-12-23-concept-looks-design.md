# Concepts built from looks: review clusters, name them, filter by template or subject

Status: implementation

Plan: `docs/superpowers/plans/2026-12-23-concept-looks-stage-1.md` (stage 1)

## Intent

The owner wants to search and filter memes by **template** (Drake, the couple in bed) or **subject** (cats, wolves).
Today's concepts cannot do that. Instead of configuring concepts up front, we find groups of similar images in the
library, and the owner reviews and names the ones that make sense. Scope: the `general` environment.

Words used here:

- **Concept:** a named template or subject.
- **Look:** one visually similar group that belongs to a concept, with its own centre and two thresholds. A concept
  is a union of looks. A template usually has one look, a subject several.
- **Distance:** cosine distance between an image's CLIP embedding and a look's centre. Smaller is more alike.

## What we found (general, 2026-12-22, 42,296 active images)

Today's concepts:

- 276 `CONCEPT` tags on 152 images.
- 38 templates, each matched from one reference picture at distance 0.2. Sampled tags were mostly wrong.
- The 4 text concepts can never tag anything: tagging reads only concept images and they have none.
- Every build deletes all concepts.

Clustering the existing embeddings:

- Groups are recognisable: templates, subjects and formats (text posts, chat screenshots).
- Linking close pairs chains into one blob (13,500 images at 0.12). Comparing each image with a group's centre does
  not. With the latter, at 0.12: 205 groups of 5 or more different images; 123 groups of 10 or more cover 33%.
- **Neighbour share** (how many of an image's 10 closest images are in its group) predicts a clean template. Above
  about 0.7, sampled groups were templates. A low share often means a slice of a larger subject, not junk.
- Groups of 5 to 7 are often clean templates, so size is a weak filter. Neighbour share and stability across re-runs
  correlate at 0.87.

Thresholds and negatives, measured on **one easy template** (couple in bed) labelled by eye from thumbnails, so these
show direction only:

| Approved examples | True matches under the first wrong one | Images between the two thresholds |
|---|---|---|
| 1 | 63% | 27 |
| 3 | 79% | 12 |
| 5 | 84% | 10 |

Ranking quality (1.0 is perfect): approved examples only 0.98; minus 0.3 × similarity to rejects 0.99; minus the full
similarity to rejects 0.08.

## Goals

- The owner turns a suggested group into a named concept in a few minutes.
- A concept filter shows only sure matches. Possible matches are shown separately, marked, and reviewable.
- Every approve and reject is kept. No batch job overwrites or deletes one.
- New images join concepts without re-clustering.

## Non-goals

- Android, other environments, a better embedding model, themes that need text or descriptions ("work",
  "relationships").
- Finding every member of a subject: an image that resembles no look is not found.
- Creating a concept from anything but a suggested group (a single image, a hand-picked set).
- A penalty for similarity to rejected images. Rejects set thresholds. The measured gain (0.01) does not pay for it.

## Anti-goals

- A guess that looks like a fact: a possible match must never appear in tags, cards or text search.
- A concept created or changed by re-clustering without the owner.

## Approaches

| Approach | Good | Bad |
|---|---|---|
| A. Everything in `tags`, possible matches as a marked tag | Fewest new parts, already synced to prod | Every reader of tags must tell a maybe from a fact |
| **B. A membership table; sure matches also written as tags** (chosen) | Guesses cannot leak; one concept is recalculated after a review | Two copies to keep in step; new tables in the sync registry |
| C. Computed when filtering | Never stale | Text search cannot find members; awkward paging; prod recomputes |

The owner chose B (2026-12-23): it is the only one that keeps guesses apart from facts without changing every reader.

## Rules

### Membership

For each active image and concept, the first rule that applies wins:

1. The owner rejected it for this concept: not a member.
2. The owner approved it: `approved`.
3. Its distance to any look is at most that look's **sure** threshold: `sure`.
4. Its distance to any look is at most that look's **possible** threshold: `possible`.
5. Otherwise not a member.

A decision belongs to the concept, so a reject holds for every look. The owner's latest decision replaces an earlier
one.

### Looks and thresholds

- A look's centre is the normalised mean of the images approved into it. It changes only when the owner applies a
  review, never when the library grows or clustering is re-run.
- Creating a look from a suggestion approves the images the owner was shown and left ticked, not unseen ones.
- Until the owner sets a sure threshold, the look has none: only approved images are members, the rest are possible up
  to the suggestion's clustering distance (0.12).
- The review screen proposes both thresholds from the decisions (sure just under the nearest reject, possible just
  past the farthest approval, each with a small margin). The owner can move them; what is applied is stored.
- Sure is never above possible.
- Deleting a look keeps its decisions; approved images stay members. A look whose approved images are all gone keeps
  its last centre.

## The data

| Table | Holds | Written by | Prod sync |
|---|---|---|---|
| `look_concepts` | kind (`template` or `subject`), name, unique per kind | owner | D, shipped |
| `concept_looks` | concept, centre, the two thresholds | owner | X |
| `concept_decisions` | concept, image, approved or rejected, look (for approvals) | owner only | X, like `duplicate_decisions` |
| `concept_members` | concept, image, level, distance | recalculation; fully rebuildable | D, shipped |
| `look_suggestions`, `look_suggestion_images` | suggested groups, neighbour share, pending / used / dismissed | suggestion job | X |

New names are used because `concepts` belongs to the old system, which the other environments keep.

`approved` and `sure` members are also written to `tags` with key `template` or `subject`, the concept name as value and
a new source `LOOK`. Renaming or deleting a concept rewrites or removes them. No other job touches that source.

Recalculating one concept means: rebuild its `concept_members` and its `LOOK` tags in one transaction. It runs when a
review is applied. The distance query must be exact (a filter over all embeddings, not an approximate index scan).

For a recut: decisions are copied to the cut (group 1), members and `LOOK` tags are not (group 2). Add both to
`docs/image-derived-data.md`.

## Stage 1: create and review

**Suggestion job** (`suggest_concept_looks`, run-tracked, manual):

1. Treat images closer than 0.03 as one when counting.
2. Group by distance to the group centre at 0.12, starting from the densest images.
3. Keep groups of at least 5 different images and compute neighbour share.
4. Skip groups whose centre is within a look's possible threshold, or close to a dismissed suggestion's centre.
5. Replace pending suggestions only. Order them by neighbour share and size together.

If a group's centre is close to one of the 38 old reference pictures, its file name pre-fills the name field.

**Screens** (web, dev only):

```
Suggestions                                   Concept "cats" (subject)
┌────────────────────────────────────┐        looks: [1 ●] [2] [3]
│ [img][img][img][img]  42 images    │
│ share 0.91                         │        sure ◄────┤  possible ◄────┤
│ [New concept] [Add to…] [Dismiss]  │        [✓][✓][✓][✓] │ [?][✗][?] │ [ ][ ]
└────────────────────────────────────┘                          [Apply]
```

- **New concept:** name and kind, then the group's images nearest first, all ticked; untick the wrong ones.
- **Add to…:** the same, as a new look of an existing concept.
- **Review a look:** images ordered by distance with the two thresholds drawn in the list; approve or reject any image,
  move a threshold, apply. After applying, the order is recalculated.
- Delete a look or a concept, rename a concept.

**Done when:** the owner can create a template concept and a subject concept with two looks, set thresholds, and the
matching `LOOK` tags exist.

## Stage 2: use

- Filtering needs no new code: the existing tag filter (`/api/images?facets=template:drake`, sidebar on the search
  page) reads the `LOOK` tags, several at once, with or without a text query. Results are `approved` and `sure` members
  only.
- Without a text query, a marked "Possibly (N)" section follows, nearest first, with approve and reject on each.
- With a text query, a link shows how many possible matches the concept has and opens its review.
- The `/concepts` page lists the new concepts.
- On prod the filter shows the same sure results and never returns `possible` or review controls.

Typing a one-word concept name in the search box finds it through the tags. A multi-word name is not promised to match;
the filter is the reliable way. The filter separates values with `,` and `:`, so a concept name cannot contain either.

**Done when:** filtering by a concept shows its sure members, possible ones appear marked on dev, and a decision made
there changes the result.

## Stage 3: keep current

- Matching new images against existing looks runs after ingestion promotion (`ingest_post_promote`) and can be run by
  hand for the whole library. It uses the membership rules and never changes a centre, threshold or decision.
- Add the tables to `sync/registry.py`; run the prod migration before the first promote.
- `general` stops running `build_concept_embeddings` and `tag_images_from_concepts`. Its `CONCEPT` tags are removed in
  stage 1, because they share the `template` key and would show up in the filter.

**Done when:** a newly promoted meme of a known template appears in its concept, and prod's filter matches dev's sure
results.

## Constraints

- Every new route has a verdict in `Backend/app/stage_policy.py`: review and editing are `DEV_ONLY`, listing and
  filtering are `USER`.
- Only `active` images are members, candidates or suggestions.
- Repositories do not commit. `backend_api.md`, the batch docs and `docs/sync-registry.md` are updated with the code.

## Calls made while writing (please check)

1. The old concept code and API stay for `metal` and `it`; the new feature is switched on by a tracked setting in
   `general` only. Old code removal is a later task.
2. A look's centre comes from approved images only, and creating a look approves only the images shown.
3. Before a sure threshold is set, nothing is accepted automatically.
4. Filtering uses the existing tag filter (corrected 2026-12-23: an earlier version said there was none).
5. A text query with a concept filter does not list possible matches inline.
6. Recut copies decisions to the cut.
7. The job values 0.12, 0.03 and minimum 5 are tracked settings, and can be tuned after real use.

## Left to the builder

Endpoint paths and shapes, paging, component layout, the threshold margin, the combined ordering formula for
suggestions, and how close a reference picture must be to pre-fill a name.
