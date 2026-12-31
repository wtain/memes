// GENERATED — do not edit by hand.
// Source: shared/schemas/*.schema.json
// Regenerate: python AndroidClient/scripts/generate_dtos.py

package com.memebrowser.app.data.model

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.JsonObject


@Serializable
data class AuthNonce(
    @SerialName("nonce") val nonce: String
)

@Serializable
data class AuthTokenRequest(
    @SerialName("idToken") val idToken: String
)

@Serializable
data class AuthUser(
    @SerialName("displayName") val displayName: String,
    @SerialName("role") val role: String
)

@Serializable
data class AxisExplanation(
    @SerialName("axis") val axis: String,
    @SerialName("score") val score: Float,
    @SerialName("weight") val weight: Float,
    @SerialName("contribution") val contribution: Float,
    @SerialName("neutral") val neutral: Boolean,
    @SerialName("queryValues") val queryValues: List<String>,
    @SerialName("matched") val matched: List<JsonObject>
)

@Serializable
data class BatchMetricsBucket(
    @SerialName("counts") val counts: JsonObject,
    @SerialName("metrics") val metrics: JsonObject
)

@Serializable
data class BatchMetricsItem(
    @SerialName("run_id") val run_id: String,
    @SerialName("run_created_at") val run_created_at: String,
    @SerialName("counts") val counts: JsonObject,
    @SerialName("metrics") val metrics: JsonObject
)

@Serializable
data class BatchNamesResponse(
    @SerialName("names") val names: List<String>
)

@Serializable
data class BatchProgress(
    @SerialName("label") val label: String?,
    @SerialName("unit") val unit: String?,
    @SerialName("done") val done: Int?,
    @SerialName("total") val total: Int?,
    @SerialName("rate_per_min") val rate_per_min: Float?,
    @SerialName("step") val step: JsonObject?,
    @SerialName("updated_at") val updated_at: String
)

@Serializable
data class CapabilitiesAuth(
    @SerialName("googleWebClientId") val googleWebClientId: String?,
    @SerialName("anonymousAccess") val anonymousAccess: String,
    @SerialName("guestAccess") val guestAccess: Boolean? = null
)

@Serializable
data class CapabilitiesFeatures(
    @SerialName("memeFromText") val memeFromText: Boolean,
    @SerialName("concepts") val concepts: Boolean,
    @SerialName("trends") val trends: Boolean,
    @SerialName("comics") val comics: Boolean,
    @SerialName("ratings") val ratings: Boolean,
    @SerialName("statistics") val statistics: Boolean,
    @SerialName("uploads") val uploads: Boolean,
    @SerialName("history") val history: Boolean,
    @SerialName("admin") val admin: Boolean,
    @SerialName("contribute") val contribute: Boolean? = null,
    @SerialName("managePeople") val managePeople: Boolean? = null,
    @SerialName("hiddenMemes") val hiddenMemes: Boolean? = null
)

@Serializable
data class ChangeRoleRequest(
    @SerialName("role") val role: String
)

@Serializable
data class ClusterSimilarityCandidate(
    @SerialName("distance") val distance: Float,
    @SerialName("source") val source: String
)

@Serializable
data class ComicsAddabilityItem(
    @SerialName("imageId") val imageId: String,
    @SerialName("addable") val addable: Boolean,
    @SerialName("reason") val reason: String?,
    @SerialName("comicsId") val comicsId: String?,
    @SerialName("comicsName") val comicsName: String?
)

@Serializable
data class ComicsAddPanelRequest(
    @SerialName("imageId") val imageId: String,
    @SerialName("move") val move: Boolean? = null
)

@Serializable
data class ComicsBuildRequest(
    @SerialName("keepPanelIds") val keepPanelIds: List<String>? = null
)

@Serializable
data class ComicsByImageComics(
    @SerialName("id") val id: String,
    @SerialName("name") val name: String,
    @SerialName("state") val state: String,
    @SerialName("position") val position: Int
)

@Serializable
data class ComicsCandidateAcceptRequest(
    @SerialName("imageIds") val imageIds: List<String>? = null
)

@Serializable
data class ComicsCandidateImage(
    @SerialName("id") val id: String,
    @SerialName("filename") val filename: String,
    @SerialName("width") val width: Int?,
    @SerialName("height") val height: Int?
)

@Serializable
data class ComicsCreateRequest(
    @SerialName("name") val name: String
)

@Serializable
data class ComicsPanel(
    @SerialName("id") val id: String,
    @SerialName("position") val position: Int,
    @SerialName("imageId") val imageId: String?,
    @SerialName("sourceFilename") val sourceFilename: String,
    @SerialName("kept") val kept: Boolean,
    @SerialName("sourceImageId") val sourceImageId: String
)

@Serializable
data class ComicsReorderRequest(
    @SerialName("panelIds") val panelIds: List<String>
)

@Serializable
data class ComicsSummary(
    @SerialName("id") val id: String,
    @SerialName("name") val name: String,
    @SerialName("state") val state: String,
    @SerialName("panelCount") val panelCount: Int,
    @SerialName("coverImageId") val coverImageId: String?,
    @SerialName("createdAt") val createdAt: String,
    @SerialName("builtAt") val builtAt: String?
)

