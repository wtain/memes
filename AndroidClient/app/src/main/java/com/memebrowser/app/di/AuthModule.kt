package com.memebrowser.app.di

import android.content.Context
import androidx.datastore.core.DataStore
import androidx.datastore.core.handlers.ReplaceFileCorruptionHandler
import androidx.datastore.preferences.core.Preferences
import androidx.datastore.preferences.core.emptyPreferences
import androidx.datastore.preferences.preferencesDataStore
import com.memebrowser.app.data.auth.AuthApi
import com.memebrowser.app.data.auth.CredentialManagerIdTokenProvider
import com.memebrowser.app.data.auth.GoogleIdTokenProvider
import com.memebrowser.app.data.auth.KeystoreTokenCipher
import com.memebrowser.app.data.auth.SessionStore
import com.memebrowser.app.data.auth.TokenCipher
import dagger.Module
import dagger.Provides
import dagger.hilt.InstallIn
import dagger.hilt.android.qualifiers.ApplicationContext
import dagger.hilt.components.SingletonComponent
import retrofit2.Retrofit
import java.time.Clock
import javax.inject.Singleton

/** Own DataStore file for the encrypted session records, separate from the `settings` one. */
private val Context.authSessionsDataStore: DataStore<Preferences> by preferencesDataStore(
    name = "auth_sessions",
    corruptionHandler = AuthModule.sessionsCorruptionHandler(),
)

@Module
@InstallIn(SingletonComponent::class)
object AuthModule {

    /** A corrupt sessions file is replaced by an empty one: every environment reads as signed out, nothing breaks. */
    internal fun sessionsCorruptionHandler(): ReplaceFileCorruptionHandler<Preferences> =
        ReplaceFileCorruptionHandler { emptyPreferences() }

    /** Uses the app-wide Retrofit, whose interceptor sends every call to the selected environment. */
    @Provides
    @Singleton
    fun provideAuthApi(retrofit: Retrofit): AuthApi = retrofit.create(AuthApi::class.java)

    @Provides
    @Singleton
    fun provideGoogleIdTokenProvider(): GoogleIdTokenProvider = CredentialManagerIdTokenProvider()

    @Provides
    @Singleton
    fun provideTokenCipher(): TokenCipher = KeystoreTokenCipher()

    @Provides
    @Singleton
    fun provideSessionStore(@ApplicationContext context: Context, cipher: TokenCipher): SessionStore =
        SessionStore(context.authSessionsDataStore, cipher, Clock.systemUTC())
}
