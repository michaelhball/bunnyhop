"""TLS transport and local menu-bar control pipe for the bundled Mac app."""
import base64
import hashlib
import hmac
import ipaddress
import json
import os
import re
import secrets
import ssl
import subprocess
import sys
import tempfile
import threading
import time
from http.server import ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlencode

if __package__:
    from .api import Handler
    from .bunny_hop import Deck
    from .files import atomic_write
    from .target_names import TargetNames
else:
    from api import Handler
    from bunny_hop import Deck
    from files import atomic_write
    from target_names import TargetNames

DATA = Path.home() / "Library/Application Support/bunny hop"
PORT = 47832
CONTACT_TIMEOUT = 8



class Devices:
    """Paired phones and tablets, saved as the hashes of their tokens with each device's name."""

    def __init__(self, path):
        self.path = path
        self.lock = threading.Lock()
        self.invite = ""
        self.deadline = 0
        self.contacts = {}
        saved = json.loads(path.read_text()) if path.exists() else {}
        self.hashes = dict.fromkeys(saved, "Android phone") if isinstance(saved, list) else saved

    def status(self):
        """List paired devices in pairing order, each with an ID to disconnect it by, its name, and whether it is online."""
        with self.lock:
            now = time.monotonic()
            return {"devices": [{"id": digest[:16], "name": name,
                                 "connected": now - self.contacts.get(digest, -CONTACT_TIMEOUT) < CONTACT_TIMEOUT}
                                for digest, name in self.hashes.items()]}

    def save(self, devices):
        atomic_write(self.path, json.dumps(devices).encode())
        self.hashes = devices

    def issue(self):
        with self.lock:
            self.invite = secrets.token_urlsafe(32)
            self.deadline = time.monotonic() + 180
            return self.invite

    def redeem(self, value, model=""):
        with self.lock:
            if not self.invite or time.monotonic() >= self.deadline or not hmac.compare_digest(value, self.invite.encode()):
                return None
            self.invite = ""
            token = secrets.token_urlsafe(32)
            digest = hashlib.sha256(token.encode()).hexdigest()
            self.save({**self.hashes, digest: model or "Phone"})
            self.contacts[digest] = time.monotonic()
            return token

    def accepts(self, token, model=""):
        with self.lock:
            digest = hashlib.sha256(token).hexdigest()
            if digest not in self.hashes:
                return False
            self.contacts[digest] = time.monotonic()
            if model and model != self.hashes[digest]:
                self.save({**self.hashes, digest: model})
            return True

    def revoke(self, device=None):
        """Disconnect the device with the ID that status() reported, or every device. Return whether any was paired."""
        with self.lock:
            gone = [digest for digest in self.hashes if device is None or digest[:16] == device]
            if device is not None and len(gone) != 1:
                return False
            self.save({digest: name for digest, name in self.hashes.items() if digest not in gone})
            for digest in gone:
                self.contacts.pop(digest, None)
            if device is None:
                self.invite = ""
            return bool(gone)


class LANHandler(Handler):
    def model(self):
        encoded = self.headers.get("X-Bunny-Hop-Device-Name", "")
        if re.fullmatch(r"[A-Za-z0-9_-]{1,342}", encoded):
            try:
                name = base64.urlsafe_b64decode(encoded + "=" * (-len(encoded) % 4)).decode().strip()
                if 0 < len(name) <= 64 and name.isprintable():
                    return name
            except ValueError:
                pass
        name = self.headers.get("X-Bunny-Hop-Model", "").strip()
        return name if re.fullmatch(r"[ -~]{1,64}", name) else ""

    def authorized(self):
        values = self.headers.get_all("Authorization", [])
        value = values[0] if len(values) == 1 else ""
        return value.startswith("Bearer ") and self.server.devices.accepts(value[7:].encode(), self.model())

    def do_POST(self):
        if self.path != "/pair":
            return super().do_POST()
        self.close_connection = True
        if "Transfer-Encoding" in self.headers or self.headers.get_all("Content-Length", ["0"]) != ["0"]:
            return self.reply(400, {"error": "Pairing does not take a request body."})
        values = self.headers.get_all("Authorization", [])
        value = values[0] if len(values) == 1 else ""
        token = self.server.devices.redeem(value[5:].encode(), self.model()) if value.startswith("Pair ") else None
        if not token:
            return self.reply(401, {"error": "Pairing code expired or already used. Show a new QR code on the Mac."})
        self.reply(200, {"token": token})
        if self.server.on_pair:
            self.server.on_pair()


class LANServer(ThreadingHTTPServer):
    def __init__(self, address, context, devices, deck):
        self.context, self.devices, self.deck = context, devices, deck
        self.on_pair = None
        self.slots = threading.BoundedSemaphore(32)
        self.interfaces = {}
        self.refresh_interfaces_at = 0
        super().__init__(address, LANHandler)

    def verify_request(self, request, address):
        peer = ipaddress.IPv4Address(address[0])
        if peer.is_loopback:
            return False
        # The wildcard socket survives Wi-Fi changes. Authorize its actual destination
        # and peer before TLS, using the same physical interfaces as the pairing QR.
        now = time.monotonic()
        if now >= self.refresh_interfaces_at:
            try:
                self.interfaces = current_interfaces()
            except ValueError:
                self.interfaces = {}
            self.refresh_interfaces_at = now + 2
        endpoint = self.interfaces.get(request.getsockname()[0])
        return endpoint is not None and peer in endpoint[1]

    def process_request(self, request, address):
        if not self.slots.acquire(blocking=False):
            return self.close_request(request)
        try:
            super().process_request(request, address)
        except BaseException:
            self.slots.release()
            raise

    def handle_error(self, request, address):
        # A phone drops its connection when it sleeps, leaves the app, or cancels a request. That is not an error.
        if not isinstance(sys.exception(), ConnectionError):
            super().handle_error(request, address)

    def process_request_thread(self, request, address):
        try:
            request.settimeout(8)
            with self.context.wrap_socket(request, server_side=True) as tls:
                super().process_request_thread(tls, address)
        except (OSError, ssl.SSLError):
            request.close()
        finally:
            self.slots.release()