@Serializable
data class Concept(
    @SerialName("id") val id: Int,
    @SerialName("name") val name: String
)

@Serializable
data class ConceptLookCreateRequest(
    @SerialName("suggestionId") val suggestionId: Int,
    @SerialName("approvedIds") val approvedIds: List<String>,
    @SerialName("rejectedIds") val rejectedIds: List<String>
)

@Serializable
data class ContributionContributor(
    @SerialName("userId") val userId: String,
    @SerialName("displayName") val displayName: String?,
    @SerialName("disabled") val disabled: Boolean,
    @SerialName("pending") val pending: Int
)

@Serializable
data class ContributionDecideRequest(
    @SerialName("decision") val decision: String,
    @SerialName("comment") val comment: String? = null,
    @SerialName("finalText") val finalText: String? = null,
    @SerialName("duplicateOf") val duplicateOf: String? = null
)

@Serializable
data class ContributionFlagRequest(
    @SerialName("imageId") val imageId: String,
    @SerialName("reason") val reason: String,
    @SerialName("comment") val comment: String? = null,
    @SerialName("duplicateOf") val duplicateOf: String? = null
)

@Serializable
data class ContributionNoteRequest(
    @SerialName("imageId") val imageId: String,
    @SerialName("text") val text: String
)

@Serializable
data class ContributionReviewItem(
    @SerialName("id") val id: String,
    @SerialName("kind") val kind: String,
    @SerialName("contributorId") val contributorId: String,
    @SerialName("contributorName") val contributorName: String?,
    @SerialName("contributorDisabled") val contributorDisabled: Boolean,
    @SerialName("imageId") val imageId: String?,
    @SerialName("imageUrl") val imageUrl: String?,
    @SerialName("payload") val payload: JsonObject?,
    @SerialName("payloadProblem") val payloadProblem: String?,
    @SerialName("status") val status: String,
    @SerialName("createdAt") val createdAt: String,
    @SerialName("decision") val decision: JsonObject?,
    @SerialName("earlierDecision") val earlierDecision: JsonObject?,
    @SerialName("imageStatus") val imageStatus: String?,
    @SerialName("currentNote") val currentNote: String?,
    @SerialName("currentlyFlagged") val currentlyFlagged: Boolean,
    @SerialName("alreadyFlagged") val alreadyFlagged: Boolean
)

@Serializable
data class Contribution(
    @SerialName("id") val id: String,
    @SerialName("kind") val kind: String,
    @SerialName("imageId") val imageId: String?,
    @SerialName("imageUrl") val imageUrl: String?,
    @SerialName("payload") val payload: JsonObject,
    @SerialName("status") val status: String,
    @SerialName("createdAt") val createdAt: String,
    @SerialName("statusChangedAt") val statusChangedAt: String,
    @SerialName("decision") val decision: JsonObject?
)

@Serializable
data class CreateInviteRequest(
    @SerialName("email") val email: String,
    @SerialName("role") val role: String
)

@Serializable
data class CuratedProfile(
    @SerialName("imageId") val imageId: String,
    @SerialName("exists") val exists: Boolean,
    @SerialName("humanVerified") val humanVerified: Boolean,
    @SerialName("needsReview") val needsReview: Boolean,
    @SerialName("taxonomyVersion") val taxonomyVersion: Int?,
    @SerialName("currentTaxonomyVersion") val currentTaxonomyVersion: Int,
    @SerialName("situation") val situation: String?,
    @SerialName("situationConfidence") val situationConfidence: Float?,
    @SerialName("useWhen") val useWhen: String?,
    @SerialName("values") val values: JsonObject,
    @SerialName("vector") val vector: String,
    @SerialName("extractedAt") val extractedAt: String?,
    @SerialName("updatedAt") val updatedAt: String?
)

@Serializable
data class CuratedProfileSaveRequest(
    @SerialName("situation") val situation: String?,
    @SerialName("useWhen") val useWhen: String?,
    @SerialName("values") val values: JsonObject
)

@Serializable
data class DescriptionFeedbackResponse(
    @SerialName("feedback") val feedback: String? = null
)

@Serializable
data class DiscoveryMemes(
    @SerialName("windowDays") val windowDays: Int,
    @SerialName("sources") val sources: List<String>,
    @SerialName("impressionsAvailable") val impressionsAvailable: Boolean,
    @SerialName("items") val items: List<JsonObject>
)

@Serializable
data class DiscoveryMisses(
    @SerialName("status") val status: String,
    @SerialName("cutoff") val cutoff: String?,
    @SerialName("gapMinutes") val gapMinutes: Int,
    @SerialName("kind") val kind: String,
    @SerialName("items") val items: List<JsonObject>
)

@Serializable
data class DiscoveryQueries(
    @SerialName("kind") val kind: String,
    @SerialName("items") val items: List<JsonObject>
)

