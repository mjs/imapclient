# Copyright (c) 2015, Menno Smits
# Released subject to the New BSD License
# Please see http://en.wikipedia.org/wiki/BSD_licenses

import imaplib
import io
import socket
import ssl
import sys
from typing import cast, Optional

MAX_LINE = 1_000_000  # The limit imaplib uses


class ResumableIMAP4(imaplib.IMAP4):
    """An IMAP4 connection which keeps a line that has only partly arrived.

    idle_check() reads from a non-blocking socket, so it can run out of data in
    the middle of a line. Before Python 3.14, imaplib then returns the first
    part as if it was a complete line (plain sockets) or loses it (TLS). Keep
    that part for the next read instead, as imaplib does since Python 3.14.
    """

    def _has_buffered_response(self) -> bool:
        """Check for a buffered response while the socket is non-blocking."""
        if sys.version_info < (3, 14):
            file = cast(io.BufferedReader, self.file)
            try:
                if b"\n" in file.peek(1):
                    return True
            except (BlockingIOError, ssl.SSLWantReadError):
                pass
        elif any(b"\n" in part for part in self._readbuf):
            return True

        # TLS can also have decrypted data ready when the socket itself is not
        # readable. The ordinary non-blocking reader will handle partial lines.
        return isinstance(self.sock, ssl.SSLSocket) and self.sock.pending() > 0

    if sys.version_info < (3, 14):
        _partial_line = b""

        def readline(self) -> bytes:
            if self.sock.gettimeout() != 0:
                line = self._partial_line + super().readline()
                self._partial_line = b""
                return line

            file = cast(io.BufferedReader, self.file)
            while not self._partial_line.endswith(b"\n"):
                if len(self._partial_line) > MAX_LINE:
                    raise self.error("got more than %d bytes" % MAX_LINE)
                # peek() only reads from the socket when nothing is buffered,
                # so nothing is lost if there is no data yet.
                available = len(file.peek())
                if not available:
                    return b""
                self._partial_line += file.readline(available)
            line, self._partial_line = self._partial_line, b""
            return line


class IMAP4WithTimeout(ResumableIMAP4):
    def __init__(self, address: str, port: int, timeout: Optional[float]) -> None:
        self._timeout = timeout
        super().__init__(address, port, timeout=timeout)

    def _create_socket(self, timeout: Optional[float] = None) -> socket.socket:
        return socket.create_connection(
            (self.host, self.port), timeout if timeout is not None else self._timeout
        )
