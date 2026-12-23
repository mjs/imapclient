# Copyright (c) 2014, Menno Smits
# Released subject to the New BSD License
# Please see http://en.wikipedia.org/wiki/BSD_licenses

"""
Unit tests for the FetchTokeniser and FetchParser classes
"""

import unittest
from datetime import datetime
from unittest.mock import patch

from imapclient.datetime_util import datetime_to_native
from imapclient.exceptions import ProtocolError
from imapclient.fixed_offset import FixedOffset
from imapclient.response_parser import (
    parse_fetch_response,
    parse_message_list,
    parse_response,
)
from imapclient.response_types import Address, Envelope

# TODO: test invalid dates and times


CRLF = b"\r\n"


class TestParseResponse(unittest.TestCase):
    def test_unquoted(self):
        self._test(b"FOO", b"FOO")
        self._test(b"F.O:-O_0;", b"F.O:-O_0;")
        self._test(rb"\Seen", rb"\Seen")

    def test_string(self):
        self._test(b'"TEST"', b"TEST")

    def test_int(self):
        self._test(b"45", 45)

    def test_int_zero(self):
        self._test(b"0", 0)

    def test_not_an_int(self):
        self._test(b"0123", b"0123")

    def test_nil(self):
        self._test(b"NIL", None)

    def test_empty_tuple(self):
        self._test(b"()", ())

    def test_tuple(self):
        self._test(b'(123 "foo" GeE)', (123, b"foo", b"GeE"))

    def test_int_and_tuple(self):
        self._test(b'1 (123 "foo")', (1, (123, b"foo")), wrap=False)

    def test_nested_tuple(self):
        self._test(b'(123 "foo" ("more" NIL) 66)', (123, b"foo", (b"more", None), 66))

    def test_deeper_nest_tuple(self):
        self._test(
            b'(123 "foo" ((0 1 2) "more" NIL) 66)',
            (123, b"foo", ((0, 1, 2), b"more", None), 66),
        )

    def test_complex_mixed(self):
        self._test(
            b'((FOO "PLAIN" ("CHARSET" "US-ASCII") NIL NIL "7BIT" 1152 23) '
            b'("TEXT" "PLAIN" ("CHARSET" "US-ASCII" "NAME" "cc.diff") '
            b'"<hi.there>" "foo" "BASE64" 4554 73) "MIXED")',
            (
                (
                    b"FOO",
                    b"PLAIN",
                    (b"CHARSET", b"US-ASCII"),
                    None,
                    None,
                    b"7BIT",
                    1152,
                    23,
                ),
                (
                    b"TEXT",
                    b"PLAIN",
                    (b"CHARSET", b"US-ASCII", b"NAME", b"cc.diff"),
                    b"<hi.there>",
                    b"foo",
                    b"BASE64",
                    4554,
                    73,
                ),
                b"MIXED",
            ),
        )

    def test_envelopey(self):
        self._test(
            b'(UID 5 ENVELOPE ("internal_date" "subject" '
            b'(("name" NIL "address1" "domain1.com")) '
            b'((NIL NIL "address2" "domain2.com")) '
            b'(("name" NIL "address3" "domain3.com")) '
            b'((NIL NIL "address4" "domain4.com")) '
            b'NIL NIL "<reply-to-id>" "<msg_id>"))',
            (
                b"UID",
                5,
                b"ENVELOPE",
                (
                    b"internal_date",
                    b"subject",
                    ((b"name", None, b"address1", b"domain1.com"),),
                    ((None, None, b"address2", b"domain2.com"),),
                    ((b"name", None, b"address3", b"domain3.com"),),
                    ((None, None, b"address4", b"domain4.com"),),
                    None,
                    None,
                    b"<reply-to-id>",
                    b"<msg_id>",
                ),
            ),
        )

    def test_envelopey_quoted(self):
        self._test(
            b'(UID 5 ENVELOPE ("internal_date" "subject with \\"quotes\\"" '
            b'(("name" NIL "address1" "domain1.com")) '
            b'((NIL NIL "address2" "domain2.com")) '
            b'(("name" NIL "address3" "domain3.com")) '
            b'((NIL NIL "address4" "domain4.com")) '
            b'NIL NIL "<reply-to-id>" "<msg_id>"))',
            (
                b"UID",
                5,
                b"ENVELOPE",
                (
                    b"internal_date",
                    b'subject with "quotes"',
                    ((b"name", None, b"address1", b"domain1.com"),),
                    ((None, None, b"address2", b"domain2.com"),),
                    ((b"name", None, b"address3", b"domain3.com"),),
                    ((None, None, b"address4", b"domain4.com"),),
                    None,
                    None,
                    b"<reply-to-id>",
                    b"<msg_id>",
                ),
            ),
        )

    def test_literal(self):
        literal_text = add_crlf(b"012\n" b"abc def XYZ\n")
        self._test([(b"{18}", literal_text)], literal_text)

    def test_literal_with_more(self):
        literal_text = add_crlf(b"012\n" b"abc def XYZ\n")
        response = [(b'(12 "foo" {18}', literal_text), b")"]
        self._test(response, (12, b"foo", literal_text))

    def test_literal8(self):
        literal_text = b"a\x00b\r\n"
        self._test([(b"~{5}", literal_text)], literal_text)
        self._test([(b"(12 ~{5}", literal_text), b")"], (12, literal_text))

    def test_bad_literal8(self):
        self._test_parse_error(
            [(b"~{99}", b"abc")], "Expecting literal of size 99, got 3"
        )

    def test_quoted_specials(self):
        self._test(rb'"\"foo bar\""', b'"foo bar"')
        self._test(rb'"foo \"bar\""', b'foo "bar"')
        self._test(rb'"foo\\bar"', rb"foo\bar")

    def test_square_brackets(self):
        self._test(b"foo[bar rrr]", b"foo[bar rrr]")
        self._test(b'"foo[bar rrr]"', b"foo[bar rrr]")
        self._test(b"[foo bar]def", b"[foo bar]def")
        self._test(b"(foo [bar rrr])", (b"foo", b"[bar rrr]"))

    def test_unclosed_square_bracket_inside_atom(self):
        self._test(b'(foo) "." bar[baz', ((b"foo",), b".", b"bar[baz"), wrap=False)
        self._test(b"(foo foo[bar rrr])", (b"foo", b"foo[bar rrr]"))

    def test_incomplete_tuple(self):
        self._test_parse_error(b"abc (1 2", r'Tuple incomplete before "\(1 2"')

    def test_bad_literal(self):
        self._test_parse_error(
            [(b"{99}", b"abc")], "Expecting literal of size 99, got 3"
        )

    def test_bad_quoting(self):
        self._test_parse_error(b'"abc next', """No closing '"'""")

    def _test(self, to_parse, expected, wrap=True):
        if wrap:
            # convenience - expected value should be wrapped in another tuple
            expected = (expected,)
        if not isinstance(to_parse, list):
            to_parse = [to_parse]
        output = parse_response(to_parse)
        self.assertSequenceEqual(output, expected)

    def _test_parse_error(self, to_parse, expected_msg):
        if not isinstance(to_parse, list):
            to_parse = [to_parse]
        self.assertRaisesRegex(ProtocolError, expected_msg, parse_response, to_parse)


