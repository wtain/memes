package com.memebrowser.app.di

import com.memebrowser.app.data.contributions.ContributionsApi
import dagger.Module
import dagger.Provides
import dagger.hilt.InstallIn
import dagger.hilt.components.SingletonComponent
import retrofit2.Retrofit
import javax.inject.Singleton

@Module
@InstallIn(SingletonComponent::class)
object ContributionsModule {
    /** The app-wide Retrofit: every call goes to the selected environment through the auth interceptor. */
    @Provides
    @Singleton
    fun provideContributionsApi(retrofit: Retrofit): ContributionsApi = retrofit.create(ContributionsApi::class.java)
}