@Serializable
data class DuplicateDecisionItem(
    @SerialName("image_id1") val image_id1: String,
    @SerialName("filename1") val filename1: String,
    @SerialName("image_id2") val image_id2: String,
    @SerialName("filename2") val filename2: String,
    @SerialName("decided_at") val decided_at: String
)

@Serializable
data class DuplicateDismissRequest(
    @SerialName("member_ids") val member_ids: List<String>? = null
)

@Serializable
data class DuplicatePair(
    @SerialName("image_id1") val image_id1: String,
    @SerialName("image_id2") val image_id2: String
)

@Serializable
data class FacetBucket(
    @SerialName("value") val value: String,
    @SerialName("count") val count: Float
)

@Serializable
data class FailedFile(
    @SerialName("original_filename") val original_filename: String,
    @SerialName("reason") val reason: String,
    @SerialName("index") val index: Int? = null
)

@Serializable
data class HealthResponse(
    @SerialName("backend") val backend: Boolean,
    @SerialName("database") val database: Boolean
)

@Serializable
data class HiddenImage(
    @SerialName("imageId") val imageId: String,
    @SerialName("imageUrl") val imageUrl: String?,
    @SerialName("note") val note: String?,
    @SerialName("hiddenAt") val hiddenAt: String,
    @SerialName("hiddenBy") val hiddenBy: String?
)

@Serializable
data class HideImageRequest(
    @SerialName("note") val note: String? = null
)

@Serializable
data class ImageDescription(
    @SerialName("promptKey") val promptKey: String,
    @SerialName("text") val text: String,
    @SerialName("modelUsed") val modelUsed: String,
    @SerialName("createdAt") val createdAt: String,
    @SerialName("feedback") val feedback: String? = null
)

@Serializable
data class IngestionBulk(
    @SerialName("id") val id: String,
    @SerialName("name") val name: String,
    @SerialName("status") val status: String,
    @SerialName("stage") val stage: String,
    @SerialName("created_at") val created_at: String,
    @SerialName("completed_at") val completed_at: String?,
    @SerialName("merged_into") val merged_into: String?,
    @SerialName("stats") val stats: JsonObject?,
    @SerialName("pending_count") val pending_count: Int,
    @SerialName("tier_remaining") val tier_remaining: Int?,
    @SerialName("job_running") val job_running: Boolean
)

@Serializable
data class IngestionBulkMergeRequest(
    @SerialName("into") val into: String
)

@Serializable
data class IngestionBulkStartRequest(
    @SerialName("limit") val limit: Int? = null,
    @SerialName("name") val name: String? = null
)

@Serializable
data class IngestionClusterEdge(
    @SerialName("image_id1") val image_id1: String,
    @SerialName("image_id2") val image_id2: String,
    @SerialName("distance") val distance: Float,
    @SerialName("match_source") val match_source: String?,
    @SerialName("distance_source") val distance_source: String?
)

@Serializable
data class IngestionClusterMember(
    @SerialName("image_id") val image_id: String,
    @SerialName("filename") val filename: String,
    @SerialName("status") val status: String,
    @SerialName("ocr_text") val ocr_text: String?,
    @SerialName("text_heavy") val text_heavy: Boolean? = null
)

@Serializable
data class IngestionDecision(
    @SerialName("image_id") val image_id: String,
    @SerialName("decision") val decision: String
)

@Serializable
data class IngestionFailedDecision(
    @SerialName("image_id") val image_id: String,
    @SerialName("decision") val decision: String,
    @SerialName("error") val error: String
)

@Serializable
data class IngestionMoveFailure(
    @SerialName("image_id") val image_id: String,
    @SerialName("error") val error: String
)

@Serializable
data class IngestionPendingImage(
    @SerialName("image_id") val image_id: String,
    @SerialName("filename") val filename: String,
    @SerialName("created_at") val created_at: String
)

@Serializable
data class IngestionRunStatus(
    @SerialName("run_id") val run_id: String,
    @SerialName("bulk_name") val bulk_name: String? = null,
    @SerialName("status") val status: String,
    @SerialName("stage") val stage: String?,
    @SerialName("stats") val stats: JsonObject?,
    @SerialName("tier_remaining") val tier_remaining: Int?,
    @SerialName("blocked_total") val blocked_total: Int?,
    @SerialName("created_at") val created_at: String,
    @SerialName("completed_at") val completed_at: String?
)

@Serializable
data class IngestionUndoRejectResponse(
    @SerialName("image_id") val image_id: String,
    @SerialName("status") val status: String
)

@Serializable
data class LookApplyRequest(
    @SerialName("approvedIds") val approvedIds: List<String>,
    @SerialName("rejectedIds") val rejectedIds: List<String>,
    @SerialName("sureMax") val sureMax: Float?,
    @SerialName("possibleMax") val possibleMax: Float
)

@Serializable
data class LookConceptCreateRequest(
    @SerialName("kind") val kind: String,
    @SerialName("name") val name: String,
    @SerialName("suggestionId") val suggestionId: Int,
    @SerialName("approvedIds") val approvedIds: List<String>,
    @SerialName("rejectedIds") val rejectedIds: List<String>
)