class TestParseMessageList(unittest.TestCase):
    def test_basic(self):
        out = parse_message_list([b"1 2 3"])
        self.assertSequenceEqual(out, [1, 2, 3])
        self.assertEqual(out.modseq, None)

    def test_one_id(self):
        self.assertSequenceEqual(parse_message_list([b"4"]), [4])

    def test_modseq(self):
        out = parse_message_list([b"1 2 3 (modseq 999)"])
        self.assertSequenceEqual(out, [1, 2, 3])
        self.assertEqual(out.modseq, 999)

    def test_modseq_no_space(self):
        out = parse_message_list([b"1 2 3(modseq 999)"])
        self.assertSequenceEqual(out, [1, 2, 3])
        self.assertEqual(out.modseq, 999)

    def test_modseq_interleaved(self):
        # Unlikely but test it anyway.
        out = parse_message_list([b"1 2 (modseq 9) 3 4"])
        self.assertSequenceEqual(out, [1, 2, 3, 4])
        self.assertEqual(out.modseq, 9)

    def test_unexpected_token(self):
        # Anything other than message ids and a MODSEQ section is a
        # malformed SEARCH response and must not be silently dropped.
        for data in [b"1 2 garbage 3", b"1 NIL", b'1 "2"', b"1 -2"]:
            with self.subTest(data=data):
                with self.assertRaisesRegex(
                    ValueError, "unexpected message list format"
                ):
                    parse_message_list([data])

    def test_malformed_modseq(self):
        for data in [
            b"1 2 (MODSEQ abc)",
            b"1 2 (MODSEQ)",
            b"1 2 (MODSEQ 1 2)",
            b"1 2 (FOO 9)",
            b"1 (1 2)",
        ]:
            with self.subTest(data=data):
                with self.assertRaisesRegex(
                    ValueError, "unexpected message list format"
                ):
                    parse_message_list([data])


