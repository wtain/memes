import { authFetch } from "../../auth/authFetch"
import { BulkRequiredError, type MemesApi, type IngestionTier, type BatchRunFilters } from "../MemesApi"
import type {
  Concept, ImageDescription, Meme, MemeSearchRequest, MemeSearchResponse, UploadResponse,
  TrendEntry, TrendHistoryEntry, TrendsRun, StatisticsResponse,
  IngestionRunStatus, IngestionPendingImage, IngestionClusterPage, IngestionDecision,
  IngestionResolveResponse, IngestionUndoRejectResponse, IngestionTierBReviewPage,
  IngestionBulk, IngestionBulkList, IngestionBulkStartRequest, RunTriggerRequest,
  RunTriggerResponse, RunListResponse, BatchNamesResponse, BatchMetricsResponse,
  DuplicatePair, DuplicateDismissResponse, DuplicateDecisionListResponse, ClusterSimilarityResponse,
  MemeFromTextRequest, MemeFromTextResponse, TaxonomyResponse,
  RatingRequest, RatingResponse, RatingsResponse,
  CuratedProfile, CuratedProfileSaveRequest, ProfileCoverage, ProfileCoverageImages,
  RecutAdjustRequest, RecutDecision, RecutProposalDetail, RecutProposalPage, RecutStats, MemePopularity, MemePopularityUpdate, MemeSaves, MemeImpressions, TrendingMemesResponse,
  ComicsPage, ComicsDetail, ComicsAddability, ComicsByImage, ComicsBuildResult, ComicsCandidatePage,
  PeopleUser, PeopleInvite, PeopleUsersResponse, PeopleInvitesResponse, CreateInviteRequest, ChangeRoleRequest, PeopleRevokedResponse,
  Contribution, ContributionContext, ContributionFlagRequest, ContributionNoteRequest, ContributionPage,
  ContributionContributor, ContributionDecideRequest, ContributionReviewItem, ContributionReviewPage,
} from "../../types/generated/all"
import type { Category } from "../../curator/types"
import {
  DiscoveryRequestError,
  type DiscoveryMemes, type DiscoveryMisses, type DiscoveryQueries,
  type MemesParams, type MissesParams, type QueriesParams,
} from "../../discovery/types"
import { MessageSearchFailedError, MessageSearchValidationError, RatingFailedError, CuratorRequestError, ComicsRequestError, PeopleRequestError, ContributionRequestError } from "../errors"

const bulkQuery = (bulkId?: string) => (bulkId ? `?bulk_id=${encodeURIComponent(bulkId)}` : "")

// The review endpoints answer 409 with detail "bulk_required" when several bulks are open and none is named.
async function throwIfBulkRequired(res: Response): Promise<void> {
  if (res.status !== 409) return
  const body = await res.clone().json().catch(() => null)
  if (body?.detail === "bulk_required") throw new BulkRequiredError()
}

// The reason a 409 carries as its `detail`, or the fallback when the body has none.
async function detailOf(res: Response, fallback: string): Promise<string> {
  const body = await res.json().catch(() => null)
  return typeof body?.detail === "string" && body.detail ? body.detail : fallback
}

export class HttpMemesApi implements MemesApi {
  private readonly baseUrl: string
  constructor(baseUrl: string) { this.baseUrl = baseUrl }

  async searchMemes(
    request: MemeSearchRequest
  ): Promise<MemeSearchResponse> {
    const params = new URLSearchParams()

    if (request.query) params.set("q", request.query)
    if (request.cursor) params.set("cursor", request.cursor)
    if (request.limit) params.set("limit", String(request.limit))
    if (request.record === false) params.set("record", "false")
    if (request.tags?.length) {
      params.set("facets", request.tags.map(tag => {
        return `${tag.category}:${tag.name}`
      }).join(","))
    }

    const response = await authFetch(
      `${this.baseUrl}/api/images?${params.toString()}`,
      {
        headers: {
          "Accept": "application/json",
        },
      }
    )

    if (!response.ok) {
      throw new Error(`Search failed: ${response.status}`)
    }

    return response.json()
  }

  async searchMemeFromText(request: MemeFromTextRequest, signal?: AbortSignal): Promise<MemeFromTextResponse> {
    const response = await authFetch(`${this.baseUrl}/api/meme-from-text/search`, {
      method: "POST",
      headers: { "Accept": "application/json", "Content-Type": "application/json" },
      body: JSON.stringify(request),
      signal,
    })

    if (response.status === 422) {
      throw new MessageSearchValidationError(await readValidationMessages(response))
    }
    if (!response.ok) {
      throw new MessageSearchFailedError(response.status)
    }
    return response.json()
  }

  async getTaxonomy(): Promise<TaxonomyResponse> {
    const response = await authFetch(`${this.baseUrl}/api/meme-from-text/taxonomy`, {
      headers: { "Accept": "application/json" },
    })
    if (!response.ok) {
      throw new Error(`Taxonomy failed: ${response.status}`)
    }
    return response.json()
  }

  async iterateUntaggedMemes(limit?: number, cursor?: string): Promise<MemeSearchResponse> {
    let paramsString = ""
    if (limit) {
      paramsString += `limit=${limit}&`
    }
    if (cursor) {
      paramsString += `cursor=${cursor}`
    }
    const response = await authFetch(
      `${this.baseUrl}/api/images/untagged?${paramsString}`,
      {
        headers: {
          "Accept": "application/json",
        },
      }
    )

    if (!response.ok) {
      throw new Error(`Search failed: ${response.status}`)
    }

    return response.json()
  }