@Serializable
data class LookConceptLook(
    @SerialName("id") val id: Int,
    @SerialName("sureMax") val sureMax: Float?,
    @SerialName("possibleMax") val possibleMax: Float,
    @SerialName("approvedCount") val approvedCount: Int
)

@Serializable
data class LookConceptRenameRequest(
    @SerialName("name") val name: String
)

@Serializable
data class LookConceptSummary(
    @SerialName("id") val id: Int,
    @SerialName("kind") val kind: String,
    @SerialName("name") val name: String,
    @SerialName("lookCount") val lookCount: Int,
    @SerialName("approved") val approved: Int,
    @SerialName("sure") val sure: Int,
    @SerialName("possible") val possible: Int,
    @SerialName("coverImageId") val coverImageId: String?
)

@Serializable
data class LookImage(
    @SerialName("id") val id: String,
    @SerialName("filename") val filename: String,
    @SerialName("width") val width: Int?,
    @SerialName("height") val height: Int?,
    @SerialName("distance") val distance: Float?,
    @SerialName("verdict") val verdict: String?
)

@Serializable
data class MemeImpressions(
    @SerialName("imageId") val imageId: String,
    @SerialName("count") val count: Int,
    @SerialName("countWindow") val countWindow: Int,
    @SerialName("windowDays") val windowDays: Int,
    @SerialName("lastShownAt") val lastShownAt: String?
)

@Serializable
data class MemePopularityUpdate(
    @SerialName("popularity") val popularity: Int
)

@Serializable
data class MemeSaves(
    @SerialName("imageId") val imageId: String,
    @SerialName("count") val count: Int,
    @SerialName("lastSavedAt") val lastSavedAt: String?
)

@Serializable
data class MemeTag(
    @SerialName("name") val name: String,
    @SerialName("category") val category: String? = null,
    @SerialName("score") val score: Float? = null,
    @SerialName("source") val source: String? = null
)

@Serializable
data class PageViewBeacon(
    @SerialName("client") val client: String,
    @SerialName("page") val page: String
)

@Serializable
data class PeopleInvite(
    @SerialName("id") val id: String,
    @SerialName("email") val email: String,
    @SerialName("role") val role: String,
    @SerialName("state") val state: String,
    @SerialName("createdAt") val createdAt: String?,
    @SerialName("expiresAt") val expiresAt: String
)

@Serializable
data class PeopleRevokedResponse(
    @SerialName("revoked") val revoked: Int
)

@Serializable
data class PeopleUser(
    @SerialName("id") val id: String,
    @SerialName("displayName") val displayName: String,
    @SerialName("email") val email: String,
    @SerialName("role") val role: String,
    @SerialName("status") val status: String,
    @SerialName("lastLoginAt") val lastLoginAt: String?,
    @SerialName("isSelf") val isSelf: Boolean
)

@Serializable
data class PopularityBreakdownRow(
    @SerialName("source") val source: String,
    @SerialName("count") val count: Int
)

@Serializable
data class ProfileCoverage(
    @SerialName("active") val active: Int,
    @SerialName("profiled") val profiled: Int,
    @SerialName("withoutProfile") val withoutProfile: Int,
    @SerialName("humanVerified") val humanVerified: Int,
    @SerialName("needsReview") val needsReview: Int,
    @SerialName("staleTaxonomy") val staleTaxonomy: Int,
    @SerialName("failed") val failed: Int,
    @SerialName("pendingVector") val pendingVector: Int,
    @SerialName("currentTaxonomyVersion") val currentTaxonomyVersion: Int,
    @SerialName("lastRuns") val lastRuns: JsonObject
)

@Serializable
data class ProfileCoverageImages(
    @SerialName("items") val items: List<JsonObject>,
    @SerialName("nextCursor") val nextCursor: String?,
    @SerialName("total") val total: Int
)

@Serializable
data class ProfileValue(
    @SerialName("key") val key: String,
    @SerialName("confidence") val confidence: Float,
    @SerialName("source") val source: String
)

@Serializable
data class RatingItem(
    @SerialName("imageId") val imageId: String,
    @SerialName("grade") val grade: Int
)

@Serializable
data class RatingRequest(
    @SerialName("text") val text: String,
    @SerialName("imageId") val imageId: String,
    @SerialName("grade") val grade: Int,
    @SerialName("rank") val rank: Int,
    @SerialName("reading") val reading: String,
    @SerialName("parserVersion") val parserVersion: String,
    @SerialName("taxonomyVersion") val taxonomyVersion: Int,
    @SerialName("degraded") val degraded: Boolean,
    @SerialName("fallback") val fallback: String,
    @SerialName("language") val language: String
)

@Serializable
data class RatingResponse(
    @SerialName("queryHash") val queryHash: String,
    @SerialName("imageId") val imageId: String,
    @SerialName("grade") val grade: Int
)

@Serializable
data class RecutAdjustRequest(
    @SerialName("x") val x: Int,
    @SerialName("y") val y: Int,
    @SerialName("w") val w: Int,
    @SerialName("h") val h: Int
)

