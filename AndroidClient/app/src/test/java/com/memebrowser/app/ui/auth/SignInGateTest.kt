package com.memebrowser.app.ui.auth

import org.junit.Assert.assertEquals
import org.junit.Test

class SignInGateTest {

    @Test
    fun t4_backInTheGateLeavesTheAppAndNeverPopsTheHiddenStack() {
        var finished = 0
        signInBackAction(onClose = null, finishApp = { finished++ })()
        assertEquals(1, finished)
    }

    @Test
    fun t4_backInTheOptionalSignInClosesIt() {
        var finished = 0
        var closed = 0
        signInBackAction(onClose = { closed++ }, finishApp = { finished++ })()
        assertEquals(1, closed)
        assertEquals(0, finished)
    }
}
