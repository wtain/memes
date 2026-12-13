package com.memebrowser.app.data.auth

import com.memebrowser.app.data.model.AuthMe
import com.memebrowser.app.data.model.AuthNonce
import com.memebrowser.app.data.model.AuthToken
import com.memebrowser.app.data.model.AuthTokenRequest
import retrofit2.Response
import retrofit2.http.Body
import retrofit2.http.GET
import retrofit2.http.Header
import retrofit2.http.POST
import retrofit2.http.Tag

/** The backend's authentication endpoints (backend_api.md, "Authentication and roles"). */
interface AuthApi {
    /** [expected] lets [AuthInterceptor] refuse the call when it would go anywhere else. */
    @GET("api/auth/nonce")
    suspend fun nonce(@Tag expected: ExpectedOrigin): AuthNonce

    /**
     * The raw response, so the caller can check where the request finally went (redirects) before saving the token.
     * [expected] lets [AuthInterceptor] refuse the call before the ID token leaves for another origin or over http.
     */
    @POST("api/auth/token/google")
    suspend fun exchange(@Body body: AuthTokenRequest, @Tag expected: ExpectedOrigin): Response<AuthToken>

    @GET("api/auth/me")
    suspend fun me(): AuthMe

    /** [authorization] is `Bearer <token>` of the session being closed, passed explicitly. */
    @POST("api/auth/logout")
    suspend fun logout(@Header("Authorization") authorization: String): Response<Unit>
}
