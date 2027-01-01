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
  RecutAdjustRequest, RecutDecision, RecutProposalDetail, RecutProposalPage, RecutStats, MemePopularity, MemeSaves, MemeImpressions, TrendingMemesResponse,
  LookConcept, LookConceptList, LookSuggestionPage, LookSuggestionDetail, LookCandidatePage, LookConceptCreateRequest,
  ConceptLookCreateRequest, LookApplyRequest,
  ComicsPage, ComicsDetail, ComicsAddability, ComicsByImage, ComicsBuildResult, ComicsCandidatePage,
  PeopleUser, PeopleInvite, PeopleUsersResponse, PeopleInvitesResponse, CreateInviteRequest, ChangeRoleRequest, HiddenImagePage, PeopleRevokedResponse,
  Contribution, ContributionContext, ContributionFlagRequest, ContributionNoteRequest, ContributionPage,
  ContributionContributor, ContributionDecideRequest, ContributionReviewItem, ContributionReviewPage,
} from "../types/generated/all";
import type { Category } from "../curator/types";
import type {
  DiscoveryMemes, DiscoveryMisses, DiscoveryQueries, MemesParams, MissesParams, QueriesParams,
} from "../discovery/types";

export type IngestionTier = "tier_a" | "tier_b"

/** A review call answered 409 "bulk_required": several bulks are open and none was named. */
export class BulkRequiredError extends Error {
  constructor() {
    super("bulk_required")
    this.name = "BulkRequiredError"
  }
}

/** Server-side filters of the admin run history: status is one of the run statuses, name a part of the batch name. */
export type BatchRunFilters = { status?: string; name?: string }

export interface MemesApi {
  searchMemes(request: MemeSearchRequest): Promise<MemeSearchResponse>

  searchMemeFromText(request: MemeFromTextRequest, signal?: AbortSignal): Promise<MemeFromTextResponse>

  getTaxonomy(): Promise<TaxonomyResponse>

  iterateUntaggedMemes(limit?: number, cursor?: string): Promise<MemeSearchResponse>

  getTrendingMemes(limit?: number, cursor?: string, window?: "all" | "30d"): Promise<TrendingMemesResponse>

  iterateNoOcrMemes(limit?: number, cursor?: string): Promise<MemeSearchResponse>

  iterateDuplicates(limit?: number, cursor?: string, threshold?: number, direction?: "forward" | "backward"): Promise<MemeSearchResponse>;

  dismissDuplicateCluster(clusterId: number, memberIds?: string[]): Promise<DuplicateDismissResponse>;

  getClusterSimilarity(clusterId: number): Promise<ClusterSimilarityResponse>;

  undoDismissDuplicates(pairs: DuplicatePair[]): Promise<void>;

  listDuplicateDecisions(limit?: number, offset?: number): Promise<DuplicateDecisionListResponse>;

  iterateFlaggedMemes(limit?: number, cursor?: string): Promise<MemeSearchResponse>;

  similarMemes(id: string, source?: "image" | "description", options?: { limit?: number; record?: boolean }): Promise<MemeSearchResponse>

  getDescriptions(id: string): Promise<ImageDescription[]>

  getMemePopularity(id: string): Promise<MemePopularity>

  setMemePopularity(id: string, popularity: number): Promise<MemePopularity>

  getMemeSaves(id: string): Promise<MemeSaves>

  getMemeImpressions(id: string): Promise<MemeImpressions>

  /** The "I didn't find it" press for the search with this id (epic meme-popularity, S6). */
  reportNotFound(searchId: string): Promise<void>

  setDescriptionFeedback(imageId: string, promptKey: string, action: "approve" | "reject"): Promise<{ feedback?: string }>

  setDescriptionNote(imageId: string, text: string): Promise<void>

  deleteDescriptionNote(imageId: string): Promise<void>

  getImageUrl(meme: Meme): string;

  getImageUrlById(imageId: string): string;
  /** Absolute URL of the backend's share preview page for a meme (always ends in /api/share/<id>). */
  getShareUrlById(imageId: string): string;

  listConcepts(): Promise<Concept[]>;

  getTopImagesForConcept(conceptId: number): Promise<MemeSearchResponse>;

  getTopConceptsForImage(imageId: string): Promise<Concept[]>;

  getMeme(id: string): Promise<Meme>;

  getConcept(id: number): Promise<Concept>;

