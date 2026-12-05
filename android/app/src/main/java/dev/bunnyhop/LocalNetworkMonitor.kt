package dev.bunnyhop

import android.net.ConnectivityManager
import android.net.LinkProperties
import android.net.Network
import android.net.NetworkCapabilities
import android.net.NetworkRequest
import android.os.Handler
import java.net.Inet4Address

/** Observe local links even when a VPN is the default network. No Wi-Fi name or location is needed. */
internal class LocalNetworkMonitor(
    private val manager: ConnectivityManager,
    private val handler: Handler,
    private val changed: (initial: Boolean) -> Unit
) : ConnectivityManager.NetworkCallback() {
    private val addresses = mutableMapOf<Network, Set<String>>()
    private var seenLink = false

    fun start() {
        val request = NetworkRequest.Builder()
            .addTransportType(NetworkCapabilities.TRANSPORT_WIFI)
            .addTransportType(NetworkCapabilities.TRANSPORT_ETHERNET)
            .build()
        manager.registerNetworkCallback(request, this, handler)
    }

    fun stop() = manager.unregisterNetworkCallback(this)

    override fun onLinkPropertiesChanged(network: Network, properties: LinkProperties) {
        val ipv4 = properties.linkAddresses.filter { it.address is Inet4Address }.map { it.toString() }.toSet()
        if (addresses.put(network, ipv4) == ipv4) return
        val initial = !seenLink
        seenLink = true
        changed(initial)
    }

    override fun onLost(network: Network) {
        if (addresses.remove(network) != null) changed(false)
    }
}