def identity(root):
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    identity_file = root / "identity.pem"
    if not identity_file.exists():
        with tempfile.TemporaryDirectory(dir=root) as temp:
            crt, key = Path(temp, "cert.pem"), Path(temp, "key.pem")
            subprocess.run(["/usr/bin/openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes",
                            "-sha256", "-days", "3650", "-subj", "/CN=bunnyhop", "-keyout", key,
                            "-out", crt], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
            atomic_write(identity_file, crt.read_bytes() + key.read_bytes())
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.set_ciphers("ECDHE+AESGCM:ECDHE+CHACHA20")
    context.load_cert_chain(identity_file)
    cert = identity_file.read_text().split("-----END CERTIFICATE-----")[0] + "-----END CERTIFICATE-----"
    return context, hashlib.sha256(ssl.PEM_cert_to_DER_cert(cert)).hexdigest()


def lan_interfaces(config):
    """Map each active physical IPv4 address to its interface and directly attached subnet."""
    networks = {}
    for block in re.split(r"\n(?=\S)", config):
        header = re.match(r"(en\d+): flags=\w+<([^>]+)>", block)
        if not header or not {"UP", "RUNNING"} <= set(header[2].split(",")):
            continue
        if re.search(r"^\s*status:\s+inactive\s*$", block, re.MULTILINE):
            continue
        for value, mask in re.findall(r"^\s+inet ([\d.]+)\s+netmask (0x[0-9a-fA-F]+|[\d.]+)", block, re.MULTILINE):
            try:
                ip = ipaddress.IPv4Address(value)
                mask = str(ipaddress.IPv4Address(int(mask, 16))) if mask.startswith("0x") else mask
                subnet = ipaddress.IPv4Network((value, mask), strict=False)
            except ValueError:
                continue
            if subnet.prefixlen and not (ip.is_loopback or ip.is_unspecified or ip.is_multicast or ip.is_reserved):
                networks.setdefault(value, (header[1], subnet))
    return networks


def current_interfaces():
    try:
        result = subprocess.run(["/sbin/ifconfig", "-a", "inet"], capture_output=True,
                                text=True, check=True, timeout=3)
    except (OSError, subprocess.SubprocessError) as exc:
        raise ValueError("Could not read the Mac’s local network addresses. Try pairing again.") from exc
    return lan_interfaces(result.stdout)


def current_addresses():
    return {address: interface for address, (interface, _) in current_interfaces().items()}


def pairing_link(host, port, fingerprint, invite):
    """Return the link a phone scans to pair: the Mac's address, its certificate fingerprint, and a one-time invite."""
    return "bunnyhop://pair?" + urlencode(dict(host=host, port=port, fp=fingerprint, invite=invite))


def pairing_networks(devices, fingerprint):
    networks = current_addresses()
    if not networks:
        raise ValueError("Connect this Mac to Wi-Fi or Ethernet, then open pairing again.")
    invite = devices.issue()
    return [{"interface": interface, "host": host, "link": pairing_link(host, PORT, fingerprint, invite)}
            for host, interface in networks.items()]


def emit(**event):
    print(json.dumps(event), flush=True)


def main():
    os.umask(0o077)
    context, fingerprint = identity(DATA)
    devices = Devices(DATA / "devices.json")
    deck = Deck("iTerm" if Path("/Applications/iTerm.app").exists() else "Terminal", TargetNames(DATA / "names.json"))
    with LANServer(("0.0.0.0", PORT), context, devices, deck) as server:
        server.on_pair = lambda: emit(paired=True, **devices.status())
        threading.Thread(target=server.serve_forever, daemon=True).start()
        emit(ready=True, service="bunny-hop-" + fingerprint[:24], port=PORT, **devices.status())
        try:
            for line in sys.stdin:
                command, _, argument = line.strip().partition(" ")
                try:
                    if command == "pair":
                        emit(networks=pairing_networks(devices, fingerprint))
                    elif command == "revoke" and argument:
                        with deck.action_lock:
                            devices.revoke(argument)
                            deck.dictation.close()
                        emit(ready=True, **devices.status())
                    elif command == "status":
                        emit(ready=True, **devices.status())
                    elif command == "addresses":
                        try:
                            emit(addresses=list(current_addresses()))
                        except ValueError:
                            emit(addresses=[])
                    elif command == "cancel":
                        with devices.lock:
                            devices.invite = ""
                    elif command == "switched":
                        # Another app came to the front, so the phones' streams read what is in front at once.
                        deck.streams.switched()
                except (OSError, ValueError) as exc:
                    emit(error=str(exc))
        finally:
            server.shutdown()
            deck.names.close()
            deck.dictation.close()
            deck.iterm.close()
            deck.mac_apps.close()
            deck.focus_observer.close()


if __name__ == "__main__":
    main()