class TestParseFetchResponse(unittest.TestCase):
    def test_basic(self):
        self.assertEqual(parse_fetch_response([b"4 ()"]), {4: {b"SEQ": 4}})

    def test_none_special_case(self):
        self.assertEqual(parse_fetch_response([None]), {})

    def test_bad_msgid(self):
        self.assertRaises(ProtocolError, parse_fetch_response, [b"abc ()"])

    def test_bad_data(self):
        self.assertRaises(ProtocolError, parse_fetch_response, [b"2 WHAT"])

    def test_missing_data(self):
        self.assertRaises(ProtocolError, parse_fetch_response, [b"2"])

    def test_simple_pairs(self):
        self.assertEqual(
            parse_fetch_response([b'23 (ABC 123 StUfF "hello")']),
            {23: {b"ABC": 123, b"STUFF": b"hello", b"SEQ": 23}},
        )

    def test_odd_pairs(self):
        self.assertRaises(ProtocolError, parse_fetch_response, [b"(ONE)"])
        self.assertRaises(ProtocolError, parse_fetch_response, [b"(ONE TWO THREE)"])

    def test_UID(self):
        self.assertEqual(parse_fetch_response([b"23 (UID 76)"]), {76: {b"SEQ": 23}})
        self.assertEqual(parse_fetch_response([b"23 (uiD 76)"]), {76: {b"SEQ": 23}})

    def test_not_uid_is_key(self):
        self.assertEqual(
            parse_fetch_response([b"23 (UID 76)"], uid_is_key=False),
            {23: {b"UID": 76, b"SEQ": 23}},
        )

    def test_skip_missing_uid(self):
        # Without skipping, the response without a UID would be keyed by its
        # sequence number and merged into the data for UID 76.
        self.assertEqual(
            parse_fetch_response(
                [b"23 (UID 76 FLAGS (Foo))", b"76 (FLAGS (Bar))"],
                skip_missing_uid=True,
            ),
            {76: {b"SEQ": 23, b"FLAGS": (b"Foo",)}},
        )

    def test_bad_UID(self):
        self.assertRaises(ProtocolError, parse_fetch_response, [b"(UID X)"])

    def test_bad_attribute_name(self):
        # The attribute name must be an atom; anything else is a
        # malformed response, not something to crash on with
        # AttributeError.
        for resp in (b"1 (123 456)", b"1 (NIL x)", b"1 ((UID) 123)"):
            with self.subTest(resp=resp):
                self.assertRaises(ProtocolError, parse_fetch_response, [resp])

    def test_BODY_malformed(self):
        for resp in (
            b"1 (BODY ())",
            b"1 (BODYSTRUCTURE ())",
            b"1 (BODY NIL)",
            b"1 (BODY 123)",
            # A bare string used to be silently turned into a tuple of
            # its byte values.
            b'1 (BODY "text")',
            # Multipart body with no subtype: the last part used to be
            # duplicated as the subtype.
            b'1 (BODY (("text" "plain") ("text" "html")))',
            # Empty nested part.
            b'1 (BODY (() "mixed"))',
        ):
            with self.subTest(resp=resp):
                self.assertRaises(ProtocolError, parse_fetch_response, [resp])

    def test_FLAGS(self):
        self.assertEqual(
            parse_fetch_response([rb"23 (FLAGS (\Seen Stuff))"]),
            {23: {b"SEQ": 23, b"FLAGS": (rb"\Seen", b"Stuff")}},
        )

    def test_multiple_messages(self):
        self.assertEqual(
            parse_fetch_response([b"2 (FLAGS (Foo Bar)) ", b"7 (FLAGS (Baz Sneeve))"]),
            {
                2: {b"FLAGS": (b"Foo", b"Bar"), b"SEQ": 2},
                7: {b"FLAGS": (b"Baz", b"Sneeve"), b"SEQ": 7},
            },
        )

    def test_same_message_appearing_multiple_times(self):
        # This can occur when server sends unsolicited FETCH responses
        # (e.g. RFC 4551)
        self.assertEqual(
            parse_fetch_response([b"2 (FLAGS (Foo Bar)) ", b"2 (MODSEQ 4)"]),
            {2: {b"FLAGS": (b"Foo", b"Bar"), b"SEQ": 2, b"MODSEQ": 4}},
        )

    def test_literals(self):
        self.assertEqual(
            parse_fetch_response(
                [
                    (b"1 (RFC822.TEXT {4}", b"body"),
                    (b" RFC822 {21}", b"Subject: test\r\n\r\nbody"),
                    b")",
                ]
            ),
            {
                1: {
                    b"RFC822.TEXT": b"body",
                    b"RFC822": b"Subject: test\r\n\r\nbody",
                    b"SEQ": 1,
                }
            },
        )

    def test_literals_and_keys_with_square_brackets(self):
        self.assertEqual(
            parse_fetch_response([(b"1 (BODY[TEXT] {11}", b"Hi there.\r\n"), b")"]),
            {1: {b"BODY[TEXT]": b"Hi there.\r\n", b"SEQ": 1}},
        )

    def test_BINARY_literal8(self):
        # Servers send BINARY[] data as a literal8 (RFC 3516)
        self.assertEqual(
            parse_fetch_response(
                [(b"1 (UID 5 BINARY[1] ~{3}", b"a\x00c"), b" FLAGS (\\Seen))"]
            ),
            {5: {b"BINARY[1]": b"a\x00c", b"FLAGS": (b"\\Seen",), b"SEQ": 1}},
        )

    def test_BODY_HEADER_FIELDS(self):
        header_text = b"Subject: A subject\r\nFrom: Some one <someone@mail.com>\r\n\r\n"
        self.assertEqual(
            parse_fetch_response(
                [
                    (
                        b"123 (UID 31710 BODY[HEADER.FIELDS (from subject)] {57}",
                        header_text,
                    ),
                    b")",
                ]
            ),
            {31710: {b"BODY[HEADER.FIELDS (FROM SUBJECT)]": header_text, b"SEQ": 123}},
        )

    def test_flag_with_unclosed_square_bracket(self):
        # A keyword such as "a[b" followed by a BODY[...] item
        self.assertEqual(
            parse_fetch_response(
                [(b"1 (UID 5 FLAGS (\\Seen a[b) BODY[TEXT] {6}", b"hello\n"), b")"]
            ),
            {
                5: {
                    b"FLAGS": (b"\\Seen", b"a[b"),
                    b"BODY[TEXT]": b"hello\n",
                    b"SEQ": 1,
                }
            },
        )

    def test_BODY(self):
        self.check_BODYish_single_part(b"BODY")
        self.check_BODYish_multipart(b"BODY")
        self.check_BODYish_nested_multipart(b"BODY")

    def test_BODYSTRUCTURE(self):
        self.check_BODYish_single_part(b"BODYSTRUCTURE")
        self.check_BODYish_nested_multipart(b"BODYSTRUCTURE")

    def check_BODYish_single_part(self, respType):
        text = (
            b"123 (UID 317 "
            + respType
            + b'("TEXT" "PLAIN" ("CHARSET" "us-ascii") NIL NIL "7BIT" 16 1))'
        )
        parsed = parse_fetch_response([text])
        self.assertEqual(
            parsed,
            {
                317: {
                    respType: (
                        b"TEXT",
                        b"PLAIN",
                        (b"CHARSET", b"us-ascii"),
                        None,
                        None,
                        b"7BIT",
                        16,
                        1,
                    ),
                    b"SEQ": 123,
                }
            },
        )
        self.assertFalse(parsed[317][respType].is_multipart)

    def check_BODYish_multipart(self, respType):
        text = (
            b"123 (UID 269 " + respType + b" "
            b'(("TEXT" "HTML" ("CHARSET" "us-ascii") NIL NIL "QUOTED-PRINTABLE" 55 3)'
            b'("TEXT" "PLAIN" ("CHARSET" "us-ascii") NIL NIL "7BIT" 26 1) "MIXED"))'
        )
        parsed = parse_fetch_response([text])
        self.assertEqual(
            parsed,
            {
                269: {
                    respType: (
                        [
                            (
                                b"TEXT",
                                b"HTML",
                                (b"CHARSET", b"us-ascii"),
                                None,
                                None,
                                b"QUOTED-PRINTABLE",
                                55,
                                3,
                            ),
                            (
                                b"TEXT",
                                b"PLAIN",
                                (b"CHARSET", b"us-ascii"),
                                None,
                                None,
                                b"7BIT",
                                26,
                                1,
                            ),
                        ],
                        b"MIXED",
                    ),
                    b"SEQ": 123,
                }
            },
        )
        self.assertTrue(parsed[269][respType].is_multipart)

    def check_BODYish_nested_multipart(self, respType):
        text = (
            b"1 (" + respType + b"("
            b"("
            b'("text" "html" ("charset" "utf-8") NIL NIL "7bit" 97 3 NIL NIL NIL NIL)'
            b'("text" "plain" ("charset" "utf-8") NIL NIL "7bit" 62 3 NIL NIL NIL NIL)'
            b'"alternative" ("boundary" "===============8211050864078048428==") NIL NIL NIL'
            b")"
            b'("text" "plain" ("charset" "utf-8") NIL NIL "7bit" 16 1 NIL ("attachment" ("filename" "attachment.txt")) NIL NIL) '
            b'"mixed" ("boundary" "===============0373402508605428821==") NIL NIL NIL))'
        )

        parsed = parse_fetch_response([text])
        self.assertEqual(
            parsed,
            {
                1: {
                    respType: (
                        [
                            (
                                [
                                    (
                                        b"text",
                                        b"html",
                                        (b"charset", b"utf-8"),
                                        None,
                                        None,
                                        b"7bit",
                                        97,
                                        3,
                                        None,
                                        None,
                                        None,
                                        None,
                                    ),
                                    (
                                        b"text",
                                        b"plain",
                                        (b"charset", b"utf-8"),
                                        None,
                                        None,
                                        b"7bit",
                                        62,
                                        3,
                                        None,
                                        None,
                                        None,
                                        None,
                                    ),
                                ],
                                b"alternative",
                                (b"boundary", b"===============8211050864078048428=="),
                                None,
                                None,
                                None,
                            ),
                            (
                                b"text",
                                b"plain",
                                (b"charset", b"utf-8"),
                                None,
                                None,
                                b"7bit",
                                16,
                                1,
                                None,
                                (b"attachment", (b"filename", b"attachment.txt")),
                                None,
                                None,
                            ),
                        ],
                        b"mixed",
                        (b"boundary", b"===============0373402508605428821=="),
                        None,
                        None,
                        None,
                    ),
                    b"SEQ": 1,
                }
            },
        )
        self.assertTrue(parsed[1][respType].is_multipart)
        self.assertTrue(parsed[1][respType][0][0].is_multipart)
        self.assertFalse(parsed[1][respType][0][0][0][0].is_multipart)

    def test_partial_fetch(self):
        body = b"01234567890123456789"
        self.assertEqual(
            parse_fetch_response([(b"123 (UID 367 BODY[]<0> {20}", body), b")"]),
            {367: {b"BODY[]<0>": body, b"SEQ": 123}},
        )

    def test_ENVELOPE(self):
        envelope_str = (
            b"1 (ENVELOPE ( "
            b'"Sun, 24 Mar 2013 22:06:10 +0200" '
            b'"subject" '
            b'(("name" NIL "address1" "domain1.com")) '  # from (name and address)
            b'((NIL NIL "address2" "domain2.com")) '  # sender (just address)
            b'(("name" NIL "address3" "domain3.com") NIL) '  # reply to
            b"NIL"  # to (no address)
            b'((NIL NIL "address4" "domain4.com") '  # cc
            b'("person" NIL "address4b" "domain4b.com")) '
            b"NIL "  # bcc
            b'"<reply-to-id>" '
            b'"<msg_id>"))'
        )

        output = parse_fetch_response([envelope_str], normalise_times=False)

        self.assertEqual(
            output[1][b"ENVELOPE"],
            Envelope(
                datetime(2013, 3, 24, 22, 6, 10, tzinfo=FixedOffset(120)),
                b"subject",
                (Address(b"name", None, b"address1", b"domain1.com"),),
                (Address(None, None, b"address2", b"domain2.com"),),
                (Address(b"name", None, b"address3", b"domain3.com"),),
                None,
                (
                    Address(None, None, b"address4", b"domain4.com"),
                    Address(b"person", None, b"address4b", b"domain4b.com"),
                ),
                None,
                b"<reply-to-id>",
                b"<msg_id>",
            ),
        )

    def test_ENVELOPE_with_no_date(self):
        envelope_str = (
            b"1 (ENVELOPE ( "
            b"NIL "
            b'"subject" '
            b"NIL "
            b"NIL "
            b"NIL "
            b"NIL "
            b"NIL "
            b"NIL "
            b'"<reply-to-id>" '
            b'"<msg_id>"))'
        )

        output = parse_fetch_response([envelope_str], normalise_times=False)

        self.assertEqual(
            output[1][b"ENVELOPE"],
            Envelope(
                None,
                b"subject",
                None,
                None,
                None,
                None,
                None,
                None,
                b"<reply-to-id>",
                b"<msg_id>",
            ),
        )

    def test_ENVELOPE_with_invalid_date(self):
        envelope_str = (
            b"1 (ENVELOPE ( "
            b'"wtf" '  # bad date
            b'"subject" '
            b"NIL NIL NIL NIL NIL NIL "
            b'"<reply-to-id>" "<msg_id>"))'
        )

        output = parse_fetch_response([envelope_str], normalise_times=False)

        self.assertEqual(
            output[1][b"ENVELOPE"],
            Envelope(
                None,
                b"subject",
                None,
                None,
                None,
                None,
                None,
                None,
                b"<reply-to-id>",
                b"<msg_id>",
            ),
        )

    def test_ENVELOPE_malformed(self):
        for envelope in (
            b"NIL",
            b'("date" "subject" NIL NIL NIL NIL NIL NIL NIL)',
            # Address list is not a list of address tuples.
            b'("date" "subject" "notalist" NIL NIL NIL NIL NIL NIL NIL)',
            # Address tuple with too few fields.
            b'("date" "subject" (("name" NIL "box")) NIL NIL NIL NIL NIL NIL NIL)',
            # Address entry is a string, not a tuple.
            b'("date" "subject" ("notatuple") NIL NIL NIL NIL NIL NIL NIL)',
        ):
            with self.subTest(envelope=envelope):
                self.assertRaisesRegex(
                    ProtocolError,
                    "Invalid ENVELOPE",
                    parse_fetch_response,
                    [b"1 (ENVELOPE " + envelope + b")"],
                )

    def test_ENVELOPE_with_empty_addresses(self):
        envelope_str = (
            b"1 (ENVELOPE ( "
            b"NIL "
            b'"subject" '
            b'(("name" NIL "address1" "domain1.com") NIL) '
            b'(NIL (NIL NIL "address2" "domain2.com")) '
            b'(("name" NIL "address3" "domain3.com") NIL ("name" NIL "address3b" "domain3b.com")) '
            b"NIL"
            b'((NIL NIL "address4" "domain4.com") '
            b'("person" NIL "address4b" "domain4b.com")) '
            b'NIL "<reply-to-id>" "<msg_id>"))'
        )

        output = parse_fetch_response([envelope_str], normalise_times=False)

        self.assertEqual(
            output[1][b"ENVELOPE"],
            Envelope(
                None,
                b"subject",
                (Address(b"name", None, b"address1", b"domain1.com"),),
                (Address(None, None, b"address2", b"domain2.com"),),
                (
                    Address(b"name", None, b"address3", b"domain3.com"),
                    Address(b"name", None, b"address3b", b"domain3b.com"),
                ),
                None,
                (
                    Address(None, None, b"address4", b"domain4.com"),
                    Address(b"person", None, b"address4b", b"domain4b.com"),
                ),
                None,
                b"<reply-to-id>",
                b"<msg_id>",
            ),
        )

    def test_INTERNALDATE(self):
        out = parse_fetch_response(
            [b'1 (INTERNALDATE " 9-Feb-2007 17:08:08 -0430")'], normalise_times=False
        )
        self.assertEqual(
            out[1][b"INTERNALDATE"],
            datetime(2007, 2, 9, 17, 8, 8, 0, FixedOffset(-4 * 60 - 30)),
        )

    def test_INTERNALDATE_normalised(self):
        output = parse_fetch_response(
            [b'3 (INTERNALDATE " 9-Feb-2007 17:08:08 -0430")']
        )
        dt = output[3][b"INTERNALDATE"]
        self.assertTrue(dt.tzinfo is None)  # Returned date should be in local timezone
        expected_dt = datetime_to_native(
            datetime(2007, 2, 9, 17, 8, 8, 0, FixedOffset(-4 * 60 - 30))
        )
        self.assertEqual(dt, expected_dt)

    def test_INTERNALDATE_NIL(self):
        out = parse_fetch_response([b"1 (INTERNALDATE NIL)"])
        self.assertEqual(out[1][b"INTERNALDATE"], None)

    def test_INTERNALDATE_not_a_string(self):
        # Like an unparseable date string, a non-string INTERNALDATE
        # yields None rather than crashing the whole FETCH parse.
        out = parse_fetch_response([b"1 (INTERNALDATE 123)"])
        self.assertEqual(out[1][b"INTERNALDATE"], None)

    def test_mixed_types(self):
        self.assertEqual(
            parse_fetch_response(
                [
                    (
                        b'1 (INTERNALDATE " 9-Feb-2007 17:08:08 +0100" RFC822 {21}',
                        b"Subject: test\r\n\r\nbody",
                    ),
                    b")",
                ]
            ),
            {
                1: {
                    b"INTERNALDATE": datetime_to_native(
                        datetime(2007, 2, 9, 17, 8, 8, 0, FixedOffset(60))
                    ),
                    b"RFC822": b"Subject: test\r\n\r\nbody",
                    b"SEQ": 1,
                }
            },
        )

    def test_Address_str(self):
        self.assertEqual(
            str(Address(b"Mary Jane", None, b"mary", b"jane.org")),
            "Mary Jane <mary@jane.org>",
        )

        self.assertEqual(
            str(Address("Mary Jane", None, "mary", "jane.org")),
            "Mary Jane <mary@jane.org>",
        )

        self.assertEqual(
            str(Address("Anonymous", None, "undisclosed-recipients", None)),
            "Anonymous <undisclosed-recipients>",
        )

        self.assertEqual(
            str(Address(None, None, None, "undisclosed-recipients")),
            "undisclosed-recipients",
        )

        # the address that ends an RFC 3501 group
        self.assertEqual(str(Address(None, None, None, None)), "")

    @patch("imapclient.util.logger")
    def test_Address_str_ignores_encoding_error(self, mock_logger):
        self.assertEqual(
            str(
                Address(
                    b"Russian \xc2\xeb\xe0\xe4\xe8\xec\xe8\xf0",
                    None,
                    b"g\xe9rard",
                    "domain.org",
                )
            ),
            "Russian  <grard@domain.org>",
        )
        # Ensure warning has been triggered twice, for name and mailbox bytes
        self.assertEqual(mock_logger.warning.call_count, 2)


def add_crlf(text):
    return CRLF.join(text.splitlines()) + CRLF