@Serializable
data class RecutDecision(
    @SerialName("id") val id: String,
    @SerialName("state") val state: String,
    @SerialName("decidedAt") val decidedAt: String
)

@Serializable
data class RecutProposal(
    @SerialName("id") val id: String,
    @SerialName("sourceImageId") val sourceImageId: String,
    @SerialName("cutImageId") val cutImageId: String,
    @SerialName("confidence") val confidence: Float?,
    @SerialName("box") val box: JsonObject
)

@Serializable
data class RecutProposalDetail(
    @SerialName("id") val id: String,
    @SerialName("sourceImageId") val sourceImageId: String,
    @SerialName("cutImageId") val cutImageId: String,
    @SerialName("confidence") val confidence: Float?,
    @SerialName("box") val box: JsonObject,
    @SerialName("state") val state: String,
    @SerialName("detector") val detector: String,
    @SerialName("detectorVersion") val detectorVersion: String,
    @SerialName("detectRunId") val detectRunId: String?,
    @SerialName("createdAt") val createdAt: String,
    @SerialName("detectedBox") val detectedBox: JsonObject?,
    @SerialName("previousId") val previousId: String?,
    @SerialName("nextId") val nextId: String?
)

@Serializable
data class RecutStatsBand(
    @SerialName("label") val label: String,
    @SerialName("lower") val lower: Float?,
    @SerialName("upper") val upper: Float?,
    @SerialName("waiting") val waiting: Int,
    @SerialName("approved") val approved: Int,
    @SerialName("rejected") val rejected: Int,
    @SerialName("adjusted") val adjusted: Int,
    @SerialName("approveRate") val approveRate: Float?
)

@Serializable
data class RunTriggerRequest(
    @SerialName("bulk_id") val bulk_id: String? = null,
    @SerialName("limit") val limit: Int? = null,
    @SerialName("name") val name: String? = null
)

@Serializable
data class RunTriggerResponse(
    @SerialName("run_id") val run_id: String,
    @SerialName("status") val status: String
)

@Serializable
data class SearchHistoryTag(
    @SerialName("category") val category: String,
    @SerialName("value") val value: String
)

@Serializable
data class StatisticsComicsStats(
    @SerialName("draft") val draft: Int,
    @SerialName("built") val built: Int,
    @SerialName("panelsKept") val panelsKept: Int,
    @SerialName("panelsRetired") val panelsRetired: Int,
    @SerialName("builtUnprocessed") val builtUnprocessed: Int
)

@Serializable
data class StatisticsContentStats(
    @SerialName("ocr_texts") val ocr_texts: Int,
    @SerialName("tags") val tags: Int,
    @SerialName("tag_keys") val tag_keys: Int,
    @SerialName("tag_values") val tag_values: Int,
    @SerialName("concepts") val concepts: Int,
    @SerialName("concept_image_sets") val concept_image_sets: Int,
    @SerialName("concept_images") val concept_images: Int,
    @SerialName("descriptions_approved") val descriptions_approved: Int,
    @SerialName("descriptions_rejected") val descriptions_rejected: Int,
    @SerialName("descriptions_feedback_total") val descriptions_feedback_total: Int
)

@Serializable
data class StatisticsMemeStats(
    @SerialName("total") val total: Int,
    @SerialName("pending") val pending: Int,
    @SerialName("rejected") val rejected: Int,
    @SerialName("with_embeddings") val with_embeddings: Int,
    @SerialName("with_ocr") val with_ocr: Int,
    @SerialName("with_tags") val with_tags: Int,
    @SerialName("without_tags") val without_tags: Int,
    @SerialName("with_descriptions") val with_descriptions: Int,
    @SerialName("with_concept_tags") val with_concept_tags: Int,
    @SerialName("flagged") val flagged: Int,
    @SerialName("duplicate_clusters") val duplicate_clusters: Int,
    @SerialName("ocr_missing_text_heavy_classification") val ocr_missing_text_heavy_classification: Int,
    @SerialName("text_heavy_missing_embeddings") val text_heavy_missing_embeddings: Int,
    @SerialName("embeddings_missing_lemmas") val embeddings_missing_lemmas: Int
)

@Serializable
data class StatisticsTrendsStats(
    @SerialName("runs") val runs: Int,
    @SerialName("trend_sources") val trend_sources: Int
)

@Serializable
data class TaxonomyResponse(
    @SerialName("version") val version: Int,
    @SerialName("axes") val axes: List<JsonObject>
)

@Serializable
data class TrendEntry(
    @SerialName("label") val label: String,
    @SerialName("name") val name: String,
    @SerialName("value") val value: Int
)

@Serializable
data class TrendHistoryEntry(
    @SerialName("runId") val runId: String,
    @SerialName("date") val date: String,
    @SerialName("label") val label: String,
    @SerialName("name") val name: String,
    @SerialName("value") val value: Int
)

@Serializable
data class TrendsRun(
    @SerialName("runId") val runId: String,
    @SerialName("createdAt") val createdAt: String,
    @SerialName("status") val status: String
)

