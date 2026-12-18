package com.memebrowser.app.data.api

/**
 * Stands in for the selected server when a request URL is built: the API's image paths are relative, and
 * `NetworkModule.baseUrlInterceptor` replaces the scheme, host and port of every request with the current ones.
 */
const val PLACEHOLDER_BASE_URL = "http://localhost"
