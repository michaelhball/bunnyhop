package dev.bunnyhop

data class OpenMacApp(val id: String, val name: String, val slackActivity: Boolean = false, val browserTabs: Boolean = false)

private val appID = Regex("[a-zA-Z0-9._-]{1,255}")

fun MacConnection.openApps(): List<OpenMacApp> =
    request("/apps").getJSONArray("items").objects()
        .filter { it.optBoolean("running", true) }
        .map { OpenMacApp(it.string("id"), it.string("name"), it.optBoolean("slackActivity"), it.optBoolean("browserTabs")) }
        .filter { appID.matches(it.id) && it.id != "." && it.id != ".." && it.name.isNotBlank() }
        .distinctBy { it.id }.sortedBy { it.name.lowercase() }