  async getTrendingMemes(limit?: number, cursor?: string, window?: "all" | "30d"): Promise<TrendingMemesResponse> {
    const params = new URLSearchParams()
    if (limit) params.set("limit", String(limit))
    if (cursor) params.set("cursor", cursor)
    if (window === "30d") params.set("window", window)
    const query = params.toString()
    const response = await authFetch(
      `${this.baseUrl}/api/images/trending${query ? `?${query}` : ""}`,
      { headers: { "Accept": "application/json" } },
    )
    if (!response.ok) {
      throw new Error(`Trending memes failed: ${response.status}`)
    }
    return response.json()
  }

  async iterateNoOcrMemes(limit?: number, cursor?: string): Promise<MemeSearchResponse> {
    let paramsString = ""
    if (limit) {
      paramsString += `limit=${limit}&`
    }
    if (cursor) {
      paramsString += `cursor=${cursor}`
    }
    const response = await authFetch(
      `${this.baseUrl}/api/images/no-ocr?${paramsString}`,
      {
        headers: {
          "Accept": "application/json",
        },
      }
    )

    if (!response.ok) {
      throw new Error(`Search failed: ${response.status}`)
    }

    return response.json()
  }

  async iterateDuplicates(limit?: number, cursor?: string, threshold?: number, direction?: "forward" | "backward"): Promise<MemeSearchResponse> {
    const params = new URLSearchParams()
    if (limit) params.set("limit", String(limit))
    if (cursor) params.set("cursor", cursor)
    if (threshold) params.set("threshold", String(threshold))
    if (direction) params.set("direction", direction)
    const response = await authFetch(
      `${this.baseUrl}/api/images/duplicates?${params.toString()}`,
      {
        headers: {
          "Accept": "application/json",
        },
      }
    )

    if (!response.ok) {
      throw new Error(`Search failed: ${response.status}`)
    }

    return response.json()
  }

  async iterateFlaggedMemes(limit?: number, cursor?: string): Promise<MemeSearchResponse> {
    const params = new URLSearchParams()
    if (limit) params.set("limit", String(limit))
    if (cursor) params.set("cursor", cursor)
    const response = await authFetch(
      `${this.baseUrl}/api/images/flagged?${params.toString()}`,
      { headers: { "Accept": "application/json" } }
    )
    if (!response.ok) throw new Error(`Search failed: ${response.status}`)
    return response.json()
  }

  async similarMemes(
    id: string,
    source?: "image" | "description",
    options?: { limit?: number; record?: boolean },
  ): Promise<MemeSearchResponse> {
    const query = new URLSearchParams()
    if (source) query.set("source", source)
    if (options?.limit !== undefined) query.set("limit", String(options.limit))
    if (options?.record === false) query.set("record", "false")
    const params = query.size > 0 ? `?${query.toString()}` : ""
    const response = await authFetch(
      `${this.baseUrl}/api/images/${id}/similar${params}`,
      {
        headers: {
          "Accept": "application/json",
        },
      }
    )

    if (!response.ok) {
      throw new Error(`Search failed: ${response.status}`)
    }

    return response.json()
  }

  async getDescriptions(id: string): Promise<ImageDescription[]> {
    const response = await authFetch(
      `${this.baseUrl}/api/images/${id}/descriptions`,
      {
        headers: {
          "Accept": "application/json",
        },
      }
    )

    if (!response.ok) {
      throw new Error(`Failed to fetch descriptions: ${response.status}`)
    }

    return response.json()
  }

  async getMemePopularity(id: string): Promise<MemePopularity> {
    const response = await authFetch(
      `${this.baseUrl}/api/images/meme/${id}/popularity`,
      {
        headers: {
          "Accept": "application/json",
        },
      }
    )

    if (!response.ok) {
      throw new Error(`Failed to fetch popularity: ${response.status}`)
    }

    return response.json()
  }

  async setMemePopularity(id: string, popularity: number): Promise<MemePopularity> {
    const body: MemePopularityUpdate = { popularity }
    const response = await authFetch(
      `${this.baseUrl}/api/images/meme/${id}/popularity`,
      {
        method: "PUT",
        headers: {
          "Accept": "application/json",
          "Content-Type": "application/json",
        },
        body: JSON.stringify(body),
      }
    )

    if (!response.ok) {
      throw new Error(`Failed to set popularity: ${response.status}`)
    }

    return response.json()
  }

  async getMemeSaves(id: string): Promise<MemeSaves> {
    const response = await authFetch(
      `${this.baseUrl}/api/images/meme/${id}/saves`,
      {
        headers: {
          "Accept": "application/json",
        },
      }
    )

    if (!response.ok) {
      throw new Error(`Failed to fetch saves: ${response.status}`)
    }

    return response.json()
  }

  async getMemeImpressions(id: string): Promise<MemeImpressions> {
    const response = await authFetch(
      `${this.baseUrl}/api/images/meme/${id}/impressions`,
      {
        headers: {
          "Accept": "application/json",
        },
      }
    )

    if (!response.ok) {
      throw new Error(`Failed to fetch impressions: ${response.status}`)
    }

    return response.json()
  }

  async reportNotFound(searchId: string): Promise<void> {
    const response = await authFetch(
      `${this.baseUrl}/api/history/${encodeURIComponent(searchId)}/not-found`,
      { method: "POST" }
    )

    if (!response.ok) {
      throw new Error(`Failed to report: ${response.status}`)
    }
  }

  async setDescriptionFeedback(imageId: string, promptKey: string, action: "approve" | "reject"): Promise<{ feedback?: string }> {
    const response = await authFetch(
      `${this.baseUrl}/api/images/${imageId}/descriptions/${promptKey}/${action}`,
      { method: "PUT", headers: { "Accept": "application/json" } }
    )

    if (!response.ok) {
      throw new Error(`Failed to set description feedback: ${response.status}`)
    }

    return response.json()
  }

