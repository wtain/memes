package com.memebrowser.app.data.contributions

import com.memebrowser.app.data.auth.ExpectedOrigin
import com.memebrowser.app.data.model.Contribution
import com.memebrowser.app.data.model.ContributionContext
import com.memebrowser.app.data.model.ContributionFlagRequest
import com.memebrowser.app.data.model.ContributionNoteRequest
import com.memebrowser.app.data.model.ContributionPage
import retrofit2.Response
import retrofit2.http.Body
import retrofit2.http.GET
import retrofit2.http.POST
import retrofit2.http.Path
import retrofit2.http.Query
import retrofit2.http.Tag

/**
 * The contributor endpoints (backend_api.md, "Contributions"). Raw [Response]s, so the repository reads the status and
 * the `detail` code itself. The three POSTs carry [expected] so [com.memebrowser.app.data.auth.AuthInterceptor] refuses
 * them when the destination is no longer the environment they were meant for (a note is never posted to another host).
 */
interface ContributionsApi {
    @POST("api/contributions/notes")
    suspend fun postNote(@Body body: ContributionNoteRequest, @Tag expected: ExpectedOrigin): Response<Contribution>

    @POST("api/contributions/flags")
    suspend fun postFlag(@Body body: ContributionFlagRequest, @Tag expected: ExpectedOrigin): Response<Contribution>

    @POST("api/contributions/{id}/withdraw")
    suspend fun withdraw(@Path("id") id: String, @Tag expected: ExpectedOrigin): Response<Contribution>

    /** [kind] is `note`, `flag`, `upload` or null (all); [limit] 1..100. */
    @GET("api/contributions/mine")
    suspend fun mine(
        @Query("kind") kind: String?,
        @Query("cursor") cursor: String?,
        @Query("limit") limit: Int,
    ): Response<ContributionPage>

    @GET("api/contributions/context/{imageId}")
    suspend fun context(@Path("imageId") imageId: String): Response<ContributionContext>
}
