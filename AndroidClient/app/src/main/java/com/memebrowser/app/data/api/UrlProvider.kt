package com.memebrowser.app.data.api

import com.memebrowser.app.data.model.DEFAULT_ENVIRONMENTS
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import javax.inject.Inject
import javax.inject.Singleton

@Singleton
class UrlProvider @Inject constructor() {
    private val _baseUrl = MutableStateFlow(DEFAULT_ENVIRONMENTS.first().baseUrl.trimEnd('/') + "/")
    val baseUrl: StateFlow<String> = _baseUrl

    /**
     * Id of the selected environment, null until [com.memebrowser.app.data.repository.EnvironmentRepository] restores or
     * selects one. Readable without suspending (an OkHttp interceptor). It is set just before [baseUrl] on a switch, so
     * for a moment the two may disagree: a reader attaching credentials must also check the request's origin.
     */
    private val _environmentId = MutableStateFlow<String?>(null)
    val environmentId: StateFlow<String?> = _environmentId

    fun setBaseUrl(url: String) {
        _baseUrl.value = url.trimEnd('/') + "/"
    }

    fun setEnvironmentId(id: String) {
        _environmentId.value = id
    }

    fun current(): String = _baseUrl.value
}