  async setDescriptionNote(imageId: string, text: string): Promise<void> {
    const response = await authFetch(`${this.baseUrl}/api/images/${imageId}/description-note`, {
      method: "PUT",
      headers: { "Content-Type": "application/json", "Accept": "application/json" },
      body: JSON.stringify({ text }),
    })

    if (!response.ok) {
      throw new Error(`Failed to set description note: ${response.status}`)
    }
  }

  async deleteDescriptionNote(imageId: string): Promise<void> {
    const response = await authFetch(`${this.baseUrl}/api/images/${imageId}/description-note`, {
      method: "DELETE",
      headers: { "Accept": "application/json" },
    })

    if (!response.ok) {
      throw new Error(`Failed to delete description note: ${response.status}`)
    }
  }

  getImageUrl(meme: Meme): string {
    return this.baseUrl + meme.imageUrl;
  }

  getImageUrlById(imageId: string): string {
    return `${this.baseUrl}/api/images/${imageId}`
  }

  getShareUrlById(imageId: string): string {
    const base = this.baseUrl.replace(/\/+$/, "")
    return new URL(`${base}/api/share/${encodeURIComponent(imageId)}`, window.location.origin).href
  }

  async listConcepts(): Promise<Concept[]> {
    const response = await authFetch(
      `${this.baseUrl}/api/concepts`,
      {
        headers: {
          "Accept": "application/json",
        },
      }
    )

    if (!response.ok) {
      throw new Error(`Search failed: ${response.status}`)
    }

    return response.json()
  }
  
  async getTopImagesForConcept(conceptId: number): Promise<MemeSearchResponse> {
    const response = await authFetch(
      `${this.baseUrl}/api/concepts/top-images?concept_id=${conceptId}`,
      {
        headers: {
          "Accept": "application/json",
        },
      }
    )

    if (!response.ok) {
      throw new Error(`Search failed: ${response.status}`)
    }

    return response.json()
  }

  async getTopConceptsForImage(imageId: string): Promise<Concept[]> {
    const response = await authFetch(
      `${this.baseUrl}/api/concepts/for-image?image_id=${imageId}`,
      {
        headers: {
          "Accept": "application/json",
        },
      }
    )

    if (!response.ok) {
      throw new Error(`Search failed: ${response.status}`)
    }

    return response.json()
  }

  async getMeme(id: string): Promise<Meme> {
    const res = await authFetch(`${this.baseUrl}/api/images/meme/${id}`)

    if (!res.ok) throw new Error("Failed to fetch meme")

    return res.json()
  }

  async getConcept(id: number): Promise<Concept> {
    const res = await authFetch(`${this.baseUrl}/api/concepts/${id}`)

    if (!res.ok) throw new Error("Failed to fetch concept")

    return res.json()
  }

  async markImageIsFlagged(id: string, reason?: string, duplicateOf?: string): Promise<void> {
    const query = new URLSearchParams()
    if (reason) query.set("reason", reason)
    if (duplicateOf) query.set("duplicateOf", duplicateOf)
    const params = query.toString() !== "" ? `?${query.toString()}` : ""
    const res = await authFetch(`${this.baseUrl}/api/images/meme/${id}/mark_flagged${params}`, {
      method: "PUT"
    })

    if (!res.ok) throw new Error("Failed mark as flagged")
  }

  async unmarkImageIsFlagged(id: string): Promise<void> {
    const res = await authFetch(`${this.baseUrl}/api/images/meme/${id}/unmark_flagged`, {
      method: "PUT"
    })

    if (!res.ok) throw new Error("Failed unmark as flagged")
  }

  async getImageIsFlagged(id: string): Promise<boolean> {
    const res = await authFetch(`${this.baseUrl}/api/images/meme/${id}/get_flagged`)

    if (!res.ok) throw new Error("Failed to fetch image extras")

    return Promise.resolve(Number.parseInt(await res.text()) === 1)
  }

  async getRecommendations(q?: string, limit?: number, cursor?: string): Promise<MemeSearchResponse> {
    const params = new URLSearchParams()
    if (q) params.set("q", q)
    if (limit) params.set("limit", String(limit))
    if (cursor) params.set("cursor", cursor)
    const res = await authFetch(`${this.baseUrl}/api/recommendations?${params}`, { headers: { Accept: "application/json" } })
    if (!res.ok) throw new Error(`Failed to fetch recommendations: ${res.status}`)
    return res.json()
  }

  async getTrendsDates(label?: string, name?: string): Promise<string[]> {
    const params = new URLSearchParams()
    if (label) params.set("label", label)
    if (name) params.set("name", name)
    const res = await authFetch(`${this.baseUrl}/api/trends/dates?${params}`, { headers: { Accept: "application/json" } })
    if (!res.ok) throw new Error(`Failed to fetch trend dates: ${res.status}`)
    return res.json()
  }

  async getLatestTrendsRun(date: string): Promise<TrendsRun> {
    const res = await authFetch(`${this.baseUrl}/api/trends/dates/${date}/runs/latest`, { headers: { Accept: "application/json" } })
    if (!res.ok) throw new Error(`Failed to fetch latest trends run: ${res.status}`)
    return res.json()
  }

  async getTrendsRun(runId: string, minValue?: number): Promise<TrendEntry[]> {
    const params = new URLSearchParams()
    if (minValue !== undefined) params.set("min_value", String(minValue))
    const res = await authFetch(`${this.baseUrl}/api/trends/runs/${runId}?${params}`, { headers: { Accept: "application/json" } })
    if (!res.ok) throw new Error(`Failed to fetch trends run: ${res.status}`)
    return res.json()
  }

