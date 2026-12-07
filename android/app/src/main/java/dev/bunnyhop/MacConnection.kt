package dev.bunnyhop

import android.content.SharedPreferences
import android.content.ContentResolver
import android.provider.Settings
import java.net.URI
import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import android.util.Base64
import org.json.JSONObject
import java.io.ByteArrayOutputStream
import java.io.IOException
import java.io.InputStream
import java.net.Inet4Address
import java.net.NetworkInterface
import java.net.URL
import java.security.KeyStore
import java.security.MessageDigest
import java.security.cert.CertificateException
import java.security.cert.X509Certificate
import java.util.Date
import javax.crypto.Cipher
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey
import javax.crypto.spec.GCMParameterSpec
import javax.net.ssl.HostnameVerifier
import javax.net.ssl.HttpsURLConnection
import javax.net.ssl.SSLContext
import javax.net.ssl.SSLException
import javax.net.ssl.X509TrustManager

class MacError(message: String, val status: Int) : IOException(message)

/** What a failed request to the Mac means to the person holding the phone. The Mac's own errors carry its text. */
fun errorText(error: Throwable): String = when (error) {
    is MacError -> error.message
    is SSLException -> "Couldn’t verify the Mac’s certificate. Check its address or scan a fresh pairing code."
    is IOException -> "Mac unavailable. Check your local Wi-Fi and that your VPN allows local connections."
    else -> error.message
} ?: "Mac request failed"

/** Compares the companion version a Mac reports with the oldest one this app's features need. */
object MacVersion {
    // Raise this when a phone feature needs newer Mac companion behaviour. A Mac that reports no version is older.
    const val REQUIRED = "0.0.27"

    fun isCurrent(reported: String): Boolean {
        val have = parse(reported) ?: return false
        val need = parse(REQUIRED) ?: return false
        for (i in 0 until maxOf(have.size, need.size)) {
            val part = have.getOrElse(i) { 0 }
            val needed = need.getOrElse(i) { 0 }
            if (part != needed) return part > needed
        }
        return true
    }

    private fun parse(version: String): List<Int>? {
        if (version.isEmpty()) return null
        return version.split('.').map { it.toIntOrNull() ?: return null }
    }
}

data class Pairing(val host: String, val port: Int, val fingerprint: String, val invite: String) {
    companion object {
        fun isLanHost(host: String): Boolean {
            val parts = host.split('.')
            return parts.size == 4 &&
                parts.all { it.matches(Regex("0|[1-9][0-9]{0,2}")) && it.toInt() <= 255 } &&
                parts.first().toInt() in 1..223 && parts.first() != "127"
        }

        fun canContactOnLan(host: String): Boolean {
            if (!isLanHost(host)) return false
            val bytes = host.split('.').map(String::toInt)
            if (bytes[0] == 10 || bytes[0] == 172 && bytes[1] in 16..31 ||
                bytes[0] == 192 && bytes[1] == 168 || bytes[0] == 169 && bytes[1] == 254 ||
                bytes[0] == 100 && bytes[1] in 64..127) return true
            val target = bytes.fold(0) { address, octet -> (address shl 8) or octet }
            // Managed Wi-Fi sometimes uses public addresses. In that case the
            // actual local interface must put the Mac on its attached subnet.
            return runCatching {
                NetworkInterface.getNetworkInterfaces().asSequence().any { network ->
                    network.isUp && !network.isLoopback && !network.isPointToPoint &&
                        listOf("wlan", "wifi", "eth", "en").any(network.name::startsWith) &&
                        network.interfaceAddresses.any { address ->
                            val prefix = address.networkPrefixLength.toInt()
                            if (address.address !is Inet4Address || prefix !in 1..32) false
                            else {
                                val local = address.address.address.fold(0) { ip, b -> (ip shl 8) or (b.toInt() and 255) }
                                (local xor target) ushr (32 - prefix) == 0
                            }
                        }
                }
            }.getOrDefault(false)
        }

        fun parse(input: String): Pairing {
            require(input.length <= 512)
            val uri = URI(input.trim())
            require(uri.scheme == "bunnyhop" && uri.rawAuthority == "pair" && uri.path.isNullOrEmpty() && uri.fragment == null)
            val fields = uri.rawQuery.orEmpty().split('&').map { it.split('=', limit = 2) }
            require(fields.size == 4 && fields.all { it.size == 2 } && fields.map { it[0] }.toSet().size == 4)
            val args = fields.associate { it[0] to it[1] }
            val host = args["host"].orEmpty()
            require(isLanHost(host))
            val port = args["port"]?.takeIf { it.matches(Regex("[0-9]{1,5}")) }?.toIntOrNull()
            require(port in 1..65535)
            val fp = args["fp"].orEmpty()
            val invite = args["invite"].orEmpty()
            require(fp.matches(Regex("[a-f0-9]{64}")) && invite.matches(Regex("[A-Za-z0-9_-]{43}")))
            return Pairing(host, port!!, fp, invite)
        }
    }
}

