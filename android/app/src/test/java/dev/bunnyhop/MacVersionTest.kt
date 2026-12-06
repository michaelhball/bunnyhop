package dev.bunnyhop

import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class MacVersionTest {
    @Test fun acceptsTheRequiredVersionAndNewerOnes() {
        assertTrue(MacVersion.isCurrent(MacVersion.REQUIRED))
        assertTrue(MacVersion.isCurrent("0.0.100"))
        assertTrue(MacVersion.isCurrent("0.1"))
        assertTrue(MacVersion.isCurrent("1.0.0"))
    }

    @Test fun asksForAnUpdateFromOlderOrUnknownVersions() {
        for (reported in listOf("0.0.22", "0.0.9", "", "0.0.x", "0..23")) {
            assertFalse(reported, MacVersion.isCurrent(reported))
        }
    }
}