  async getTrendsHistory(label: string, name: string): Promise<TrendHistoryEntry[]> {
    const params = new URLSearchParams({ label, name })
    const res = await authFetch(`${this.baseUrl}/api/trends/history?${params}`, { headers: { Accept: "application/json" } })
    if (!res.ok) throw new Error(`Failed to fetch trends history: ${res.status}`)
    return res.json()
  }

  async uploadMemes(files: File[]): Promise<UploadResponse> {
    const form = new FormData()
    for (const file of files) form.append("files", file)
    const res = await authFetch(`${this.baseUrl}/api/uploads`, { method: "POST", body: form })
    if (!res.ok) throw new Error(`Upload failed: ${res.status}`)
    return res.json()
  }

  async uploadContributions(files: File[]): Promise<UploadResponse> {
    const form = new FormData()
    for (const file of files) form.append("files", file)
    const res = await authFetch(`${this.baseUrl}/api/contributions/uploads`, { method: "POST", body: form })
    // readDetailCode tolerates a body that is not JSON (the edge answers a too large body with a bare 413).
    if (!res.ok) throw new ContributionRequestError(res.status, await readDetailCode(res))
    return res.json()
  }

  async getStatistics(options?: { live?: boolean }): Promise<StatisticsResponse> {
    const query = options?.live ? "?live=true" : ""
    const res = await authFetch(`${this.baseUrl}/api/diagnostics/statistics${query}`, { headers: { Accept: "application/json" } })
    if (!res.ok) throw new Error(`Failed to fetch statistics: ${res.status}`)
    return res.json()
  }

  async getIngestionRunStatus(bulkId?: string): Promise<IngestionRunStatus | null> {
    const res = await authFetch(`${this.baseUrl}/api/ingestion/run${bulkQuery(bulkId)}`, { headers: { Accept: "application/json" } })
    if (res.status === 404) return null // no active ingestion run -- not an error
    await throwIfBulkRequired(res)
    if (!res.ok) throw new Error(`Failed to fetch ingestion run status: ${res.status}`)
    return res.json()
  }

  async getIngestionPending(bulkId?: string): Promise<IngestionPendingImage[]> {
    const res = await authFetch(`${this.baseUrl}/api/ingestion/pending${bulkQuery(bulkId)}`, { headers: { Accept: "application/json" } })
    await throwIfBulkRequired(res)
    if (!res.ok) throw new Error(`Failed to fetch pending images: ${res.status}`)
    return res.json()
  }

  async getIngestionClusters(tier: IngestionTier, cursor?: string, bulkId?: string): Promise<IngestionClusterPage> {
    const params = new URLSearchParams({ limit: "40" })
    if (cursor) params.set("cursor", cursor)
    if (bulkId) params.set("bulk_id", bulkId)
    const res = await authFetch(`${this.baseUrl}/api/ingestion/clusters/${tier}?${params}`, {
      headers: { Accept: "application/json" },
    })
    await throwIfBulkRequired(res)
    if (!res.ok) throw new Error(`Failed to fetch ${tier} clusters: ${res.status}`)
    return res.json()
  }

  async getIngestionTierBReview(cursor?: string, bulkId?: string): Promise<IngestionTierBReviewPage> {
    const params = new URLSearchParams({ limit: "40" })
    if (cursor) params.set("cursor", cursor)
    if (bulkId) params.set("bulk_id", bulkId)
    const res = await authFetch(`${this.baseUrl}/api/ingestion/review/tier_b?${params}`, {
      headers: { Accept: "application/json" },
    })
    await throwIfBulkRequired(res)
    if (!res.ok) throw new Error(`Failed to fetch tier B review: ${res.status}`)
    return res.json()
  }

  async resolveIngestionCluster(tier: IngestionTier, decisions: IngestionDecision[], bulkId?: string): Promise<IngestionResolveResponse> {
    const res = await authFetch(`${this.baseUrl}/api/ingestion/clusters/${tier}/resolve${bulkQuery(bulkId)}`, {
      method: "POST",
      headers: { "Content-Type": "application/json", Accept: "application/json" },
      body: JSON.stringify({ decisions }),
    })
    await throwIfBulkRequired(res)
    if (!res.ok) throw new Error(`Failed to resolve ${tier} decisions: ${res.status}`)
    return res.json()
  }

  async listIngestionBulks(includeClosed = false): Promise<IngestionBulkList> {
    const res = await authFetch(`${this.baseUrl}/api/ingestion/bulks${includeClosed ? "?include_closed=true" : ""}`, {
      headers: { Accept: "application/json" },
    })
    if (!res.ok) throw new Error(`Failed to fetch ingestion bulks: ${res.status}`)
    return res.json()
  }

  async getIngestionBulk(bulkId: string): Promise<IngestionBulk> {
    const res = await authFetch(`${this.baseUrl}/api/ingestion/bulks/${bulkId}`, { headers: { Accept: "application/json" } })
    if (!res.ok) throw new Error(`Failed to fetch ingestion bulk: ${res.status}`)
    return res.json()
  }

  async startIngestionBulk(request: IngestionBulkStartRequest): Promise<RunTriggerResponse> {
    const res = await authFetch(`${this.baseUrl}/api/ingestion/bulks`, {
      method: "POST",
      headers: { "Content-Type": "application/json", Accept: "application/json" },
      body: JSON.stringify(request),
    })
    if (res.status === 409) throw new Error(await detailOf(res, "ingest_auto_prep is already running"))
    if (!res.ok) throw new Error(`Failed to start a bulk: ${res.status}`)
    return res.json()
  }