class MacConnection private constructor(private val url: String, private val token: String, val fingerprint: String,
                                        private val resolver: ContentResolver) {
    val host = URL(url).host
    val port = URL(url).port
    // Android's HTTPS pool keys connections on the verifier and socket factory.
    private val hostnameVerifier = host.let { expectedHost ->
        HostnameVerifier { requestHost, _ -> requestHost == expectedHost }
    }
    fun atAddress(address: String): MacConnection {
        require(Pairing.isLanHost(address)) { "Enter the IPv4 address shown in bunnyhop Settings on your Mac." }
        return MacConnection("https://$address:$port", token, fingerprint, resolver)
    }

    fun encryptedPairing(): String {
        val cipher = Cipher.getInstance("AES/GCM/NoPadding").apply { init(Cipher.ENCRYPT_MODE, key()) }
        val data = JSONObject().put("url", url).put("token", token).put("fp", fingerprint).toString()
        return Base64.encodeToString(cipher.iv + cipher.doFinal(data.toByteArray()), Base64.NO_WRAP)
    }
    @Volatile var cipherSuite: String? = null
        private set
    private val sockets = run {
        val endpoint = URL(url)
        require(endpoint.protocol == "https" && Pairing.isLanHost(endpoint.host))
        require(fingerprint.matches(Regex("[a-f0-9]{64}")))
        val expected = fingerprint.chunked(2).map { it.toInt(16).toByte() }.toByteArray()
        val trust = object : X509TrustManager {
            override fun getAcceptedIssuers(): Array<X509Certificate> = emptyArray()
            override fun checkClientTrusted(chain: Array<X509Certificate>, auth: String) =
                throw CertificateException("Client certificates unsupported")
            override fun checkServerTrusted(chain: Array<X509Certificate>, auth: String) {
                val cert = chain.firstOrNull() ?: throw CertificateException("Missing Mac certificate")
                // The pinned fingerprint identifies the Mac. A phone clock that runs behind the Mac's
                // must not reject a certificate the Mac created moments ago, so only expiry is checked.
                if (Date().after(cert.notAfter)) throw CertificateException("Mac certificate expired")
                if (!MessageDigest.isEqual(expected, MessageDigest.getInstance("SHA-256").digest(cert.encoded)))
                    throw CertificateException("Mac identity changed. Scan a new pairing code.")
            }
        }
        SSLContext.getInstance("TLS").apply { init(null, arrayOf(trust), null) }.socketFactory
    }

    fun request(path: String, post: Boolean = false, source: String = "", body: JSONObject? = null,
                tmuxSession: String = ""): JSONObject {
        val conn = open(path, post, source, body, tmuxSession, if (!post && path.startsWith("/apps/")) 50000 else 8000)
        try {
            val status = conn.responseCode
            cipherSuite = conn.cipherSuite
            val stream = if (status == 200) conn.inputStream else conn.errorStream
            val result = stream?.use { readReply(it, conn.contentLengthLong) }
                ?: throw MacError("Mac returned HTTP $status", status)
            if (status != 200) throw MacError(result.optString("error", "Mac returned HTTP $status"), status)
            return result
        } catch (e: Exception) { conn.disconnect(); throw e }
    }

    /** Open the Mac's stream for the page a subscription names: the page's iTerm tab and tmux session, whether it is
     *  live, and its buttons' routes. The Mac sends a line at least every 5 seconds, so 12 silent seconds fail it. */
    fun stream(subscription: JSONObject): MacStream {
        val conn = open("/stream", true, "", subscription, "", 12000)
        try {
            val status = conn.responseCode
            cipherSuite = conn.cipherSuite
            if (status != 200) {
                val result = conn.errorStream?.use { readReply(it, conn.contentLengthLong) }
                throw MacError(result?.optString("error").orEmpty().ifEmpty { "Mac returned HTTP $status" }, status)
            }
            return MacStream(conn)
        } catch (e: Exception) { conn.disconnect(); throw e }
    }

    private fun open(path: String, post: Boolean, source: String, body: JSONObject?, tmuxSession: String,
                     readTimeout: Int): HttpsURLConnection {
        require(Pairing.canContactOnLan(host)) { "Connect to the Mac’s local network and retry." }
        require(path.length <= 1024 && path.startsWith("/") && !path.contains("//") &&
            !path.contains("..") && path.all { it in 'a'..'z' || it in 'A'..'Z' || it in '0'..'9' || it in "/-.@\$_:" }) {
            "Invalid Mac action."
        }
        val conn = URL(url + path).openConnection() as HttpsURLConnection
        try {
            conn.sslSocketFactory = sockets
            // TLS authenticates the exact leaf certificate from the locally scanned QR.
            conn.hostnameVerifier = hostnameVerifier
            conn.connectTimeout = 3000
            conn.readTimeout = readTimeout
            conn.instanceFollowRedirects = false
            conn.setRequestProperty("Authorization", (if (path == "/pair") "Pair " else "Bearer ") + token)
            // The Mac lists each paired phone under the name these headers carry.
            if (path == "/pair" || path == "/stream") {
                val model = android.os.Build.MODEL.filter { it in ' '..'~' }.take(64)
                val name = runCatching { Settings.Global.getString(resolver, Settings.Global.DEVICE_NAME) }
                    .getOrNull()?.trim()?.takeIf { it.isNotEmpty() }?.take(64) ?: model
                conn.setRequestProperty("X-Bunny-Hop-Model", if (name.all { it in ' '..'~' }) name else model)
                conn.setRequestProperty("X-Bunny-Hop-Device-Name", Base64.encodeToString(name.toByteArray(Charsets.UTF_8),
                    Base64.URL_SAFE or Base64.NO_WRAP or Base64.NO_PADDING))
            }
            if (source.isNotEmpty()) conn.setRequestProperty("X-Bunny-Hop-Source", source)
            if (tmuxSession.isNotEmpty()) conn.setRequestProperty("X-Bunny-Hop-Session", tmuxSession)
            if (post) {
                conn.requestMethod = "POST"
                conn.doOutput = true
                val bytes = body?.toString()?.toByteArray(Charsets.UTF_8)
                if (bytes != null) conn.setRequestProperty("Content-Type", "application/json")
                conn.setFixedLengthStreamingMode(bytes?.size ?: 0)
                conn.outputStream.use { if (bytes != null) it.write(bytes) }
            }
            return conn
        } catch (e: Exception) { conn.disconnect(); throw e }
    }

    companion object {
        private const val ALIAS = "bunny-hop-mac"
        private const val MAX_REPLY_BYTES = 4 * 1024 * 1024

        private fun readReply(stream: InputStream, declared: Long): JSONObject {
            if (declared > MAX_REPLY_BYTES) throw IOException("The Mac response is too large.")
            val output = ByteArrayOutputStream(declared.coerceIn(256, 8192).toInt())
            val chunk = ByteArray(8192)
            while (true) {
                val n = stream.read(chunk)
                if (n < 0) break
                if (n > MAX_REPLY_BYTES - output.size()) throw IOException("The Mac response is too large.")
                output.write(chunk, 0, n)
            }
            return JSONObject(output.toString("UTF-8"))
        }
        private fun key(): SecretKey {
            val store = KeyStore.getInstance("AndroidKeyStore").apply { load(null) }
            (store.getKey(ALIAS, null) as? SecretKey)?.let { return it }
            val generator = KeyGenerator.getInstance("AES", "AndroidKeyStore")
            generator.init(KeyGenParameterSpec.Builder(ALIAS, KeyProperties.PURPOSE_ENCRYPT or KeyProperties.PURPOSE_DECRYPT)
                .setBlockModes(KeyProperties.BLOCK_MODE_GCM).setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE).build())
            return generator.generateKey()
        }
        fun pair(p: Pairing, prefs: SharedPreferences, resolver: ContentResolver): MacConnection {
            val url = "https://${p.host}:${p.port}"
            val token = MacConnection(url, p.invite, p.fingerprint, resolver).request("/pair", true).getString("token")
            require(token.matches(Regex("[A-Za-z0-9_-]{43}")))
            val connection = MacConnection(url, token, p.fingerprint, resolver)
            check(prefs.edit().putString("pairedMac", connection.encryptedPairing()).commit())
            return connection
        }
        fun restore(prefs: SharedPreferences, resolver: ContentResolver): MacConnection? {
            val encrypted = prefs.getString("pairedMac", null) ?: return null
            return runCatching {
                val bytes = Base64.decode(encrypted, Base64.NO_WRAP)
                val cipher = Cipher.getInstance("AES/GCM/NoPadding")
                cipher.init(Cipher.DECRYPT_MODE, key(), GCMParameterSpec(128, bytes.copyOfRange(0, 12)))
                val data = JSONObject(String(cipher.doFinal(bytes.copyOfRange(12, bytes.size))))
                MacConnection(data.getString("url"), data.getString("token"), data.getString("fp"), resolver)
            }.getOrNull()
        }
    }
}

/** The Mac's stream for one page: the full state on the first line, then one change per line. */
class MacStream internal constructor(private val conn: HttpsURLConnection) : java.io.Closeable {
    private val lines = conn.inputStream.bufferedReader(Charsets.UTF_8)

    /** Return the next line from the Mac. Throw when the stream ends or fails, or after close(). */
    fun next(): JSONObject = JSONObject(lines.readLine() ?: throw IOException("The Mac ended the stream."))

    override fun close() = conn.disconnect()
}