@Serializable
data class UploadedFile(
    @SerialName("original_filename") val original_filename: String,
    @SerialName("saved_as") val saved_as: String,
    @SerialName("size_bytes") val size_bytes: Int,
    @SerialName("content_type") val content_type: String,
    @SerialName("status") val status: String,
    @SerialName("index") val index: Int? = null,
    @SerialName("contribution_id") val contribution_id: String? = null
)

@Serializable
data class AuthMe(
    @SerialName("user") val user: AuthUser?
)

@Serializable
data class AuthToken(
    @SerialName("sessionToken") val sessionToken: String,
    @SerialName("expiresAt") val expiresAt: String,
    @SerialName("user") val user: AuthUser
)

@Serializable
data class ClusterSimilarityPair(
    @SerialName("image_id1") val image_id1: String,
    @SerialName("image_id2") val image_id2: String,
    @SerialName("overlap") val overlap: Float?,
    @SerialName("candidates") val candidates: List<ClusterSimilarityCandidate>
)

@Serializable
data class ClusterSimilarityResponse(
    @SerialName("pairs") val pairs: List<ClusterSimilarityPair>,
    @SerialName("capped") val capped: Boolean
)

@Serializable
data class ComicsAddability(
    @SerialName("items") val items: List<ComicsAddabilityItem>
)

@Serializable
data class ComicsBuildResult(
    @SerialName("comics") val comics: ComicsDetail,
    @SerialName("builtImageId") val builtImageId: String
)

@Serializable
data class ComicsByImage(
    @SerialName("comics") val comics: ComicsByImageComics?
)

@Serializable
data class ComicsCandidate(
    @SerialName("id") val id: String,
    @SerialName("maxDistance") val maxDistance: Float,
    @SerialName("maxGapSeconds") val maxGapSeconds: Float,
    @SerialName("images") val images: List<ComicsCandidateImage>
)

@Serializable
data class ComicsCandidatePage(
    @SerialName("items") val items: List<ComicsCandidate>,
    @SerialName("hasMore") val hasMore: Boolean
)

@Serializable
data class ComicsDetail(
    @SerialName("id") val id: String,
    @SerialName("name") val name: String,
    @SerialName("state") val state: String,
    @SerialName("builtImageId") val builtImageId: String?,
    @SerialName("builtAt") val builtAt: String?,
    @SerialName("panels") val panels: List<ComicsPanel>
)

@Serializable
data class ComicsPage(
    @SerialName("items") val items: List<ComicsSummary>,
    @SerialName("hasMore") val hasMore: Boolean
)

@Serializable
data class ContributionPage(
    @SerialName("items") val items: List<Contribution>,
    @SerialName("nextCursor") val nextCursor: String?
)

@Serializable
data class ContributionReviewPage(
    @SerialName("items") val items: List<ContributionReviewItem>,
    @SerialName("nextCursor") val nextCursor: String?
)

@Serializable
data class DuplicateDecisionListResponse(
    @SerialName("items") val items: List<DuplicateDecisionItem>,
    @SerialName("total") val total: Int
)

@Serializable
data class DuplicateDismissResponse(
    @SerialName("pairs") val pairs: List<DuplicatePair>
)

@Serializable
data class DuplicateUndoDismissRequest(
    @SerialName("pairs") val pairs: List<DuplicatePair>
)

@Serializable
data class Facet(
    @SerialName("name") val name: String,
    @SerialName("buckets") val buckets: List<FacetBucket>
)

@Serializable
data class HiddenImagePage(
    @SerialName("items") val items: List<HiddenImage>,
    @SerialName("nextCursor") val nextCursor: String?
)

@Serializable
data class IngestionBulkList(
    @SerialName("items") val items: List<IngestionBulk>
)

@Serializable
data class IngestionClusterPage(
    @SerialName("items") val items: List<IngestionCluster>,
    @SerialName("next_cursor") val next_cursor: String?,
    @SerialName("has_next") val has_next: Boolean
)

@Serializable
data class IngestionTierBCandidate(
    @SerialName("member") val member: IngestionClusterMember,
    @SerialName("distance") val distance: Float,
    @SerialName("match_source") val match_source: String?,
    @SerialName("distance_source") val distance_source: String?
)

@Serializable
data class IngestionTierBReviewPage(
    @SerialName("items") val items: List<IngestionTierBReviewItem>,
    @SerialName("next_cursor") val next_cursor: String?,
    @SerialName("has_next") val has_next: Boolean
)

@Serializable
data class LookCandidatePage(
    @SerialName("items") val items: List<LookImage>,
    @SerialName("hasMore") val hasMore: Boolean,
    @SerialName("sureMax") val sureMax: Float?,
    @SerialName("possibleMax") val possibleMax: Float,
    @SerialName("proposedSureMax") val proposedSureMax: Float?,
    @SerialName("proposedPossibleMax") val proposedPossibleMax: Float?
)