  async mergeIngestionBulk(bulkId: string, into: string): Promise<IngestionBulk> {
    const res = await authFetch(`${this.baseUrl}/api/ingestion/bulks/${bulkId}/merge`, {
      method: "POST",
      headers: { "Content-Type": "application/json", Accept: "application/json" },
      body: JSON.stringify({ into }),
    })
    if (res.status === 409) throw new Error(await detailOf(res, "The bulks cannot be merged right now"))
    if (!res.ok) throw new Error(`Failed to merge the bulk: ${res.status}`)
    return res.json()
  }

  async undoIngestionReject(imageId: string): Promise<IngestionUndoRejectResponse> {
    const res = await authFetch(`${this.baseUrl}/api/ingestion/images/${imageId}/undo-reject`, {
      method: "POST",
      headers: { Accept: "application/json" },
    })
    if (!res.ok) throw new Error(`Failed to undo reject: ${res.status}`)
    return res.json()
  }

  async dismissDuplicateCluster(clusterId: number, memberIds?: string[]): Promise<DuplicateDismissResponse> {
    const res = await authFetch(`${this.baseUrl}/api/images/duplicates/clusters/${clusterId}/dismiss`, {
      method: "POST",
      headers: { Accept: "application/json", "Content-Type": "application/json" },
      body: JSON.stringify({ member_ids: memberIds ?? null }),
    })
    if (!res.ok) throw new Error(`Failed to dismiss cluster ${clusterId}: ${res.status}`)
    return res.json()
  }

  async getClusterSimilarity(clusterId: number): Promise<ClusterSimilarityResponse> {
    const res = await authFetch(`${this.baseUrl}/api/images/duplicates/clusters/${clusterId}/similarity`, {
      headers: { Accept: "application/json" },
    })
    if (!res.ok) throw new Error(`Failed to fetch similarity for cluster ${clusterId}: ${res.status}`)
    return res.json()
  }

  async undoDismissDuplicates(pairs: DuplicatePair[]): Promise<void> {
    const res = await authFetch(`${this.baseUrl}/api/images/duplicates/pairs/undo-dismiss`, {
      method: "POST",
      headers: { "Content-Type": "application/json", Accept: "application/json" },
      body: JSON.stringify({ pairs }),
    })
    if (!res.ok) throw new Error(`Failed to undo dismiss: ${res.status}`)
  }

  async listDuplicateDecisions(limit = 20, offset = 0): Promise<DuplicateDecisionListResponse> {
    const params = new URLSearchParams({ limit: String(limit), offset: String(offset) })
    const res = await authFetch(`${this.baseUrl}/api/images/duplicates/decisions?${params.toString()}`, {
      headers: { Accept: "application/json" },
    })
    if (!res.ok) throw new Error(`Failed to list duplicate decisions: ${res.status}`)
    return res.json()
  }

  async listBatchNames(): Promise<BatchNamesResponse> {
    const res = await authFetch(`${this.baseUrl}/api/admin/batches/names`, {
      headers: { Accept: "application/json" },
    })
    if (!res.ok) throw new Error(`Failed to fetch batch names: ${res.status}`)
    return res.json()
  }

  async triggerBatchRun(batchName: string, body?: RunTriggerRequest): Promise<RunTriggerResponse> {
    const res = await authFetch(`${this.baseUrl}/api/admin/batches/${batchName}/run`, {
      method: "POST",
      headers: body
        ? { Accept: "application/json", "Content-Type": "application/json" }
        : { Accept: "application/json" },
      ...(body ? { body: JSON.stringify(body) } : {}),
    })
    if (res.status === 409) throw new Error(`${batchName} is already running`)
    if (res.status === 404) throw new Error(`${batchName} is not a recognized batch`)
    if (!res.ok) throw new Error(`Failed to trigger ${batchName}: ${res.status}`)
    return res.json()
  }

  async listBatchRuns(limit?: number, offset?: number, filters?: BatchRunFilters): Promise<RunListResponse> {
    const params = new URLSearchParams()
    if (filters?.status) params.set("status", filters.status)
    if (filters?.name) params.set("name", filters.name)
    if (limit !== undefined) params.set("limit", String(limit))
    if (offset !== undefined) params.set("offset", String(offset))
    const qs = params.toString()
    const res = await authFetch(`${this.baseUrl}/api/admin/batches/runs${qs ? `?${qs}` : ""}`, {
      headers: { Accept: "application/json" },
    })
    if (!res.ok) throw new Error(`Failed to fetch batch runs: ${res.status}`)
    return res.json()
  }

  async getBatchMetrics(process: string, limit?: number): Promise<BatchMetricsResponse> {
    const params = new URLSearchParams({ process })
    if (limit !== undefined) params.set("limit", String(limit))
    const res = await authFetch(`${this.baseUrl}/api/admin/batches/metrics?${params.toString()}`, {
      headers: { Accept: "application/json" },
    })
    if (!res.ok) throw new Error(`Failed to fetch batch metrics: ${res.status}`)
    return res.json()
  }

  async putRating(request: RatingRequest): Promise<RatingResponse> {
    const response = await authFetch(`${this.baseUrl}/api/meme-from-text/ratings`, {
      method: "PUT",
      headers: { "Accept": "application/json", "Content-Type": "application/json" },
      body: JSON.stringify(request),
    })
    if (!response.ok) throw new RatingFailedError(response.status)
    return response.json()
  }

  async deleteRating(queryHash: string, imageId: string): Promise<void> {
    const params = new URLSearchParams({ queryHash, imageId })
    const response = await authFetch(`${this.baseUrl}/api/meme-from-text/ratings?${params.toString()}`, { method: "DELETE" })
    if (!response.ok) throw new RatingFailedError(response.status)
  }

