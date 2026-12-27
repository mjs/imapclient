import select
import socket
import ssl
import sys
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

import pytest

from imapclient.imap4 import IMAP4WithTimeout
from imapclient.imapclient import IMAPClient, SocketTimeout
from imapclient.tls import IMAP4_TLS

MODES = (False, True) if hasattr(select, "poll") else (False,)


class TestIdleSocket:
    @contextmanager
    def connection(self, tls=False, buffered=False):
        client_sock, peer = socket.socketpair()
        stream = None
        try:
            client_sock.settimeout(2)
            peer.settimeout(2)
            if tls:
                certs = Path("tests/certs")
                server_context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
                server_context.load_cert_chain(
                    str(certs / "server.pem"), str(certs / "server.key")
                )
                client_context = ssl.create_default_context(
                    cafile=str(certs / "ca.pem")
                )
                peer = server_context.wrap_socket(
                    peer, server_side=True, do_handshake_on_connect=False
                )
                client_sock = client_context.wrap_socket(
                    client_sock,
                    server_hostname="localhost",
                    do_handshake_on_connect=False,
                )
                with ThreadPoolExecutor(max_workers=1) as executor:
                    handshake = executor.submit(peer.do_handshake)
                    client_sock.do_handshake()
                    handshake.result(timeout=2)
            stream = client_sock.makefile("rb")
            imap_class = IMAP4_TLS if tls else IMAP4WithTimeout
            imap = imap_class.__new__(imap_class)
            imap.sock = client_sock
            if sys.version_info < (3, 14):
                imap.file = stream
            imap._readbuf = []
            imap.debug = 0
            imap._cmd_log, imap._cmd_log_idx, imap._cmd_log_len = {}, 0, 10
            if buffered:
                # Use the socket reader from Python versions before 3.14.
                imap.readline = stream.readline
            client = IMAPClient.__new__(IMAPClient)
            client._imap = imap
            client._starttls_done = False
            client._cached_capabilities = (b"IDLE",)
            client._timeout = SocketTimeout(connect=2, read=1.25)
            yield client, peer
        finally:
            if stream is not None:
                stream.close()
            client_sock.close()
            peer.close()

    @pytest.mark.parametrize("poll", MODES)
    @pytest.mark.parametrize("tls", (False, True))
    @pytest.mark.parametrize("buffered", (False, True))
    def test_closed_peer(self, poll, tls, buffered):
        with self.connection(tls, buffered) as (client, peer):
            peer.close()
            with patch("imapclient.imapclient.POLL_SUPPORT", poll):
                with pytest.raises(IMAPClient.AbortError, match="EOF"):
                    client.idle_check(timeout=0.05)
            assert client.socket().gettimeout() == 1.25

    @pytest.mark.parametrize("poll", MODES)
    @pytest.mark.parametrize("tls", (False, True))
    def test_live_peer_without_data(self, poll, tls):
        with self.connection(tls) as (client, _):
            with patch("imapclient.imapclient.POLL_SUPPORT", poll):
                assert client.idle_check(timeout=0.01) == []
            assert client.socket().gettimeout() == 1.25

    @pytest.mark.parametrize("poll", MODES)
    @pytest.mark.parametrize("tls", (False, True))
    @pytest.mark.parametrize("buffered", (False, True))
    def test_live_peer_with_response(self, poll, tls, buffered):
        with self.connection(tls, buffered) as (client, peer):
            peer.sendall(b"* 1 EXISTS\r\n")
            with patch("imapclient.imapclient.POLL_SUPPORT", poll):
                assert client.idle_check(timeout=0.05) == [(1, b"EXISTS")]
            assert client.socket().gettimeout() == 1.25

    @pytest.mark.parametrize("poll", MODES)
    @pytest.mark.parametrize("tls", (False, True))
    def test_partial_response_is_kept_for_next_check(self, poll, tls):
        with self.connection(tls) as (client, peer):
            with patch("imapclient.imapclient.POLL_SUPPORT", poll):
                peer.sendall(b"* 1 EXISTS\r\n* 91 FETCH (FLAGS (")
                assert client.idle_check(timeout=0.05) == [(1, b"EXISTS")]
                peer.sendall(b"\\Seen)")
                assert client.idle_check(timeout=0.05) == []
                peer.sendall(b")\r\n* 2 EXISTS\r\n")
                assert client.idle_check(timeout=0.05) == [
                    (91, b"FETCH", (b"FLAGS", (b"\\Seen",))),
                    (2, b"EXISTS"),
                ]
            assert client.socket().gettimeout() == 1.25

    @pytest.mark.parametrize("poll", MODES)
    @pytest.mark.parametrize("tls", (False, True))
    @pytest.mark.parametrize("timeout", (0, 0.05))
    def test_responses_buffered_after_idle_continuation(self, poll, tls, timeout):
        with self.connection(tls) as (client, peer):
            peer.sendall(b"+ idling\r\n* 1 EXISTS\r\n* 2 EXISTS\r\n")
            # idle() consumes the continuation with a blocking readline, which
            # can prefetch complete untagged responses in the same socket read.
            assert client._imap.readline() == b"+ idling\r\n"
            with patch("imapclient.imapclient.POLL_SUPPORT", poll):
                assert client.idle_check(timeout=timeout) == [
                    (1, b"EXISTS"),
                    (2, b"EXISTS"),
                ]
                assert client.idle_check(timeout=0) == []
            assert client.socket().gettimeout() == 1.25

    @pytest.mark.parametrize("poll", MODES)
    def test_response_buffered_in_tls_after_idle_continuation(self, poll):
        with self.connection(tls=True) as (client, peer):
            # One TLS record exceeds the pre-3.14 Python file buffer, leaving
            # part of the response in the SSL object's decrypted-data buffer.
            payload = b"x" * 12000
            peer.sendall(b"+ idling\r\n* OK " + payload + b"\r\n* 2 EXISTS\r\n")
            assert client._imap.readline() == b"+ idling\r\n"
            with patch("imapclient.imapclient.POLL_SUPPORT", poll):
                assert client.idle_check(timeout=0) == [
                    (b"OK", payload),
                    (2, b"EXISTS"),
                ]
                assert client.idle_check(timeout=0) == []
            assert client.socket().gettimeout() == 1.25

    @pytest.mark.parametrize("poll", MODES)
    @pytest.mark.parametrize("tls", (False, True))
    def test_partial_response_buffered_after_idle_continuation(self, poll, tls):
        with self.connection(tls) as (client, peer):
            peer.sendall(b"+ idling\r\n* 1 EX")
            assert client._imap.readline() == b"+ idling\r\n"
            with patch("imapclient.imapclient.POLL_SUPPORT", poll):
                assert client.idle_check(timeout=0.01) == []
                peer.sendall(b"ISTS\r\n")
                assert client.idle_check(timeout=0.05) == [(1, b"EXISTS")]

    @pytest.mark.parametrize("tls", (False, True))
    def test_partial_response_is_kept_for_blocking_read(self, tls):
        with self.connection(tls) as (client, peer):
            peer.sendall(b"* 1 EX")
            assert client.idle_check(timeout=0.05) == []
            peer.sendall(b"ISTS\r\n* 2 EXISTS\r\n")
            assert client._imap.readline() == b"* 1 EXISTS\r\n"
            assert client._imap.readline() == b"* 2 EXISTS\r\n"

    @pytest.mark.parametrize("poll", MODES)
    @pytest.mark.parametrize("tls", (False, True))
    def test_peer_closed_after_partial_response(self, poll, tls):
        with self.connection(tls) as (client, peer):
            peer.sendall(b"* 1 EX")
            with patch("imapclient.imapclient.POLL_SUPPORT", poll):
                assert client.idle_check(timeout=0.05) == []
                peer.close()
                with pytest.raises(IMAPClient.AbortError):
                    client.idle_check(timeout=0.05)

    @pytest.mark.parametrize("poll", MODES)
    def test_data_after_empty_read_is_not_consumed(self, poll):
        with self.connection() as (client, peer):
            peer.sendall(b"x")
            with patch("imapclient.imapclient.POLL_SUPPORT", poll):
                with patch.object(
                    client._imap,
                    "_get_line",
                    side_effect=IMAPClient.AbortError("socket error: EOF"),
                ):
                    assert client.idle_check(timeout=0.05) == []
            assert client.socket().recv(1) == b"x"
            assert client.socket().gettimeout() == 1.25
