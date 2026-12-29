# This file contains two main methods used to encode and decode UTF-7
# string, described in the RFC 3501. There are some variations specific
# to IMAP4rev1, so the built-in Python UTF-7 codec can't be used instead.
#
# The main difference is the shift character (used to switch from ASCII to
# base64 encoding context), which is & in this modified UTF-7 convention,
# since + is considered as mainly used in mailbox names.
# Other variations and examples can be found in the RFC 3501, section 5.1.3.

import binascii
from typing import List, Union


def encode(s: Union[str, bytes]) -> bytes:
    """Encode a folder name using IMAP modified UTF-7 encoding.

    Input is unicode; output is bytes (Python 3) or str (Python 2). If
    non-unicode input is provided, the input is returned unchanged.
    """
    if not isinstance(s, str):
        return s

    res = bytearray()

    b64_buffer: List[str] = []

    def consume_b64_buffer(buf: List[str]) -> None:
        """
        Consume the buffer by encoding it into a modified base 64 representation
        and surround it with shift characters & and -
        """
        if buf:
            res.extend(b"&" + base64_utf7_encode(buf) + b"-")
            del buf[:]

    for c in s:
        # printable ascii case should not be modified
        o = ord(c)
        if 0x20 <= o <= 0x7E:
            consume_b64_buffer(b64_buffer)
            # Special case: & is used as shift character so we need to escape it in ASCII
            if o == 0x26:  # & = 0x26
                res.extend(b"&-")
            else:
                res.append(o)

        # Bufferize characters that will be encoded in base64 and append them later
        # in the result, when iterating over ASCII character or the end of string
        else:
            b64_buffer.append(c)

    # Consume the remaining buffer if the string finish with non-ASCII characters
    consume_b64_buffer(b64_buffer)

    return bytes(res)


AMPERSAND_ORD = ord("&")
DASH_ORD = ord("-")
PLUS_ORD = ord("+")
COMMA_ORD = ord(",")
UPPER_A_ORD = ord("A")
UPPER_Z_ORD = ord("Z")
LOWER_A_ORD = ord("a")
LOWER_Z_ORD = ord("z")
ZERO_ORD = ord("0")
NINE_ORD = ord("9")


def decode(s: Union[bytes, str]) -> str:
    """Decode a folder name from IMAP modified UTF-7 encoding to unicode.

    Input is bytes (Python 3) or str (Python 2); output is always
    unicode. If non-bytes/str input is provided, the input is returned
    unchanged.
    """
    if not isinstance(s, bytes):
        return s

    res = []
    # Store base64 substring that will be decoded once stepping on end shift character
    b64_buffer = bytearray()
    for i, c in enumerate(s):
        # Shift character without anything in buffer -> starts storing base64 substring
        if c == AMPERSAND_ORD and not b64_buffer:
            b64_buffer.append(c)
        # End shift char. -> append the decoded buffer to the result and reset it
        elif c == DASH_ORD and b64_buffer:
            # Special case &-, representing "&" escaped
            if len(b64_buffer) == 1:
                res.append("&")
            else:
                res.append(base64_utf7_decode(b64_buffer[1:]))
            b64_buffer = bytearray()
        # Still buffering between the shift character and the shift back to ASCII
        elif b64_buffer:
            # A shift sequence may only contain modified base64 characters
            # (RFC 3501 section 5.1.3). Anything else is malformed; passing
            # it to the UTF-7 codec would silently treat it as the end of
            # the sequence and keep the rest as literal text.
            if not (
                UPPER_A_ORD <= c <= UPPER_Z_ORD
                or LOWER_A_ORD <= c <= LOWER_Z_ORD
                or ZERO_ORD <= c <= NINE_ORD
                or c in (PLUS_ORD, COMMA_ORD)
            ):
                raise UnicodeDecodeError(
                    "utf-7",
                    s,
                    i,
                    i + 1,
                    "invalid character in shift sequence",
                )
            b64_buffer.append(c)
        # No buffer initialized yet, should be an ASCII printable char
        else:
            res.append(chr(c))

    # A shift sequence must be terminated by '-'; a trailing '&' (or an
    # unterminated sequence like '&Jjo') is malformed. Without this check
    # a bare '&' silently decodes to '+' via the UTF-7 codec.
    if b64_buffer:
        raise UnicodeDecodeError(
            "utf-7",
            s,
            len(s) - len(b64_buffer),
            len(s),
            "unterminated shift sequence",
        )

    return "".join(res)


def base64_utf7_encode(buffer: List[str]) -> bytes:
    s = "".join(buffer).encode("utf-16be")
    return binascii.b2a_base64(s).rstrip(b"\n=").replace(b"/", b",")


def base64_utf7_decode(s: bytearray) -> str:
    s_utf7 = b"+" + s.replace(b",", b"/") + b"-"
    return s_utf7.decode("utf-7")