  async getRatings(queryHash: string): Promise<RatingsResponse> {
    const params = new URLSearchParams({ queryHash })
    const response = await authFetch(`${this.baseUrl}/api/meme-from-text/ratings?${params.toString()}`, {
      headers: { "Accept": "application/json" },
    })
    if (!response.ok) throw new RatingFailedError(response.status)
    return response.json()
  }

  async forgetRatingText(queryHash: string): Promise<void> {
    const params = new URLSearchParams({ queryHash })
    const response = await authFetch(`${this.baseUrl}/api/meme-from-text/ratings/text?${params.toString()}`, { method: "DELETE" })
    if (!response.ok) throw new RatingFailedError(response.status)
  }

  async getCuratedProfile(imageId: string): Promise<CuratedProfile> {
    const encodedId = encodeURIComponent(imageId)
    const response = await authFetch(`${this.baseUrl}/api/meme-from-text/profiles/${encodedId}`, {
      headers: { "Accept": "application/json" },
    })
    if (!response.ok) throw new CuratorRequestError(response.status)
    return response.json()
  }

  async saveCuratedProfile(imageId: string, request: CuratedProfileSaveRequest): Promise<CuratedProfile> {
    const encodedId = encodeURIComponent(imageId)
    const response = await authFetch(`${this.baseUrl}/api/meme-from-text/profiles/${encodedId}`, {
      method: "PUT",
      headers: { "Accept": "application/json", "Content-Type": "application/json" },
      body: JSON.stringify(request),
    })
    if (!response.ok) throw new CuratorRequestError(response.status)
    return response.json()
  }

  async confirmCuratedProfile(imageId: string): Promise<CuratedProfile> {
    const encodedId = encodeURIComponent(imageId)
    const response = await authFetch(`${this.baseUrl}/api/meme-from-text/profiles/${encodedId}/confirm`, {
      method: "POST",
      headers: { "Accept": "application/json" },
    })
    if (!response.ok) throw new CuratorRequestError(response.status)
    return response.json()
  }

  async resetCuratedProfile(imageId: string): Promise<void> {
    const encodedId = encodeURIComponent(imageId)
    const response = await authFetch(`${this.baseUrl}/api/meme-from-text/profiles/${encodedId}`, {
      method: "DELETE",
    })
    if (!response.ok) throw new CuratorRequestError(response.status)
  }

  private async getDiscovery<T>(
    view: string, params: Record<string, string | number | boolean | string[] | undefined>, signal?: AbortSignal,
  ): Promise<T> {
    const query = new URLSearchParams()
    for (const [key, value] of Object.entries(params)) {
      if (value === undefined) continue
      query.set(key, Array.isArray(value) ? value.join(",") : String(value))
    }
    const text = query.toString()
    const response = await authFetch(`${this.baseUrl}/api/admin/discovery/${view}${text ? `?${text}` : ""}`, {
      headers: { "Accept": "application/json" }, signal,
    })
    if (!response.ok) {
      let detail = ""
      try {
        const body = await response.json()
        if (typeof body?.detail === "string") detail = body.detail
      } catch { /* not JSON: keep the empty detail */ }
      throw new DiscoveryRequestError(response.status, detail)
    }
    return response.json()
  }

  getDiscoveryMemes(params: MemesParams, signal?: AbortSignal): Promise<DiscoveryMemes> {
    return this.getDiscovery("memes", params, signal)
  }

  getDiscoveryQueries(params: QueriesParams, signal?: AbortSignal): Promise<DiscoveryQueries> {
    return this.getDiscovery("queries", params, signal)
  }

  getDiscoveryMisses(params: MissesParams, signal?: AbortSignal): Promise<DiscoveryMisses> {
    return this.getDiscovery("misses", params, signal)
  }

  async getProfileCoverage(): Promise<ProfileCoverage> {
    const response = await authFetch(`${this.baseUrl}/api/admin/profile-coverage`, {
      headers: { "Accept": "application/json" },
    })
    if (!response.ok) throw new CuratorRequestError(response.status)
    return response.json()
  }

  async getProfileCoverageImages(category: Category, cursor?: string, limit?: number): Promise<ProfileCoverageImages> {
    const params = new URLSearchParams()
    params.set("category", category)
    if (cursor !== undefined) params.set("cursor", cursor)
    if (limit !== undefined) params.set("limit", String(limit))
    const response = await authFetch(`${this.baseUrl}/api/admin/profile-coverage/images?${params.toString()}`, {
      headers: { "Accept": "application/json" },
    })
    if (!response.ok) throw new CuratorRequestError(response.status)
    return response.json()
  }

  async listRecutProposals(offset?: number, limit?: number): Promise<RecutProposalPage> {
    const params = new URLSearchParams()
    if (offset !== undefined) params.set("offset", String(offset))
    if (limit !== undefined) params.set("limit", String(limit))
    const query = params.toString()
    const response = await authFetch(`${this.baseUrl}/api/recut/proposals${query ? `?${query}` : ""}`, {
      headers: { "Accept": "application/json" },
    })
    if (!response.ok) throw new CuratorRequestError(response.status)
    return response.json()
  }

  async getRecutProposal(id: string): Promise<RecutProposalDetail> {
    const response = await authFetch(`${this.baseUrl}/api/recut/proposals/${encodeURIComponent(id)}`, {
      headers: { "Accept": "application/json" },
    })
    if (!response.ok) throw new CuratorRequestError(response.status)
    return response.json()
  }

  async getRecutStats(): Promise<RecutStats> {
    const response = await authFetch(`${this.baseUrl}/api/recut/stats`, { headers: { "Accept": "application/json" } })
    if (!response.ok) throw new CuratorRequestError(response.status)
    return response.json()
  }

