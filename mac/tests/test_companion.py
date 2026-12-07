import contextlib
import hashlib
import base64
import http.client
import io
import json
import ssl
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from mac import companion, conversations
from mac.bunny_hop import Deck


class LocalPeerServer(companion.LANServer):
    def verify_request(self, request, address):
        return address[0] == "127.0.0.1"


class WirelessPairingTest(unittest.TestCase):
    def test_advertises_active_physical_networks_with_vpn_present(self):
        snapshot = """utun4: flags=8051<UP,POINTOPOINT,RUNNING,MULTICAST>
    inet 10.77.0.1 --> 10.77.0.1 netmask 0xffffffff
lo0: flags=8049<UP,LOOPBACK,RUNNING,MULTICAST>
    inet 127.0.0.1 netmask 0xff000000
en0: flags=8863<UP,BROADCAST,RUNNING,SIMPLEX,MULTICAST>
    inet 192.168.10.3 netmask 0xffffff00 broadcast 192.168.10.255
en5: flags=8863<UP,BROADCAST,RUNNING,SIMPLEX,MULTICAST>
    inet 10.5.0.8 netmask 0xffffff00 broadcast 10.5.0.255
en6: flags=8823<UP,BROADCAST,SIMPLEX,MULTICAST>
    inet 10.6.0.8 netmask 0xffffff00 broadcast 10.6.0.255
en7: flags=8863<UP,BROADCAST,RUNNING,SIMPLEX,MULTICAST>
    inet 10.7.0.8 netmask 0xffffff00 broadcast 10.7.0.255
    status: inactive"""
        interfaces = companion.lan_interfaces(snapshot)
        self.assertEqual({ip: entry[0] for ip, entry in interfaces.items()}, {"192.168.10.3": "en0", "10.5.0.8": "en5"})
        with patch.object(companion, "current_interfaces", return_value=interfaces), \
             companion.LANServer(("127.0.0.1", 0), None, None, None) as server:
            request = Mock()
            request.getsockname.return_value = ("192.168.10.3", 47832)
            self.assertTrue(server.verify_request(request, ("192.168.10.70", 50000)))
            self.assertFalse(server.verify_request(request, ("203.0.113.8", 50000)))
            self.assertFalse(server.verify_request(request, ("10.77.0.2", 50000)))
            request.getsockname.return_value = ("10.77.0.1", 47832)
            self.assertFalse(server.verify_request(request, ("192.168.10.70", 50000)))

    def test_no_physical_network_cannot_issue_invite(self):
        devices = companion.Devices(Path("unused-test-devices"))
        with patch.object(companion.subprocess, "run") as proc:
            proc.return_value.stdout = "lo0: flags=8049<UP,LOOPBACK,RUNNING>\n    inet 127.0.0.1 netmask 0xff000000"
            with self.assertRaisesRegex(ValueError, "Wi-Fi or Ethernet"):
                companion.pairing_networks(devices, "example")
            self.assertFalse(devices.invite)

    def test_production_listener_refuses_loopback_forwarding(self):
        with companion.LANServer(("127.0.0.1", 0), None, None, None) as server:
            self.assertFalse(server.verify_request(None, ("127.0.0.1", 1234)))
            self.assertFalse(server.verify_request(None, ("127.0.0.2", 1234)))

    def test_a_phone_dropping_its_connection_is_not_logged_as_an_error(self):
        with companion.LANServer(("127.0.0.1", 0), None, None, None) as server:
            for error, logged in [(ConnectionResetError(54, "reset"), False), (BrokenPipeError(32, "pipe"), False),
                                  (ValueError("bad"), True)]:
                with self.subTest(error=type(error).__name__), contextlib.redirect_stderr(io.StringIO()) as log:
                    try:
                        raise error
                    except Exception:
                        server.handle_error(None, ("192.168.1.20", 50000))
                    self.assertEqual("Traceback" in log.getvalue(), logged)

    def test_devices_stay_paired_together_until_each_is_disconnected(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp, "phones")
            old = [hashlib.sha256(token).hexdigest() for token in (b"phone-a", b"phone-b")]
            path.write_text(json.dumps(old))
            devices = companion.Devices(path)
            names = lambda store: [device["name"] for device in store.status()["devices"]]
            self.assertEqual(names(devices), ["Android phone", "Android phone"])
            self.assertFalse(devices.accepts(b"unknown", "Other"))
            self.assertTrue(devices.accepts(b"phone-b", "Moto"))
            self.assertTrue(devices.accepts(b"phone-a"))
            self.assertEqual(names(companion.Devices(path)), ["Android phone", "Moto"])
            ipad = devices.redeem(devices.issue().encode(), "Michael’s iPad")
            self.assertEqual(names(devices), ["Android phone", "Moto", "Michael’s iPad"])
            moto = devices.status()["devices"][1]["id"]
            self.assertTrue(devices.revoke(moto))
            self.assertFalse(devices.revoke(moto))
            self.assertFalse(devices.accepts(b"phone-b"))
            self.assertTrue(devices.accepts(b"phone-a"))
            self.assertTrue(devices.accepts(ipad.encode()))
            self.assertEqual(names(companion.Devices(path)), ["Android phone", "Michael’s iPad"])
            self.assertTrue(devices.revoke())
            self.assertEqual(names(devices), [])
            self.assertFalse(devices.accepts(ipad.encode()))

    def test_tls12_compatibility_offers_forward_secret_aead_only(self):
        with tempfile.TemporaryDirectory() as temp:
            ctx, _ = companion.identity(Path(temp))
            compatibility = [c for c in ctx.get_ciphers() if c["protocol"] == "TLSv1.2"]
            self.assertTrue(compatibility)
            self.assertTrue(all(c["aead"] and c["kea"] == "kx-ecdhe" for c in compatibility))

    def test_only_recent_authenticated_contact_marks_a_paired_device_online(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(companion.time, "monotonic", return_value=100) as clock:
            path = Path(temp, "phones")
            devices = companion.Devices(path)
            online = lambda store: [(device["name"], device["connected"]) for device in store.status()["devices"]]
            phone = devices.redeem(devices.issue().encode(), "QA phone")
            self.assertEqual(online(devices), [("QA phone", True)])
            self.assertEqual(online(companion.Devices(path)), [("QA phone", False)])
            clock.return_value += companion.CONTACT_TIMEOUT
            tablet = devices.redeem(devices.issue().encode(), "QA tablet")
            self.assertFalse(devices.accepts(b"wrong"))
            self.assertEqual(online(devices), [("QA phone", False), ("QA tablet", True)])
            self.assertTrue(devices.accepts(phone.encode()))
            self.assertEqual(online(devices), [("QA phone", True), ("QA tablet", True)])
            devices.revoke(devices.status()["devices"][0]["id"])
            self.assertEqual(online(devices), [("QA tablet", True)])
            self.assertTrue(devices.accepts(tablet.encode()))

    def test_pair_replay_rotate_revoke_and_authenticate(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)
            ctx, pin = companion.identity(path)
            devices = companion.Devices(path / "phones")
            deck = Deck("Terminal")
            with LocalPeerServer(("127.0.0.1", 0), ctx, devices, deck) as server:
                thread = threading.Thread(target=server.serve_forever, daemon=True)
                thread.start()
                def send(method, route, auth, headers=None):
                    tls = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
                    tls.check_hostname = False
                    tls.load_verify_locations(cafile=str(path / "identity.pem"))
                    conn = http.client.HTTPSConnection(*server.server_address, timeout=3, context=tls)
                    try:
                        conn.connect()
                        self.assertEqual(hashlib.sha256(conn.sock.getpeercert(binary_form=True)).hexdigest(), pin)
                        conn.request(method, route, headers={"Authorization": auth, **(headers or {})})
                        response = conn.getresponse()
                        return response.status, json.loads(response.read())
                    finally:
                        conn.close()
                try:
                    first = devices.issue()
                    invite = devices.issue()
                    self.assertEqual(send("POST", "/pair", "Pair " + first)[0], 401)
                    self.assertEqual(send("POST", "/pair", "Pair " + invite, {"Content-Length": "1"})[0], 400)
                    code, response = send("POST", "/pair", "Pair " + invite)
                    self.assertEqual(code, 200)
                    token = response["token"]
                    self.assertNotIn(token, (path / "phones").read_text())
                    self.assertEqual(send("POST", "/pair", "Pair " + invite)[0], 401)
                    with patch.object(deck, "state", return_value={"windows": []}):
                        self.assertEqual(send("GET", "/state", "Bearer " + token)[0], 200)
                        name = "Bunny’s QA 🐇"
                        encoded = base64.urlsafe_b64encode(name.encode()).decode().rstrip("=")
                        self.assertEqual(send("GET", "/state", "Bearer " + token,
                                              {"X-Bunny-Hop-Device-Name": encoded, "X-Bunny-Hop-Model": "Model"})[0], 200)
                        self.assertEqual([device["name"] for device in devices.status()["devices"]], [name])
                        self.assertTrue(companion.Devices(path / "phones").accepts(token.encode()))
                        devices.revoke(devices.status()["devices"][0]["id"])
                        self.assertEqual(send("GET", "/state", "Bearer " + token)[0], 401)
                finally:
                    server.shutdown()
                    thread.join()

    def test_only_existing_chat_links(self):
        key = "12345678-1234-1234-1234-123456789abc"
        self.assertEqual(conversations.chat_target("https://claude.ai/chat/" + key), {"app": "claude", "id": key})
        self.assertEqual(conversations.chat_target("codex://threads/" + key)["app"], "codex")
        for value in ("https://other.invalid/chat/" + key, "claude://claude.ai/new?q=test",
                      "https://claude.ai/chat/" + key + "?q=hello"):
            with self.assertRaises(ValueError): conversations.chat_target(value)