  markImageIsFlagged(id: string, reason?: string, duplicateOf?: string): Promise<void>;

  unmarkImageIsFlagged(id: string): Promise<void>;

  getImageIsFlagged(id: string): Promise<boolean>;

  getRecommendations(q?: string, limit?: number, cursor?: string): Promise<MemeSearchResponse>;

  getTrendsDates(label?: string, name?: string): Promise<string[]>;
  getLatestTrendsRun(date: string): Promise<TrendsRun>;
  getTrendsRun(runId: string, minValue?: number): Promise<TrendEntry[]>;
  getTrendsHistory(label: string, name: string): Promise<TrendHistoryEntry[]>;

  /** Dev only: POST /api/uploads into the ingestion inbox. */
  uploadMemes(files: File[]): Promise<UploadResponse>;
  /** A contributor's upload on prod (auth A6): POST /api/contributions/uploads, the same answer shape. A refusal throws
   *  ContributionRequestError with the status and the reason code only (none for the edge's bare 413). */
  uploadContributions(files: File[]): Promise<UploadResponse>;

  getStatistics(options?: { live?: boolean }): Promise<StatisticsResponse>;

  /** Resolves to null (not a rejection) when no ingestion run is currently in progress. */
  getIngestionRunStatus(bulkId?: string): Promise<IngestionRunStatus | null>;
  getIngestionPending(bulkId?: string): Promise<IngestionPendingImage[]>;
  getIngestionClusters(tier: IngestionTier, cursor?: string, bulkId?: string): Promise<IngestionClusterPage>;
  getIngestionTierBReview(cursor?: string, bulkId?: string): Promise<IngestionTierBReviewPage>;
  resolveIngestionCluster(tier: IngestionTier, decisions: IngestionDecision[], bulkId?: string): Promise<IngestionResolveResponse>;
  /** Open bulks by default; includeClosed adds completed, aborted and merged ones. */
  listIngestionBulks(includeClosed?: boolean): Promise<IngestionBulkList>;
  getIngestionBulk(bulkId: string): Promise<IngestionBulk>;
  /** Triggers ingest_auto_prep; the new bulk shows up in listIngestionBulks a moment later. */
  startIngestionBulk(request: IngestionBulkStartRequest): Promise<RunTriggerResponse>;
  /** Folds the bulk into `into`; rejects with the server's reason as the message when refused (409). */
  mergeIngestionBulk(bulkId: string, into: string): Promise<IngestionBulk>;
  undoIngestionReject(imageId: string): Promise<IngestionUndoRejectResponse>;

  listBatchNames(): Promise<BatchNamesResponse>;
  triggerBatchRun(batchName: string, body?: RunTriggerRequest): Promise<RunTriggerResponse>;
  listBatchRuns(limit?: number, offset?: number, filters?: BatchRunFilters): Promise<RunListResponse>;
  getBatchMetrics(process: string, limit?: number): Promise<BatchMetricsResponse>;

  putRating(request: RatingRequest): Promise<RatingResponse>;
  deleteRating(queryHash: string, imageId: string): Promise<void>;
  getRatings(queryHash: string): Promise<RatingsResponse>;
  forgetRatingText(queryHash: string): Promise<void>;

  getCuratedProfile(imageId: string): Promise<CuratedProfile>;
  saveCuratedProfile(imageId: string, request: CuratedProfileSaveRequest): Promise<CuratedProfile>;
  confirmCuratedProfile(imageId: string): Promise<CuratedProfile>;
  resetCuratedProfile(imageId: string): Promise<void>;
  getProfileCoverage(): Promise<ProfileCoverage>;
  getProfileCoverageImages(category: Category, cursor?: string, limit?: number): Promise<ProfileCoverageImages>;
  getDiscoveryMemes(params: MemesParams, signal?: AbortSignal): Promise<DiscoveryMemes>
  getDiscoveryQueries(params: QueriesParams, signal?: AbortSignal): Promise<DiscoveryQueries>
  getDiscoveryMisses(params: MissesParams, signal?: AbortSignal): Promise<DiscoveryMisses>
  listRecutProposals(offset?: number, limit?: number): Promise<RecutProposalPage>
  getRecutProposal(id: string): Promise<RecutProposalDetail>
  getRecutStats(): Promise<RecutStats>
  approveRecutProposal(id: string): Promise<RecutDecision>
  rejectRecutProposal(id: string): Promise<RecutDecision>
  adjustRecutProposal(id: string, box: RecutAdjustRequest): Promise<RecutProposalDetail>