  approveRecutProposal(id: string): Promise<RecutDecision> {
    return this.decideRecutProposal(id, "approve")
  }

  rejectRecutProposal(id: string): Promise<RecutDecision> {
    return this.decideRecutProposal(id, "reject")
  }

  async adjustRecutProposal(id: string, box: RecutAdjustRequest): Promise<RecutProposalDetail> {
    const response = await authFetch(`${this.baseUrl}/api/recut/proposals/${encodeURIComponent(id)}/adjust`, {
      method: "POST",
      headers: { "Accept": "application/json", "Content-Type": "application/json" },
      body: JSON.stringify({ x: box.x, y: box.y, w: box.w, h: box.h }),
    })
    if (!response.ok) throw new CuratorRequestError(response.status, await readDetailCode(response))
    return response.json()
  }

  private async decideRecutProposal(id: string, verb: "approve" | "reject"): Promise<RecutDecision> {
    const response = await authFetch(`${this.baseUrl}/api/recut/proposals/${encodeURIComponent(id)}/${verb}`, {
      method: "POST",
      headers: { "Accept": "application/json" },
    })
    if (!response.ok) throw new CuratorRequestError(response.status, await readDetailCode(response))
    return response.json()
  }

  async listComics(q?: string, offset?: number, limit?: number): Promise<ComicsPage> {
    const params = new URLSearchParams()
    if (q) params.set("q", q)
    if (offset !== undefined) params.set("offset", String(offset))
    if (limit !== undefined) params.set("limit", String(limit))
    const query = params.toString()
    return this.comicsJson(`/api/comics${query ? `?${query}` : ""}`)
  }

  createComics(name: string): Promise<ComicsDetail> {
    return this.comicsJson("/api/comics", "POST", { name })
  }

  getComics(id: string): Promise<ComicsDetail> {
    return this.comicsJson(`/api/comics/${encodeURIComponent(id)}`)
  }

  renameComics(id: string, name: string): Promise<ComicsDetail> {
    return this.comicsJson(`/api/comics/${encodeURIComponent(id)}`, "PATCH", { name })
  }

  async deleteComics(id: string): Promise<void> {
    await this.comicsFetch(`/api/comics/${encodeURIComponent(id)}`, "DELETE")
  }

  addComicsPanel(id: string, imageId: string, move?: boolean): Promise<ComicsDetail> {
    const body = move === undefined ? { imageId } : { imageId, move }
    return this.comicsJson(`/api/comics/${encodeURIComponent(id)}/panels`, "POST", body)
  }

  async removeComicsPanel(id: string, panelId: string): Promise<void> {
    await this.comicsFetch(`/api/comics/${encodeURIComponent(id)}/panels/${encodeURIComponent(panelId)}`, "DELETE")
  }

  reorderComicsPanels(id: string, panelIds: string[]): Promise<ComicsDetail> {
    return this.comicsJson(`/api/comics/${encodeURIComponent(id)}/panels/order`, "PUT", { panelIds })
  }

  buildComics(id: string, keepPanelIds: string[]): Promise<ComicsBuildResult> {
    return this.comicsJson(`/api/comics/${encodeURIComponent(id)}/build`, "POST", { keepPanelIds })
  }

  comicsAddability(imageIds: string[]): Promise<ComicsAddability> {
    const params = new URLSearchParams({ imageIds: imageIds.join(",") })
    return this.comicsJson(`/api/comics/addability?${params.toString()}`)
  }

  comicsByImage(imageId: string): Promise<ComicsByImage> {
    return this.comicsJson(`/api/comics/by-image/${encodeURIComponent(imageId)}`)
  }

  listComicsCandidates(offset?: number, limit?: number): Promise<ComicsCandidatePage> {
    const params = new URLSearchParams()
    if (offset !== undefined) params.set("offset", String(offset))
    if (limit !== undefined) params.set("limit", String(limit))
    const query = params.toString()
    return this.comicsJson(`/api/comics/candidates${query ? `?${query}` : ""}`)
  }

  acceptComicsCandidate(id: string, imageIds?: string[]): Promise<ComicsDetail> {
    const body = imageIds === undefined ? {} : { imageIds }
    return this.comicsJson(`/api/comics/candidates/${encodeURIComponent(id)}/accept`, "POST", body)
  }

  async dismissComicsCandidate(id: string): Promise<void> {
    await this.comicsFetch(`/api/comics/candidates/${encodeURIComponent(id)}/dismiss`, "POST")
  }

  comicsPreviewUrl(id: string, maxWidth: number, version: string): string {
    return `${this.baseUrl}/api/comics/${encodeURIComponent(id)}/preview?maxWidth=${maxWidth}&v=${encodeURIComponent(version)}`
  }

  async listPeopleUsers(): Promise<PeopleUsersResponse> {
    const response = await this.peopleFetch("/api/people/users")
    return response.json()
  }

  async listPeopleInvites(): Promise<PeopleInvitesResponse> {
    const response = await this.peopleFetch("/api/people/invites")
    return response.json()
  }

  async createPeopleInvite(request: CreateInviteRequest): Promise<PeopleInvite> {
    const response = await this.peopleFetch("/api/people/invites", "POST", request)
    return response.json()
  }

  async revokePeopleInvite(id: string): Promise<void> {
    await this.peopleFetch(`/api/people/invites/${encodeURIComponent(id)}/revoke`, "POST")
  }

  async changePersonRole(id: string, role: ChangeRoleRequest["role"]): Promise<PeopleUser> {
    const response = await this.peopleFetch(`/api/people/users/${encodeURIComponent(id)}/role`, "POST", { role })
    return response.json()
  }

