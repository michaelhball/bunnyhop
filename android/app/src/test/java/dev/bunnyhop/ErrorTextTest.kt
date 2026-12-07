package dev.bunnyhop

import java.io.IOException
import javax.net.ssl.SSLHandshakeException
import org.junit.Assert.assertEquals
import org.junit.Test

class ErrorTextTest {
    @Test fun theMacsOwnErrorKeepsItsText() =
        assertEquals("The Mac disconnected this phone.", errorText(MacError("The Mac disconnected this phone.", 401)))

    @Test fun aFailedCertificateCheckAsksForTheAddressOrAFreshCode() =
        assertEquals("Couldn’t verify the Mac’s certificate. Check its address or scan a fresh pairing code.",
                     errorText(SSLHandshakeException("pin mismatch")))

    @Test fun anUnreachableMacPointsAtTheNetwork() =
        assertEquals("Mac unavailable. Check your local Wi-Fi and that your VPN allows local connections.",
                     errorText(IOException("connect timed out")))

    @Test fun anyOtherFailureKeepsItsMessageOrSaysTheRequestFailed() {
        assertEquals("bad reply", errorText(IllegalStateException("bad reply")))
        assertEquals("Mac request failed", errorText(IllegalStateException()))
    }
}