@Serializable
data class LookConcept(
    @SerialName("id") val id: Int,
    @SerialName("kind") val kind: String,
    @SerialName("name") val name: String,
    @SerialName("approved") val approved: Int,
    @SerialName("sure") val sure: Int,
    @SerialName("possible") val possible: Int,
    @SerialName("looks") val looks: List<LookConceptLook>,
    @SerialName("rejectedIds") val rejectedIds: List<String>
)

@Serializable
data class LookConceptList(
    @SerialName("items") val items: List<LookConceptSummary>
)

@Serializable
data class LookSuggestion(
    @SerialName("id") val id: Int,
    @SerialName("size") val size: Int,
    @SerialName("share") val share: Float,
    @SerialName("suggestedName") val suggestedName: String?,
    @SerialName("imageCount") val imageCount: Int,
    @SerialName("images") val images: List<LookImage>
)

@Serializable
data class LookSuggestionDetail(
    @SerialName("id") val id: Int,
    @SerialName("size") val size: Int,
    @SerialName("share") val share: Float,
    @SerialName("suggestedName") val suggestedName: String?,
    @SerialName("images") val images: List<LookImage>,
    @SerialName("hasMore") val hasMore: Boolean
)

@Serializable
data class LookSuggestionPage(
    @SerialName("items") val items: List<LookSuggestion>,
    @SerialName("hasMore") val hasMore: Boolean
)

@Serializable
data class Meme(
    @SerialName("id") val id: String,
    @SerialName("imageUrl") val imageUrl: String,
    @SerialName("originalFileName") val originalFileName: String? = null,
    @SerialName("text") val text: List<String>? = null,
    @SerialName("tags") val tags: List<MemeTag>? = null,
    @SerialName("flagged") val flagged: Boolean? = null,
    @SerialName("clusterId") val clusterId: Int? = null,
    @SerialName("cosineDistance") val cosineDistance: Float? = null,
    @SerialName("descriptionNote") val descriptionNote: String? = null
)

@Serializable
data class MemeFromTextRequest(
    @SerialName("text") val text: String,
    @SerialName("languageHint") val languageHint: String? = null,
    @SerialName("profile") val profile: QueryProfile? = null,
    @SerialName("filters") val filters: JsonObject? = null,
    @SerialName("cursor") val cursor: String? = null,
    @SerialName("limit") val limit: Int? = null
)

@Serializable
data class MemeFromTextResult(
    @SerialName("meme") val meme: Meme,
    @SerialName("score") val score: Float,
    @SerialName("axisPath") val axisPath: Boolean,
    @SerialName("explanation") val explanation: JsonObject,
    @SerialName("clusterId") val clusterId: Int? = null,
    @SerialName("clusterSize") val clusterSize: Int? = null
)

@Serializable
data class MemePopularity(
    @SerialName("popularity") val popularity: Int,
    @SerialName("status") val status: String,
    @SerialName("breakdown") val breakdown: List<PopularityBreakdownRow>
)

@Serializable
data class MemeSearchRequest(
    @SerialName("query") val query: String? = null,
    @SerialName("cursor") val cursor: String? = null,
    @SerialName("limit") val limit: Int? = null,
    @SerialName("record") val record: Boolean? = null,
    @SerialName("tags") val tags: List<MemeTag>? = null
)

@Serializable
data class PeopleInvitesResponse(
    @SerialName("invites") val invites: List<PeopleInvite>
)

@Serializable
data class PeopleUsersResponse(
    @SerialName("users") val users: List<PeopleUser>
)

@Serializable
data class RatingsResponse(
    @SerialName("queryHash") val queryHash: String,
    @SerialName("ratings") val ratings: List<RatingItem>
)

@Serializable
data class RecutProposalPage(
    @SerialName("items") val items: List<RecutProposal>,
    @SerialName("total") val total: Int
)

@Serializable
data class RunListResponse(
    @SerialName("items") val items: List<RunStatusResponse>,
    @SerialName("total") val total: Int
)

@Serializable
data class RunStatusResponse(
    @SerialName("run_id") val run_id: String,
    @SerialName("batch_name") val batch_name: String,
    @SerialName("trigger") val trigger: String,
    @SerialName("status") val status: String,
    @SerialName("created_at") val created_at: String,
    @SerialName("completed_at") val completed_at: String?,
    @SerialName("error") val error: String?,
    @SerialName("stats") val stats: JsonObject? = null,
    @SerialName("progress") val progress: BatchProgress?
)

@Serializable
data class SearchHistoryItem(
    @SerialName("id") val id: String,
    @SerialName("searchedAt") val searchedAt: String,
    @SerialName("query") val query: String? = null,
    @SerialName("client") val client: String,
    @SerialName("resultCount") val resultCount: Int,
    @SerialName("guest") val guest: Boolean? = null,
    @SerialName("tags") val tags: List<SearchHistoryTag>
)

@Serializable
data class SearchHistoryResponse(
    @SerialName("items") val items: List<SearchHistoryItem>,
    @SerialName("nextCursor") val nextCursor: String? = null,
    @SerialName("hasNext") val hasNext: Boolean
)

@Serializable
data class TrendingMemeItem(
    @SerialName("meme") val meme: Meme,
    @SerialName("popularity") val popularity: Int,
    @SerialName("windowGain") val windowGain: Int? = null
)