  async disablePerson(id: string): Promise<PeopleUser> {
    const response = await this.peopleFetch(`/api/people/users/${encodeURIComponent(id)}/disable`, "POST")
    return response.json()
  }

  async enablePerson(id: string): Promise<PeopleUser> {
    const response = await this.peopleFetch(`/api/people/users/${encodeURIComponent(id)}/enable`, "POST")
    return response.json()
  }

  async revokePersonSessions(id: string): Promise<PeopleRevokedResponse> {
    const response = await this.peopleFetch(`/api/people/users/${encodeURIComponent(id)}/revoke-sessions`, "POST")
    return response.json()
  }

  /** Same-origin call of an admin people route; the session cookie is the only credential. A refusal carries the reason code, never the server text. */
  private async peopleFetch(path: string, method = "GET", body?: unknown): Promise<Response> {
    const headers: Record<string, string> = { "Accept": "application/json" }
    if (body !== undefined) headers["Content-Type"] = "application/json"
    const response = await authFetch(`${this.baseUrl}${path}`, {
      method, headers, body: body === undefined ? undefined : JSON.stringify(body),
    })
    if (!response.ok) throw new PeopleRequestError(response.status, await readDetailCode(response))
    return response
  }

  async getContributionContext(imageId: string): Promise<ContributionContext> {
    const response = await this.contributionFetch(`/api/contributions/context/${encodeURIComponent(imageId)}`)
    return response.json()
  }

  async suggestNote(request: ContributionNoteRequest): Promise<Contribution> {
    const response = await this.contributionFetch("/api/contributions/notes", "POST", request)
    return response.json()
  }

  async suggestFlag(request: ContributionFlagRequest): Promise<Contribution> {
    const response = await this.contributionFetch("/api/contributions/flags", "POST", request)
    return response.json()
  }

  async listMyContributions(cursor?: string): Promise<ContributionPage> {
    const query = cursor ? `?cursor=${encodeURIComponent(cursor)}` : ""
    const response = await this.contributionFetch(`/api/contributions/mine${query}`)
    return response.json()
  }

  async withdrawContribution(id: string): Promise<Contribution> {
    const response = await this.contributionFetch(`/api/contributions/${encodeURIComponent(id)}/withdraw`, "POST")
    return response.json()
  }

  async listContributionReview(
    params: { kind?: "note" | "flag"; user?: string; state?: "pending" | "decided" | "all"; cursor?: string },
  ): Promise<ContributionReviewPage> {
    const query = new URLSearchParams()
    for (const [key, value] of Object.entries(params)) if (value) query.set(key, value)
    const text = query.toString()
    const response = await this.contributionFetch(`/api/admin/contributions${text ? `?${text}` : ""}`)
    return response.json()
  }

  async listContributionContributors(): Promise<ContributionContributor[]> {
    const response = await this.contributionFetch("/api/admin/contributions/contributors")
    return response.json()
  }

  async decideContribution(id: string, request: ContributionDecideRequest): Promise<ContributionReviewItem> {
    const response = await this.contributionFetch(`/api/admin/contributions/${encodeURIComponent(id)}/decide`, "POST", request)
    return response.json()
  }

  /** Same-origin call of a contributions route; the session cookie is the only credential. A refusal carries the status and reason code, never the server text. */
  private async contributionFetch(path: string, method = "GET", body?: unknown): Promise<Response> {
    const headers: Record<string, string> = { "Accept": "application/json" }
    if (body !== undefined) headers["Content-Type"] = "application/json"
    const response = await authFetch(`${this.baseUrl}${path}`, {
      method, headers, body: body === undefined ? undefined : JSON.stringify(body),
    })
    if (!response.ok) throw new ContributionRequestError(response.status, await readDetailCode(response))
    return response
  }

  private async comicsFetch(path: string, method = "GET", body?: unknown): Promise<Response> {
    const headers: Record<string, string> = { "Accept": "application/json" }
    if (body !== undefined) headers["Content-Type"] = "application/json"
    const response = await authFetch(`${this.baseUrl}${path}`, {
      method,
      headers,
      body: body === undefined ? undefined : JSON.stringify(body),
    })
    if (!response.ok) throw new ComicsRequestError(response.status, await readDetailObject(response))
    return response
  }

  private async comicsJson<T>(path: string, method = "GET", body?: unknown): Promise<T> {
    return (await this.comicsFetch(path, method, body)).json()
  }
}

/** The `detail` object of an error body; empty when the body is not JSON or the detail is a string or missing. */
async function readDetailObject(response: Response): Promise<Record<string, unknown>> {
  try {
    const detail = (await response.json())?.detail
    return detail && typeof detail === "object" && !Array.isArray(detail) ? (detail as Record<string, unknown>) : {}
  } catch {
    return {}
  }
}

/** The reason code of a 409 (FastAPI's string `detail`); undefined when the body has none. */
async function readDetailCode(response: Response): Promise<string | undefined> {
  try {
    const detail = (await response.json())?.detail
    return typeof detail === "string" ? detail : undefined
  } catch {
    return undefined
  }
}

/** Server messages only: FastAPI's 422 items also echo the rejected `input`, which must never reach the UI. */
async function readValidationMessages(response: Response): Promise<string[]> {
  try {
    const body = await response.json()
    const detail = body?.detail
    if (!Array.isArray(detail)) return typeof detail === "string" ? [detail] : []
    return detail
      .map((item: unknown) => (typeof item === "string" ? item : (item as { msg?: unknown })?.msg))
      .filter((message): message is string => typeof message === "string")
  } catch {
    return []
  }
}