  listComics(q?: string, offset?: number, limit?: number): Promise<ComicsPage>
  createComics(name: string): Promise<ComicsDetail>
  getComics(id: string): Promise<ComicsDetail>
  renameComics(id: string, name: string): Promise<ComicsDetail>
  deleteComics(id: string): Promise<void>
  addComicsPanel(id: string, imageId: string, move?: boolean): Promise<ComicsDetail>
  removeComicsPanel(id: string, panelId: string): Promise<void>
  reorderComicsPanels(id: string, panelIds: string[]): Promise<ComicsDetail>

  buildComics(id: string, keepPanelIds: string[]): Promise<ComicsBuildResult>
  comicsAddability(imageIds: string[]): Promise<ComicsAddability>
  comicsByImage(imageId: string): Promise<ComicsByImage>
  listComicsCandidates(offset?: number, limit?: number): Promise<ComicsCandidatePage>
  /** Makes a draft comics from the suggestion (all its images, or the ordered subset `imageIds`). */
  acceptComicsCandidate(id: string, imageIds?: string[]): Promise<ComicsDetail>
  dismissComicsCandidate(id: string): Promise<void>
  comicsPreviewUrl(id: string, maxWidth: number, version: string): string

  /** Concepts built from reviewed image groups (dev only). A refusal throws LookConceptRequestError with the reason code. */
  listLookSuggestions(offset?: number, limit?: number): Promise<LookSuggestionPage>
  getLookSuggestion(id: number, offset?: number, limit?: number): Promise<LookSuggestionDetail>
  dismissLookSuggestion(id: number): Promise<void>
  listLookConcepts(): Promise<LookConceptList>
  getLookConcept(id: number): Promise<LookConcept>
  createLookConcept(request: LookConceptCreateRequest): Promise<LookConcept>
  addConceptLook(conceptId: number, request: ConceptLookCreateRequest): Promise<LookConcept>
  renameLookConcept(id: number, name: string): Promise<LookConcept>
  deleteLookConcept(id: number): Promise<void>
  deleteConceptLook(conceptId: number, lookId: number): Promise<void>
  listLookCandidates(conceptId: number, lookId: number, offset?: number, limit?: number): Promise<LookCandidatePage>
  applyLookReview(conceptId: number, lookId: number, request: LookApplyRequest): Promise<LookConcept>

  /** Admin people management (auth A2). A refusal throws PeopleRequestError with the reason code. */
  listPeopleUsers(): Promise<PeopleUsersResponse>
  listPeopleInvites(): Promise<PeopleInvitesResponse>
  createPeopleInvite(request: CreateInviteRequest): Promise<PeopleInvite>
  revokePeopleInvite(id: string): Promise<void>
  changePersonRole(id: string, role: ChangeRoleRequest["role"]): Promise<PeopleUser>
  disablePerson(id: string): Promise<PeopleUser>
  enablePerson(id: string): Promise<PeopleUser>
  revokePersonSessions(id: string): Promise<PeopleRevokedResponse>

  /** The takedown switch (#343), admins only. A refusal throws HiddenRequestError. */
  hideMeme(id: string, note: string | null): Promise<void>
  unhideMeme(id: string): Promise<void>
  listHiddenMemes(cursor?: string): Promise<HiddenImagePage>

  /** Contributions on prod (auth A4). A refusal throws ContributionRequestError with the status and the reason code only. */
  getContributionContext(imageId: string): Promise<ContributionContext>
  suggestNote(request: ContributionNoteRequest): Promise<Contribution>
  suggestFlag(request: ContributionFlagRequest): Promise<Contribution>
  listMyContributions(cursor?: string): Promise<ContributionPage>
  withdrawContribution(id: string): Promise<Contribution>

  /** The owner's review of pulled contributions (auth A5, dev only). A refusal throws ContributionRequestError with the status and code only. */
  listContributionReview(params: { kind?: "note" | "flag" | "upload"; user?: string; state?: "pending" | "decided" | "all"; cursor?: string }): Promise<ContributionReviewPage>
  listContributionContributors(): Promise<ContributionContributor[]>
  decideContribution(id: string, request: ContributionDecideRequest): Promise<ContributionReviewItem>
}