@Serializable
data class TrendingMemesResponse(
    @SerialName("items") val items: List<TrendingMemeItem>,
    @SerialName("nextCursor") val nextCursor: String? = null,
    @SerialName("hasNext") val hasNext: Boolean
)

@Serializable
data class BatchMetricsResponse(
    @SerialName("process") val process: String,
    @SerialName("items") val items: List<BatchMetricsItem>,
    @SerialName("unattributed") val unattributed: BatchMetricsBucket
)

@Serializable
data class CapabilitiesResponse(
    @SerialName("stage") val stage: String,
    @SerialName("environment") val environment: String,
    @SerialName("features") val features: CapabilitiesFeatures,
    @SerialName("auth") val auth: CapabilitiesAuth? = null,
    @SerialName("role") val role: String? = null
)

@Serializable
data class ContributionContext(
    @SerialName("note") val note: String?,
    @SerialName("pendingNote") val pendingNote: Contribution?,
    @SerialName("pendingFlag") val pendingFlag: Contribution?
)

@Serializable
data class IngestionCluster(
    @SerialName("members") val members: List<IngestionClusterMember>,
    @SerialName("edges") val edges: List<IngestionClusterEdge>,
    @SerialName("total_members") val total_members: Int
)

@Serializable
data class IngestionResolveResponse(
    @SerialName("rejected") val rejected: List<String>,
    @SerialName("kept") val kept: List<String>,
    @SerialName("failed") val failed: List<IngestionFailedDecision>,
    @SerialName("move_failed") val move_failed: List<IngestionMoveFailure>
)

@Serializable
data class IngestionTierBReviewItem(
    @SerialName("image") val image: IngestionClusterMember,
    @SerialName("candidates") val candidates: List<IngestionTierBCandidate>,
    @SerialName("total_candidates") val total_candidates: Int
)

@Serializable
data class MemeSearchResponse(
    @SerialName("items") val items: List<Meme>? = null,
    @SerialName("facets") val facets: List<Facet>? = null,
    @SerialName("nextCursor") val nextCursor: String? = null,
    @SerialName("hasNext") val hasNext: Boolean? = null,
    @SerialName("previousCursor") val previousCursor: String? = null,
    @SerialName("searchId") val searchId: String? = null
)

@Serializable
data class RecutStats(
    @SerialName("bands") val bands: List<RecutStatsBand>,
    @SerialName("total") val total: RecutStatsBand
)

@Serializable
data class UploadResponse(
    @SerialName("uploaded") val uploaded: List<UploadedFile>,
    @SerialName("failed") val failed: List<FailedFile>,
    @SerialName("total_accepted") val total_accepted: Int,
    @SerialName("total_failed") val total_failed: Int
)

@Serializable
data class MemeFromTextResponse(
    @SerialName("items") val items: List<MemeFromTextResult>,
    @SerialName("facets") val facets: List<Facet>? = null,
    @SerialName("nextCursor") val nextCursor: String? = null,
    @SerialName("hasNext") val hasNext: Boolean,
    @SerialName("searchId") val searchId: String? = null,
    @SerialName("profile") val profile: QueryProfile,
    @SerialName("degraded") val degraded: Boolean,
    @SerialName("fallback") val fallback: String,
    @SerialName("meta") val meta: JsonObject
)

@Serializable
data class MemeProfile(
    @SerialName("taxonomyVersion") val taxonomyVersion: Int,
    @SerialName("situation") val situation: String? = null,
    @SerialName("situationConfidence") val situationConfidence: Float? = null,
    @SerialName("emotion") val emotion: List<ProfileValue>,
    @SerialName("stance") val stance: List<ProfileValue>,
    @SerialName("topic") val topic: List<ProfileValue>,
    @SerialName("tone") val tone: List<ProfileValue>,
    @SerialName("useWhen") val useWhen: String? = null,
    @SerialName("humanVerified") val humanVerified: Boolean,
    @SerialName("stale") val stale: Boolean
)

@Serializable
data class QueryProfile(
    @SerialName("taxonomyVersion") val taxonomyVersion: Int,
    @SerialName("language") val language: String,
    @SerialName("parserVersion") val parserVersion: String,
    @SerialName("degraded") val degraded: Boolean,
    @SerialName("situation") val situation: String? = null,
    @SerialName("situationConfidence") val situationConfidence: Float? = null,
    @SerialName("emotion") val emotion: List<ProfileValue>,
    @SerialName("stance") val stance: List<ProfileValue>,
    @SerialName("topic") val topic: List<ProfileValue>,
    @SerialName("tone") val tone: List<ProfileValue>
)

@Serializable
data class StatisticsResponse(
    @SerialName("memes") val memes: StatisticsMemeStats,
    @SerialName("content") val content: StatisticsContentStats,
    @SerialName("trends") val trends: StatisticsTrendsStats,
    @SerialName("comics") val comics: StatisticsComicsStats,
    @SerialName("computed_at") val computed_at: String? = null
)
