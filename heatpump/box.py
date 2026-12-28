"""Encrypted files. AES-256-GCM, the same format the web page opens in the browser.

file = b"HP1" + nonce(12) + AES-GCM(length(4) + gzip(json) + zero padding)
The file name is authenticated, so files cannot be swapped. Padding hides how
much happened that day.
"""
import base64
import gzip
import json
import os
import struct

from Crypto.Cipher import AES

MAGIC, PAD = b"HP1", 4096


def new_key():
    return base64.urlsafe_b64encode(os.urandom(32)).decode().rstrip("=")


def _key(text):
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def seal(key, name, obj):
    gz = gzip.compress(json.dumps(obj, separators=(",", ":"), ensure_ascii=False).encode(), 9)
    plain = struct.pack("!I", len(gz)) + gz
    plain += bytes(-len(plain) % PAD)
    nonce = os.urandom(12)
    aes = AES.new(_key(key), AES.MODE_GCM, nonce=nonce)
    aes.update(name.encode())
    return MAGIC + nonce + b"".join(aes.encrypt_and_digest(plain))


def unseal(key, name, blob):
    if blob[:3] != MAGIC:
        raise ValueError("not an HP1 file")
    aes = AES.new(_key(key), AES.MODE_GCM, nonce=blob[3:15])
    aes.update(name.encode())
    plain = aes.decrypt_and_verify(blob[15:-16], blob[-16:])  # ValueError on a wrong key
    n, = struct.unpack("!I", plain[:4])
    return json.loads(gzip.decompress(plain[4:4 + n]))
