# Copyright (c) 2014, Menno Smits
# Released subject to the New BSD License
# Please see http://en.wikipedia.org/wiki/BSD_licenses

import io
import itertools
import logging
import socket
import sys
import warnings
from datetime import datetime
from select import POLLIN
from unittest.mock import Mock, patch, sentinel

import pytest

import imapclient
from imapclient.exceptions import CapabilityError, IMAPClientError, ProtocolError
from imapclient.fixed_offset import FixedOffset
from imapclient.imapclient import (
    _parse_quota,
)
from imapclient.imapclient import IMAPClient as RealIMAPClient
from imapclient.imapclient import (
    IMAPlibLoggerAdapter,
    literal,
    MailboxQuotaRoots,
    Quota,
    require_capability,
    SocketTimeout,
)
from imapclient.testable_imapclient import TestableIMAPClient as IMAPClient


class TestCreateIMAP4:
    @pytest.fixture(autouse=True)
    def _setup_client(self, client):
        self.client = client

    @patch("imapclient.imapclient.sys.version_info", (3, 8, 0))
    @patch("imapclient.imapclient.tls.IMAP4_TLS")
    @patch("imapclient.imapclient.imap4.IMAP4WithTimeout")
    def test_python_38_does_not_pass_connect_timeout(self, plain_imap, tls_imap):
        self.client._timeout = SocketTimeout(None, 30)
        self.client.ssl_context = sentinel.ssl_context

        self.client.ssl = True
        assert RealIMAPClient._create_IMAP4(self.client) is tls_imap.return_value
        tls_imap.assert_called_once_with("somehost", 993, sentinel.ssl_context)
        plain_imap.assert_not_called()

        self.client.ssl = False
        assert RealIMAPClient._create_IMAP4(self.client) is plain_imap.return_value
        plain_imap.assert_called_once_with("somehost", 993)

    @patch("imapclient.imapclient.sys.version_info", (3, 8, 0))
    @patch("imapclient.imapclient.tls.IMAP4_TLS")
    @patch("imapclient.imapclient.imap4.IMAP4WithTimeout")
    @pytest.mark.parametrize("use_ssl", [True, False])
    def test_python_38_rejects_connect_timeout(self, plain_imap, tls_imap, use_ssl):
        self.client._timeout = SocketTimeout(10, 30)

        self.client.ssl = use_ssl
        with pytest.raises(ValueError, match="connection timeout is not supported"):
            RealIMAPClient._create_IMAP4(self.client)

        tls_imap.assert_not_called()
        plain_imap.assert_not_called()


class TestListFolders:
    @pytest.fixture(autouse=True)
    def _setup_client(self, client):
        self.client = client

    def test_list_folders(self):
        self.client._imap._simple_command.return_value = ("OK", [b"something"])
        self.client._imap._untagged_response.return_value = (
            "LIST",
            sentinel.folder_data,
        )
        self.client._proc_folder_list = Mock(return_value=sentinel.folder_list)

        folders = self.client.list_folders("foo", "bar")

        self.client._imap._simple_command.assert_called_once_with(
            "LIST", b'"foo"', b'"bar"'
        )
        assert self.client._proc_folder_list.call_args == ((sentinel.folder_data,), {})
        assert folders is sentinel.folder_list

    def test_list_sub_folders(self):
        self.client._imap._simple_command.return_value = ("OK", [b"something"])
        self.client._imap._untagged_response.return_value = (
            "LSUB",
            sentinel.folder_data,
        )
        self.client._proc_folder_list = Mock(return_value=sentinel.folder_list)

        folders = self.client.list_sub_folders("foo", "bar")

        self.client._imap._simple_command.assert_called_once_with(
            "LSUB", b'"foo"', b'"bar"'
        )
        assert self.client._proc_folder_list.call_args == ((sentinel.folder_data,), {})
        assert folders is sentinel.folder_list

    def test_unclosed_square_bracket_in_folder_name(self):
        folders = self.client._proc_folder_list(
            [
                b'(\\HasNoChildren) "." foo.[bar',
                b'(\\HasNoChildren) "." baz',
            ]
        )
        assert folders == [
            ((b"\\HasNoChildren",), b".", "foo.[bar"),
            ((b"\\HasNoChildren",), b".", "baz"),
        ]

    def test_list_folders_NO(self):
        self.client._imap._simple_command.return_value = ("NO", [b"badness"])
        with pytest.raises(IMAPClientError):
            self.client.list_folders()

    def test_list_sub_folders_NO(self):
        self.client._imap._simple_command.return_value = ("NO", [b"badness"])
        with pytest.raises(IMAPClientError):
            self.client.list_folders()

    def test_utf7_decoding(self):
        self.client._imap._simple_command.return_value = ("OK", [b"something"])
        self.client._imap._untagged_response.return_value = (
            "LIST",
            [
                b'(\\HasNoChildren) "/" "A"',
                b'(\\HasNoChildren) "/" "Hello&AP8-world"',
            ],
        )

        folders = self.client.list_folders("foo", "bar")

        self.client._imap._simple_command.assert_called_once_with(
            "LIST", b'"foo"', b'"bar"'
        )
        assert folders == [
            ((b"\\HasNoChildren",), b"/", "A"),
            ((b"\\HasNoChildren",), b"/", "Hello\xffworld"),
        ]

    def test_folder_encode_off(self):
        self.client.folder_encode = False
        self.client._imap._simple_command.return_value = ("OK", [b"something"])
        self.client._imap._untagged_response.return_value = (
            "LIST",
            [
                b'(\\HasNoChildren) "/" "A"',
                b'(\\HasNoChildren) "/" "Hello&AP8-world"',
            ],
        )

        folders = self.client.list_folders("foo", "bar")

        self.client._imap._simple_command.assert_called_once_with(
            "LIST", '"foo"', '"bar"'
        )
        assert folders == [
            ((b"\\HasNoChildren",), b"/", b"A"),
            ((b"\\HasNoChildren",), b"/", b"Hello&AP8-world"),
        ]

    def test_simple(self):
        folders = self.client._proc_folder_list(
            [
                b'(\\HasNoChildren) "/" "A"',
                b'(\\HasNoChildren) "/" "Foo Bar"',
            ]
        )
        assert folders == [
            (
                (b"\\HasNoChildren",),
                b"/",
                "A",
            ),
            ((b"\\HasNoChildren",), b"/", "Foo Bar"),
        ]

    def test_without_quotes(self):
        folders = self.client._proc_folder_list(
            [
                b'(\\HasNoChildren) "/" A',
                b'(\\HasNoChildren) "/" B',
                b'(\\HasNoChildren) "/" C',
            ]
        )
        assert folders == [
            ((b"\\HasNoChildren",), b"/", "A"),
            ((b"\\HasNoChildren",), b"/", "B"),
            ((b"\\HasNoChildren",), b"/", "C"),
        ]

    def test_unquoted_numeric_folder_name(self):
        # Some IMAP implementations do this
        folders = self.client._proc_folder_list([b'(\\HasNoChildren) "/" 123'])
        assert folders == [((b"\\HasNoChildren",), b"/", "123")]

    def test_unquoted_numeric_folder_name_parsed_as_long(self):
        # big enough numeric values might get parsed as longs
        folder_name = str(sys.maxsize + 1)
        folders = self.client._proc_folder_list(
            [b'(\\HasNoChildren) "/" ' + folder_name.encode("ascii")]
        )
        assert folders == [((b"\\HasNoChildren",), b"/", folder_name)]

    def test_mixed(self):
        folders = self.client._proc_folder_list(
            [
                b'(\\HasNoChildren) "/" Alpha',
                b'(\\HasNoChildren) "/" "Foo Bar"',
                b'(\\HasNoChildren) "/" C',
            ]
        )
        assert folders == [
            ((b"\\HasNoChildren",), b"/", "Alpha"),
            ((b"\\HasNoChildren",), b"/", "Foo Bar"),
            ((b"\\HasNoChildren",), b"/", "C"),
        ]

    def test_funky_characters(self):
        folders = self.client._proc_folder_list(
            [
                (b'(\\NoInferiors \\UnMarked) "/" {5}', "bang\xff"),
                b"",
                b'(\\HasNoChildren \\UnMarked) "/" "INBOX"',
            ]
        )
        assert folders == [
            ((b"\\NoInferiors", b"\\UnMarked"), b"/", "bang\xff"),
            ((b"\\HasNoChildren", b"\\UnMarked"), b"/", "INBOX"),
        ]

    def test_quoted_specials(self):
        folders = self.client._proc_folder_list(
            [
                rb'(\HasNoChildren) "/" "Test \"Folder\""',
                rb'(\HasNoChildren) "/" "Left\"Right"',
                rb'(\HasNoChildren) "/" "Left\\Right"',
                rb'(\HasNoChildren) "/" "\"Left Right\""',
                rb'(\HasNoChildren) "/" "\"Left\\Right\""',
            ]
        )
        assert folders == [
            ((b"\\HasNoChildren",), b"/", 'Test "Folder"'),
            ((b"\\HasNoChildren",), b"/", 'Left"Right'),
            ((b"\\HasNoChildren",), b"/", r"Left\Right"),
            ((b"\\HasNoChildren",), b"/", r'"Left Right"'),
            ((b"\\HasNoChildren",), b"/", r'"Left\Right"'),
        ]

    def test_empty_response(self):
        assert self.client._proc_folder_list([None]) == []

    def test_blanks(self):
        folders = self.client._proc_folder_list(
            ["", None, rb'(\HasNoChildren) "/" "last"']
        )
        assert folders == [((rb"\HasNoChildren",), b"/", "last")]


class TestFindSpecialFolder:
    @pytest.fixture(autouse=True)
    def _setup_client(self, client):
        self.client = client

    def test_find_special_folder_with_special_use(self):
        self.client._cached_capabilities = (b"SPECIAL-USE",)
        self.client._imap._simple_command.return_value = ("OK", [b"something"])
        self.client._imap._untagged_response.return_value = (
            "LIST",
            [
                b'(\\HasNoChildren) "/" "INBOX"',
                b'(\\HasNoChildren \\Sent) "/" "Sent"',
            ],
        )

        folder = self.client.find_special_folder(b"\\Sent")

        assert folder == "Sent"

    def test_find_special_folder_with_special_use_single_flag(self):
        self.client._cached_capabilities = (b"SPECIAL-USE",)
        self.client._imap._simple_command.return_value = ("OK", [b"something"])
        self.client._imap._untagged_response.return_value = (
            "LIST",
            [
                b'(\\HasNoChildren) "/" "INBOX"',
                b'(\\Sent) "/" "Sent"',
            ],
        )

        folder = self.client.find_special_folder(b"\\Sent")

        assert folder == "Sent"

    def test_find_special_folder_without_special_use_nor_namespace(self):
        self.client._cached_capabilities = (b"FOO",)
        self.client._imap._simple_command.return_value = ("OK", [b"something"])
        self.client._imap._untagged_response.return_value = (
            "LIST",
            [
                b'(\\HasNoChildren) "/" "Sent Items"',
            ],
        )

        folder = self.client.find_special_folder(b"\\Sent")

        assert folder == "Sent Items"

    def test_special_folder_flags_exported_by_package(self):
        for name, flag in [
            ("ALL", rb"\All"),
            ("ARCHIVE", rb"\Archive"),
            ("DRAFTS", rb"\Drafts"),
            ("JUNK", rb"\Junk"),
            ("SENT", rb"\Sent"),
            ("TRASH", rb"\Trash"),
        ]:
            assert getattr(imapclient, name, None) == flag, name


class TestSelectFolder:
    @pytest.fixture(autouse=True)
    def _setup_client(self, client):
        self.client = client

    def test_normal(self):
        self.client._command_and_check = Mock()
        self.client._imap.untagged_responses = {
            b"exists": [b"3"],
            b"FLAGS": [rb"(\Flagged \Deleted abc [foo]/bar def)"],
            b"HIGHESTMODSEQ": [b"127110"],
            b"OK": [
                rb"[PERMANENTFLAGS (\Flagged \Deleted abc [foo]/bar def \*)] Flags permitted.",
                b"[UIDVALIDITY 631062293] UIDs valid.",
                b"[UIDNEXT 1281] Predicted next UID.",
                b"[HIGHESTMODSEQ 127110]",
            ],
            b"PERMANENTFLAGS": [rb"(\Flagged \Deleted abc [foo"],
            b"READ-WRITE": [b""],
            b"RECENT": [b"0"],
            b"UIDNEXT": [b"1281"],
            b"UIDVALIDITY": [b"631062293"],
            b"OTHER": [b"blah"],
        }

        result = self.client.select_folder(b"folder_name", sentinel.readonly)

        self.client._command_and_check.assert_called_once_with(
            "select", b'"folder_name"', sentinel.readonly
        )
        assert result == {
            b"EXISTS": 3,
            b"RECENT": 0,
            b"UIDNEXT": 1281,
            b"UIDVALIDITY": 631062293,
            b"HIGHESTMODSEQ": 127110,
            b"FLAGS": (rb"\Flagged", rb"\Deleted", b"abc", b"[foo]/bar", b"def"),
            b"PERMANENTFLAGS": (
                rb"\Flagged",
                rb"\Deleted",
                b"abc",
                b"[foo]/bar",
                b"def",
                rb"\*",
            ),
            b"READ-WRITE": True,
            b"OTHER": [b"blah"],
        }

    def test_unselect(self):
        self.client._cached_capabilities = [b"UNSELECT"]
        self.client._imap._simple_command.return_value = ("OK", ["Unselect completed."])
        # self.client._imap._untagged_response.return_value = (
        #    b'OK', [b'("name" "GImap" "vendor" "Google, Inc.")'])

        result = self.client.unselect_folder()
        assert result == "Unselect completed."
        self.client._imap._simple_command.assert_called_with("UNSELECT")

    def test_unselect_resets_state_to_auth(self):
        # A successful UNSELECT should return the connection to the
        # authenticated state (mirroring imaplib.IMAP4.unselect) so that
        # subsequent commands such as ENABLE are legal again. See #639.
        self.client._cached_capabilities = [b"UNSELECT"]
        self.client._imap.state = "SELECTED"
        self.client._imap._simple_command.return_value = ("OK", ["Unselect completed."])

        self.client.unselect_folder()

        assert self.client._imap.state == "AUTH"


class TestAppend:
    @pytest.fixture(autouse=True)
    def _setup(self, client):
        self.client = client
        self.client._cached_capabilities = (b"IMAP4REV1",)
        self.client._imap._command_complete.return_value = ("OK", [b"Good"])
        self.client._send_literal = Mock()

    def test_message_with_crlf_is_sent_as_literal(self):
        msg = b"Subject: hello\r\n\r\nMessage body\r\n"

        assert self.client.append("foobar", msg) == b"Good"

        self.client._send_literal.assert_called_once_with("tag", literal(msg), False)
        assert self.client._imap.sent == b'tag APPEND "foobar" ()\r\n'
        assert isinstance(self.client._send_literal.call_args.args[1], literal)

    def test_message_newlines_are_normalized(self):
        self.client.append("foobar", b"header\n\nfirst\rsecond\r\n")

        self.client._send_literal.assert_called_once_with(
            "tag", literal(b"header\r\n\r\nfirst\r\nsecond\r\n"), False
        )

    def test_folder_encoding_disabled(self):
        self.client.folder_encode = False
        self.client.append("foobar", "body")
        assert self.client._imap.sent == b'tag APPEND "foobar" ()\r\n'

    def test_failed_response(self):
        self.client._imap._command_complete.return_value = ("NO", [b"Denied"])
        with pytest.raises(IMAPClientError, match="append failed: Denied"):
            self.client.append("foobar", "body")

    def test_invalid_line_argument_is_rejected_even_with_literal_message(self):
        with pytest.raises(ValueError):
            self.client.append("foobar", b"body\r\n", ["FLAG\r\nNOOP"])
        assert self.client._imap.sent == b""
        self.client._send_literal.assert_not_called()

    def test_nul_in_message_is_rejected(self):
        with pytest.raises(ValueError):
            self.client.append("foobar", b"body\x00")
        assert self.client._imap.sent == b""
        self.client._send_literal.assert_not_called()

    def test_without_msg_time(self):
        self.client._raw_command = Mock(return_value=("OK", [b"Good"]))

        assert self.client.append("foobar", "hi", ["FLAG", "WAVE"], None) == b"Good"

        self.client._raw_command.assert_called_once_with(
            b"APPEND", [b'"foobar"', b"(FLAG WAVE)", literal(b"hi")], uid=False
        )

    @patch("imapclient.imapclient.datetime_to_INTERNALDATE")
    def test_with_msg_time(self, datetime_to_INTERNALDATE):
        datetime_to_INTERNALDATE.return_value = "somedate"
        self.client._raw_command = Mock(return_value=("OK", [b"Good"]))

        self.client.append(
            "foobar",
            b"bye",
            ["FLAG", "WAVE"],
            datetime(2009, 4, 5, 11, 0, 5, 0, FixedOffset(2 * 60)),
        )

        assert datetime_to_INTERNALDATE.called
        self.client._raw_command.assert_called_once_with(
            b"APPEND",
            [b'"foobar"', b"(FLAG WAVE)", b'"somedate"', literal(b"bye")],
            uid=False,
        )

    def test_multiappend(self):
        self.client._cached_capabilities = (b"MULTIAPPEND",)
        self.client._raw_command = Mock(return_value=("OK", [b"Good"]))
        self.client.multiappend("foobar", ["msg1", "msg2"])

        self.client._raw_command.assert_called_once_with(
            b"APPEND", [b'"foobar"', b"msg1", b"msg2"], uid=False
        )

    def test_multiappend_with_flags_and_internaldate(self):
        self.client._cached_capabilities = (b"MULTIAPPEND",)
        self.client._raw_command = Mock(return_value=("OK", [b"Good"]))
        self.client.multiappend(
            "foobar",
            [
                {
                    "msg": "msg1",
                    "flags": ["FLAG", "WAVE"],
                    "date": datetime(2009, 4, 5, 11, 0, 5, 0, FixedOffset(2 * 60)),
                },
                {
                    "msg": "msg2",
                    "flags": ["FLAG", "WAVE"],
                },
                {
                    "msg": "msg3",
                    "date": datetime(2009, 4, 5, 11, 0, 5, 0, FixedOffset(2 * 60)),
                },
            ],
        )

        self.client._raw_command.assert_called_once_with(
            b"APPEND",
            [
                b'"foobar"',
                b"(FLAG WAVE)",
                b'"05-Apr-2009 11:00:05 +0200"',
                literal(b"msg1"),
                b"(FLAG WAVE)",
                literal(b"msg2"),
                b'"05-Apr-2009 11:00:05 +0200"',
                literal(b"msg3"),
            ],
            uid=False,
        )

    def test_multiappend_normalises_newlines(self):
        # Like append(), bare LF/CR in messages must be sent as CRLF.
        self.client._cached_capabilities = (b"MULTIAPPEND",)
        self.client._raw_command = Mock(return_value=("OK", [b"Good"]))
        self.client.multiappend(
            "foobar",
            [b"Subject: hi\n\nbody\n", {"msg": "line1\rline2\r\n"}],
        )

        self.client._raw_command.assert_called_once_with(
            b"APPEND",
            [
                b'"foobar"',
                literal(b"Subject: hi\r\n\r\nbody\r\n"),
                literal(b"line1\r\nline2\r\n"),
            ],
            uid=False,
        )

    def test_multiappend_without_folder_encoding(self):
        # _raw_command requires bytes args; with folder_encode off the
        # normalised folder is a str and must be converted, as in append().
        self.client._cached_capabilities = (b"MULTIAPPEND",)
        self.client.folder_encode = False
        self.client._raw_command = Mock(return_value=("OK", [b"Good"]))
        self.client.multiappend("foobar", ["msg"])

        self.client._raw_command.assert_called_once_with(
            b"APPEND", [b'"foobar"', literal(b"msg")], uid=False
        )

    def test_multiappend_failed_response(self):
        self.client._cached_capabilities = (b"MULTIAPPEND",)
        self.client._raw_command = Mock(return_value=("NO", [b"Denied"]))

        with pytest.raises(IMAPClientError, match="append failed: Denied"):
            self.client.multiappend("foobar", ["msg"])


class TestAclMethods:
    @pytest.fixture(autouse=True)
    def _setup(self, client):
        self.client = client
        self.client._cached_capabilities = [b"ACL"]

    def test_getacl(self):
        self.client._imap.getacl.return_value = (
            "OK",
            [b"INBOX Fred rwipslda Sally rwip"],
        )
        acl = self.client.getacl("INBOX")
        assert list(acl) == [(b"Fred", b"rwipslda"), (b"Sally", b"rwip")]

    def test_getacl_quoted_strings(self):
        self.client._imap.getacl.return_value = (
            "OK",
            [b'INBOX "John Smith" lrswi bob "" 1001 lr 0123 r NIL r'],
        )

        assert self.client.getacl("INBOX") == [
            (b"John Smith", b"lrswi"),
            (b"bob", b""),
            (b"1001", b"lr"),
            (b"0123", b"r"),
            (b"NIL", b"r"),
        ]

    def test_getacl_literal(self):
        self.client._imap.getacl.return_value = (
            "OK",
            [(b"INBOX {10}", b"John Smith"), b" lrswi"],
        )

        assert self.client.getacl("INBOX") == [(b"John Smith", b"lrswi")]

    def test_setacl(self):
        self.client._imap.setacl.return_value = ("OK", [b"SETACL done"])

        response = self.client.setacl("folder", sentinel.who, sentinel.what)

        self.client._imap.setacl.assert_called_with(
            b'"folder"', sentinel.who, sentinel.what
        )
        assert response == b"SETACL done"

    @pytest.mark.parametrize(
        "who, sent",
        [
            (b"John Smith", b'"John Smith"'),
            ("John Smith", b'"John Smith"'),
            (b'a"b\\c', b'"a\\"b\\\\c"'),
            # Already quoted, which was needed before
            (b'"John Smith"', b'"John Smith"'),
            ('"John Smith"', '"John Smith"'),
            (b"bob", b"bob"),
            ("bob", b"bob"),
        ],
    )
    def test_setacl_quotes_who(self, who, sent):
        self.client._imap.setacl.return_value = ("OK", [b"SETACL done"])

        self.client.setacl("folder", who, "lr")

        self.client._imap.setacl.assert_called_with(b'"folder"', sent, "lr")

    def test_setacl_empty_rights(self):
        self.client._imap.setacl.return_value = ("OK", [b"SETACL done"])

        self.client.setacl("folder", sentinel.who, "")

        self.client._imap.setacl.assert_called_with(b'"folder"', sentinel.who, '""')


class TestQuota:
    @pytest.fixture(autouse=True)
    def _setup(self, client):
        self.client = client
        self.client._cached_capabilities = [b"QUOTA"]

    def test_parse_quota(self):
        assert _parse_quota([]) == []
        assert _parse_quota([b'"User quota" (STORAGE 586720 4882812)']) == [
            Quota("User quota", "STORAGE", 586720, 4882812)
        ]
        assert _parse_quota(
            [
                b'"User quota" (STORAGE 586720 4882812)',
                b'"Global quota" (MESSAGES 42 1000)',
            ]
        ) == [
            Quota("User quota", "STORAGE", 586720, 4882812),
            Quota("Global quota", "MESSAGES", 42, 1000),
        ]
        assert _parse_quota(
            [
                b'"User quota" (STORAGE 586720 4882812 MESSAGES 42 1000)',
            ]
        ) == [
            Quota("User quota", "STORAGE", 586720, 4882812),
            Quota("User quota", "MESSAGES", 42, 1000),
        ]

    def test__get_quota(self):
        self.client._command_and_check = Mock()
        self.client._command_and_check.return_value = [
            b'"User quota" (MESSAGES 42 1000)'
        ]

        quotas = self.client._get_quota("foo")

        self.client._command_and_check.assert_called_once_with("getquota", '"foo"')
        assert quotas == [Quota("User quota", "MESSAGES", 42, 1000)]

    def test_set_quota(self):
        self.client._raw_command_untagged = Mock()
        self.client._raw_command_untagged.return_value = [
            b'"User quota" (STORAGE 42 1000 MESSAGES 42 1000)'
        ]
        quotas = [
            Quota("User quota", "STORAGE", 42, 1000),
            Quota("User quota", "MESSAGES", 42, 1000),
        ]
        resp = self.client.set_quota(quotas)

        self.client._raw_command_untagged.assert_called_once_with(
            b"SETQUOTA",
            [b'"User quota"', b"(STORAGE 1000 MESSAGES 1000)"],
            uid=False,
            response_name="QUOTA",
        )
        assert resp == quotas

    def test_get_quota_root(self):
        self.client._raw_command_untagged = Mock()
        self.client._raw_command_untagged.return_value = [b'"INBOX" "User quota"']
        self.client._imap.untagged_responses = dict()

        resp = self.client.get_quota_root("INBOX")

        self.client._raw_command_untagged.assert_called_once_with(
            b"GETQUOTAROOT", b'"INBOX"', uid=False, response_name="QUOTAROOT"
        )
        expected = (MailboxQuotaRoots("INBOX", ["User quota"]), list())
        assert resp == expected

        resp = self.client.get_quota("INBOX")
        assert resp == []

    def test_get_quota_root_encodes_and_quotes_folder_name(self):
        self.client._raw_command_untagged = Mock()
        self.client._raw_command_untagged.return_value = [
            b'"Sent &- Entw&APw-rfe" "User quota"'
        ]
        self.client._imap.untagged_responses = dict()

        resp = self.client.get_quota_root("Sent & Entw\u00fcrfe")

        self.client._raw_command_untagged.assert_called_once_with(
            b"GETQUOTAROOT",
            b'"Sent &- Entw&APw-rfe"',
            uid=False,
            response_name="QUOTAROOT",
        )
        assert resp[0].mailbox == "Sent & Entw\u00fcrfe"

    def test_get_quota_root_passes_8bit_bytes_through(self):
        self.client._raw_command_untagged = Mock()
        self.client._raw_command_untagged.return_value = [b'"INBOX" "User quota"']
        self.client._imap.untagged_responses = dict()

        self.client.get_quota_root(b"Entw\xc3\xbcrfe")

        self.client._raw_command_untagged.assert_called_once_with(
            b"GETQUOTAROOT",
            b"Entw\xc3\xbcrfe",
            uid=False,
            response_name="QUOTAROOT",
        )

    def test_get_quota_root_numeric_folder_name(self):
        self.client._raw_command_untagged = Mock()
        self.client._raw_command_untagged.return_value = [b'2024 "User quota"']
        self.client._imap.untagged_responses = dict()

        resp = self.client.get_quota_root("2024")

        assert resp[0] == MailboxQuotaRoots("2024", ["User quota"])

    def test_get_quota_root_without_folder_encoding(self):
        self.client.folder_encode = False
        self.client._raw_command_untagged = Mock()
        self.client._raw_command_untagged.return_value = [b'"R&-D" "User quota"']
        self.client._imap.untagged_responses = dict()

        resp = self.client.get_quota_root("R&-D")

        self.client._raw_command_untagged.assert_called_once_with(
            b"GETQUOTAROOT", b'"R&-D"', uid=False, response_name="QUOTAROOT"
        )
        assert resp[0].mailbox == "R&-D"


class TestIdleAndNoop:
    @pytest.fixture(autouse=True)
    def _setup(self, client):
        self.client = client
        self.client._cached_capabilities = [b"IDLE"]
        self.client._imap._has_buffered_response.return_value = False

    def assert_sock_select_calls(self, sock):
        assert sock.method_calls == [
            ("settimeout", (None,), {}),
            ("setblocking", (0,), {}),
            ("setblocking", (1,), {}),
            ("settimeout", (None,), {}),
        ]

    def assert_sock_poll_calls(self, sock, polls=1):
        assert sock.method_calls == (
            [("settimeout", (None,), {}), ("setblocking", (0,), {})]
            + [("fileno", (), {})] * polls
            + [("setblocking", (1,), {}), ("settimeout", (None,), {})]
        )

    def test_idle(self):
        self.client._imap._command.return_value = sentinel.tag
        self.client._imap._get_response.return_value = None

        self.client.idle()

        self.client._imap._command.assert_called_with("IDLE")
        assert self.client._idle_tag == sentinel.tag

    @patch("imapclient.imapclient.POLL_SUPPORT", False)
    @patch("imapclient.imapclient.select.select")
    def test_idle_check_blocking(self, mock_select):
        mock_sock = Mock()
        self.client._imap.sock = self.client._imap.sslobj = mock_sock
        mock_select.return_value = ([True], [], [])
        counter = itertools.count()

        def fake_get_line():
            count = next(counter)
            if count == 0:
                return b"* 1 EXISTS"
            elif count == 1:
                return b"* 0 EXPUNGE"
            else:
                raise socket.timeout

        self.client._imap._get_line = fake_get_line

        responses = self.client.idle_check()

        mock_select.assert_called_once_with([mock_sock], [], [], 0)
        self.assert_sock_select_calls(mock_sock)
        assert [(1, b"EXISTS"), (0, b"EXPUNGE")] == responses

    @patch("imapclient.imapclient.POLL_SUPPORT", False)
    @patch("imapclient.imapclient.monotonic", side_effect=[10.0, 10.2])
    @patch("imapclient.imapclient.select.select")
    def test_idle_check_timeout(self, mock_select, mock_monotonic):
        mock_sock = Mock()
        self.client._imap.sock = self.client._imap.sslobj = mock_sock
        mock_select.return_value = ([], [], [])

        responses = self.client.idle_check(timeout=0.5)

        assert mock_select.call_count == 2
        assert mock_select.call_args_list[0].args == ([mock_sock], [], [], 0)
        args = mock_select.call_args_list[1].args
        assert args[:3] == ([mock_sock], [], [])
        assert args[3] == pytest.approx(0.3)
        self.assert_sock_select_calls(mock_sock)
        assert responses == []

    @patch("imapclient.imapclient.POLL_SUPPORT", False)
    @patch("imapclient.imapclient.select.select")
    def test_idle_check_waits_when_nothing_is_buffered(self, mock_select):
        mock_sock = Mock()
        self.client._imap.sock = self.client._imap.sslobj = mock_sock
        mock_select.side_effect = [([], [], []), ([True], [], [])]
        self.client._imap._get_line.side_effect = [b"* 1 EXISTS", socket.timeout]

        assert self.client.idle_check() == [(1, b"EXISTS")]
        assert mock_select.call_args_list[0].args == ([mock_sock], [], [], 0)
        assert mock_select.call_args_list[1].args == ([mock_sock], [], [], None)

    @patch("imapclient.imapclient.POLL_SUPPORT", False)
    @patch("imapclient.imapclient.select.select")
    def test_idle_check_does_not_wait_for_buffered_data(self, mock_select):
        mock_sock = Mock()
        self.client._imap.sock = self.client._imap.sslobj = mock_sock
        mock_select.return_value = ([], [], [])
        self.client._imap._has_buffered_response.return_value = True
        self.client._imap._get_line.side_effect = [b"* 1 EXISTS", socket.timeout]

        assert self.client.idle_check() == [(1, b"EXISTS")]
        mock_select.assert_called_once_with([mock_sock], [], [], 0)

    @patch("imapclient.imapclient.POLL_SUPPORT", False)
    @patch("imapclient.imapclient.select.select")
    def test_idle_check_with_data(self, mock_select):
        mock_sock = Mock()
        self.client._imap.sock = self.client._imap.sslobj = mock_sock
        mock_select.return_value = ([True], [], [])
        counter = itertools.count()

        def fake_get_line():
            count = next(counter)
            if count == 0:
                return b"* 99 EXISTS"
            else:
                raise socket.timeout

        self.client._imap._get_line = fake_get_line

        responses = self.client.idle_check()

        mock_select.assert_called_once_with([mock_sock], [], [], 0)
        self.assert_sock_select_calls(mock_sock)
        assert [(99, b"EXISTS")] == responses

    @patch("imapclient.imapclient.POLL_SUPPORT", True)
    @patch("imapclient.imapclient.select.poll")
    def test_idle_check_blocking_poll(self, mock_poll_module):
        mock_sock = Mock(fileno=Mock(return_value=1))
        self.client._imap.sock = self.client._imap.sslobj = mock_sock

        mock_poller = Mock(poll=Mock(return_value=[(1, POLLIN)]))
        mock_poll_module.return_value = mock_poller
        counter = itertools.count()

        def fake_get_line():
            count = next(counter)
            if count == 0:
                return b"* 1 EXISTS"
            elif count == 1:
                return b"* 0 EXPUNGE"
            else:
                raise socket.timeout

        self.client._imap._get_line = fake_get_line

        responses = self.client.idle_check()

        assert mock_poll_module.call_count == 1
        mock_poller.register.assert_called_once_with(1, POLLIN)
        mock_poller.poll.assert_called_once_with(0)
        self.assert_sock_poll_calls(mock_sock)
        assert [(1, b"EXISTS"), (0, b"EXPUNGE")] == responses

    @patch("imapclient.imapclient.POLL_SUPPORT", True)
    @patch("imapclient.imapclient.monotonic", side_effect=[10.0, 10.2])
    @patch("imapclient.imapclient.select.poll")
    def test_idle_check_timeout_poll(self, mock_poll_module, mock_monotonic):
        mock_sock = Mock(fileno=Mock(return_value=1))
        self.client._imap.sock = self.client._imap.sslobj = mock_sock

        mock_poller = Mock(poll=Mock(return_value=[]))
        mock_poll_module.return_value = mock_poller

        responses = self.client.idle_check(timeout=0.5)

        assert mock_poll_module.call_count == 2
        assert mock_poller.register.call_count == 2
        assert mock_poller.register.call_args.args == (1, POLLIN)
        assert mock_poller.poll.call_count == 2
        assert mock_poller.poll.call_args_list[0].args == (0,)
        assert mock_poller.poll.call_args_list[1].args[0] == pytest.approx(300)
        self.assert_sock_poll_calls(mock_sock, polls=2)
        assert responses == []

    @patch("imapclient.imapclient.POLL_SUPPORT", True)
    @patch("imapclient.imapclient.select.poll")
    def test_idle_check_with_data_poll(self, mock_poll_module):
        mock_sock = Mock(fileno=Mock(return_value=1))
        self.client._imap.sock = self.client._imap.sslobj = mock_sock

        mock_poller = Mock(poll=Mock(return_value=[(1, POLLIN)]))
        mock_poll_module.return_value = mock_poller
        counter = itertools.count()

        def fake_get_line():
            count = next(counter)
            if count == 0:
                return b"* 99 EXISTS"
            else:
                raise socket.timeout

        self.client._imap._get_line = fake_get_line

        responses = self.client.idle_check()

        assert mock_poll_module.call_count == 1
        mock_poller.register.assert_called_once_with(1, POLLIN)
        mock_poller.poll.assert_called_once_with(0)
        self.assert_sock_poll_calls(mock_sock)
        assert [(99, b"EXISTS")] == responses

    def test_idle_done(self):
        self.client._idle_tag = sentinel.tag

        mockSend = Mock()
        self.client._imap.send = mockSend
        mockConsume = Mock(return_value=sentinel.out)
        self.client._consume_until_tagged_response = mockConsume

        result = self.client.idle_done()

        mockSend.assert_called_with(b"DONE\r\n")
        mockConsume.assert_called_with(sentinel.tag, "IDLE")
        assert result == sentinel.out

    def test_noop(self):
        mockCommand = Mock(return_value=sentinel.tag)
        self.client._imap._command = mockCommand
        mockConsume = Mock(return_value=sentinel.out)
        self.client._consume_until_tagged_response = mockConsume

        result = self.client.noop()

        mockCommand.assert_called_with("NOOP")
        mockConsume.assert_called_with(sentinel.tag, "NOOP")
        assert result == sentinel.out

    def test_consume_until_tagged_response(self):
        client = self.client
        client._imap.tagged_commands = {sentinel.tag: None}

        counter = itertools.count()

        def fake_get_response():
            count = next(counter)
            if count == 0:
                return b"* 99 EXISTS"
            client._imap.tagged_commands[sentinel.tag] = ("OK", [b"Idle done"])

        client._imap._get_response = fake_get_response

        text, responses = client._consume_until_tagged_response(sentinel.tag, b"IDLE")
        assert client._imap.tagged_commands == {}
        assert text == b"Idle done"
        assert [(99, b"EXISTS")] == responses


class TestRawCommandRejectsControlCharacters:
    @pytest.fixture(autouse=True)
    def _setup(self, client):
        self.client = client
        self.client._imap.send = Mock()
        self.client._send_literal = Mock()
        self.client._cached_capabilities = (b"IMAP4REV1",)

    def test_crlf_in_a_line_argument_is_rejected_before_sending(self):
        criterion = b'x"\r\nX1 STORE 1:* +FLAGS (\\Deleted)\r\nX2 EXPUNGE'

        with pytest.raises(ValueError):
            self.client._raw_command(b"SEARCH", [b"HEADER", b"Message-ID", criterion])

        self.client._imap.send.assert_not_called()

    def test_crlf_via_search_criteria_is_rejected_before_sending(self):
        with pytest.raises(ValueError):
            self.client.search(["HEADER", "Message-ID", 'x"\r\nX1 NOOP'])

        self.client._imap.send.assert_not_called()

    def test_nul_is_rejected_even_inside_a_literal(self):
        with pytest.raises(ValueError):
            self.client._raw_command(b"SEARCH", [b"TEXT", literal(b"a\x00b")])

        self.client._imap.send.assert_not_called()
        self.client._send_literal.assert_not_called()

    def test_crlf_inside_a_literal_is_allowed(self):
        self.client._raw_command(b"SEARCH", [b"TEXT", literal(b"line one\r\nline two")])

        self.client._send_literal.assert_called_once()

    def test_crlf_in_8bit_argument_is_sent_as_literal(self):
        self.client._raw_command(b"SEARCH", [b"TEXT", b"\xff\r\nvalue"])

        self.client._send_literal.assert_called_once()
        assert self.client._send_literal.call_args.args[1] == b"\xff\r\nvalue"

    @pytest.mark.parametrize("value", [42, None, "text", bytearray(b"text")])
    def test_non_bytes_rejected_before_sending_literal(self, value):
        with pytest.raises(ValueError, match="must be passed as bytes"):
            self.client._raw_command(b"SEARCH", [literal(b"body"), value])
        self.client._imap.send.assert_not_called()
        self.client._send_literal.assert_not_called()


class TestWireLineArguments:
    @pytest.fixture(autouse=True)
    def _setup_client(self, client):
        self.client = client

    def test_8bit_crlf_rejected_by_imaplib_command(self):
        self.client._cached_capabilities = [b"ACL"]
        for who in ("é\r\nNOOP", b"\xff\r\nNOOP", literal(b"\r\nNOOP")):
            with pytest.raises(ValueError):
                self.client.setacl("INBOX", who, "r")
            self.client._imap.setacl.assert_not_called()

    def test_8bit_crlf_rejected_by_list_and_fetch(self):
        self.client.folder_encode = False
        with pytest.raises(ValueError):
            self.client.list_folders(pattern="é\r\nNOOP")
        self.client._imap._simple_command.assert_not_called()

        with pytest.raises(ValueError):
            self.client.fetch([1], ["é\r\nNOOP"])
        self.client._imap._command.assert_not_called()

    def test_8bit_crlf_rejected_by_id(self):
        self.client._cached_capabilities = [b"ID"]
        with pytest.raises(ValueError):
            self.client.id_({"name": "é\r\nNOOP"})
        self.client._imap._simple_command.assert_not_called()


class TestDebugLogging:
    @pytest.fixture(autouse=True)
    def _setup_client(self, client):
        self.client = client

    def test_IMAP_is_patched(self):
        # Remove all logging handlers so that the order of tests does not
        # prevent basicConfig from being executed
        for handler in logging.root.handlers[:]:
            logging.root.removeHandler(handler)
        log_stream = io.StringIO()
        logging.basicConfig(stream=log_stream, level=logging.DEBUG)

        self.client._imap._mesg("two")
        assert "DEBUG:imapclient.imaplib:two" in log_stream.getvalue()

    def test_redacted_password(self):
        logger_mock = Mock()
        logger_mock.manager.disable = logging.DEBUG
        logger_mock.getEffectiveLevel.return_value = logging.DEBUG

        adapter = IMAPlibLoggerAdapter(logger_mock, dict())
        adapter.info("""> b'ICHH1 LOGIN foo@bar.org "secret"'""")
        if sys.version_info >= (3, 6, 4):
            # LoggerAdapter in Python 3.6.4+ calls logger.log()
            logger_mock.log.assert_called_once_with(
                logging.INFO, "> b'ICHH1 LOGIN **REDACTED**", extra={}
            )
        else:
            # LoggerAdapter in Python 3.4 to 3.6 calls logger._log()
            logger_mock._log.assert_called_once_with(
                logging.INFO, "> b'ICHH1 LOGIN **REDACTED**", (), extra={}
            )


class TestTimeNormalisation:
    @pytest.fixture(autouse=True)
    def _setup_client(self, client):
        self.client = client

    @patch("imapclient.imapclient.parse_fetch_response")
    def test_pass_through(self, parse_fetch_response):
        self.client._imap._command_complete.return_value = ("OK", sentinel.data)
        self.client._imap._untagged_response.return_value = ("OK", sentinel.fetch_data)
        self.client.use_uid = sentinel.use_uid

        def check(expected):
            self.client.fetch(22, ["SOMETHING"])
            parse_fetch_response.assert_called_with(
                sentinel.fetch_data,
                expected,
                sentinel.use_uid,
                skip_missing_uid=sentinel.use_uid,
            )

        self.client.normalise_times = True
        check(True)

        self.client.normalise_times = False
        check(False)


class TestFetch:
    @pytest.fixture(autouse=True)
    def _setup(self, client):
        self.client = client

    def fetch(self, messages, responses):
        self.client._imap._command_complete.return_value = ("OK", [b"Success"])
        self.client._imap._untagged_response.return_value = ("OK", responses)
        return self.client.fetch(messages, ["FLAGS"])

    def test_sequence_set_drops_unsolicited(self):
        out = self.fetch(
            "2:4",
            [b"1 (UID 3 FLAGS (foo))", b"5 (UID 9 FLAGS (bar))"],
        )
        assert out == {3: {b"SEQ": 1, b"FLAGS": (b"foo",)}}

    def test_generator_of_ids(self):
        out = self.fetch(
            (i for i in [3, 9]),
            [b"1 (UID 3 FLAGS (foo))", b"5 (UID 9 FLAGS (bar))"],
        )
        assert out == {
            3: {b"SEQ": 1, b"FLAGS": (b"foo",)},
            9: {b"SEQ": 5, b"FLAGS": (b"bar",)},
        }
        assert self.client._imap._command.call_args[0][2] == b"3,9"

    def test_empty_generator_of_ids(self):
        assert self.client.fetch((i for i in []), ["FLAGS"]) == {}
        self.client._imap._command.assert_not_called()

    def test_star_is_highest_id_in_response(self):
        out = self.fetch(
            "2:*",
            [b"1 (UID 5 FLAGS (foo))", b"2 (UID 1 FLAGS (bar))"],
        )
        assert out == {5: {b"SEQ": 1, b"FLAGS": (b"foo",)}}

    def test_star_range_beyond_highest_id(self):
        # RFC 3501: 559:* includes the highest UID even when it is below 559
        out = self.fetch(
            "559:*",
            [b"9 (UID 120 FLAGS (foo))", b"3 (UID 40 FLAGS (bar))"],
        )
        assert out == {120: {b"SEQ": 9, b"FLAGS": (b"foo",)}}

    def test_drops_responses_without_uid(self):
        out = self.fetch(
            [39],
            [b"7 (UID 39 FLAGS (foo))", b"39 (FLAGS (bar))"],
        )
        assert out == {39: {b"SEQ": 7, b"FLAGS": (b"foo",)}}

    def test_keeps_responses_without_uid_when_not_using_uids(self):
        self.client.use_uid = False
        out = self.fetch("1:2", [b"1 (FLAGS (foo))", b"5 (FLAGS (bar))"])
        assert out == {1: {b"SEQ": 1, b"FLAGS": (b"foo",)}}

    def test_no_responses(self):
        assert self.fetch("2:*", [None]) == {}


class TestNamespace:
    @pytest.fixture(autouse=True)
    def _setup(self, client):
        self.client = client
        self.client._cached_capabilities = [b"NAMESPACE"]

    def set_return(self, value):
        self.client._imap.namespace.return_value = ("OK", [value])

    def test_simple(self):
        self.set_return(b'(("FOO." "/")) NIL NIL')
        assert self.client.namespace() == ((("FOO.", "/"),), None, None)

    def test_folder_decoding(self):
        self.set_return(b'(("&AP8-." "/")) NIL NIL')
        assert self.client.namespace() == ((("\xff.", "/"),), None, None)

    def test_without_folder_decoding(self):
        self.set_return(b'(("&AP8-." "/")) NIL NIL')
        self.client.folder_encode = False
        assert self.client.namespace() == (((b"&AP8-.", "/"),), None, None)

    def test_other_only(self):
        self.set_return(b'NIL NIL (("" "."))')
        assert self.client.namespace() == (None, None, (("", "."),))

    def test_complex(self):
        self.set_return(
            b'(("" "/")) '
            b'(("~" "/")) '
            b'(("#shared/" "/") ("#public/" "/")("#ftp/" "/")("#news." "."))'
        )
        assert self.client.namespace() == (
            (("", "/"),),
            (("~", "/"),),
            (("#shared/", "/"), ("#public/", "/"), ("#ftp/", "/"), ("#news.", ".")),
        )


class TestCapabilities:
    @pytest.fixture(autouse=True)
    def _setup_client(self, client):
        self.client = client

    def test_preauth(self):
        self.client._imap.capabilities = ("FOO", "BAR")
        self.client._imap.untagged_responses = {}

        assert self.client.capabilities() == (b"FOO", b"BAR")

    def test_server_returned_capability_after_auth(self):
        self.client._imap.capabilities = (b"FOO",)
        self.client._imap.untagged_responses = {"CAPABILITY": [b"FOO MORE"]}

        assert self.client._cached_capabilities is None
        assert self.client.capabilities() == (b"FOO", b"MORE")
        assert self.client._cached_capabilities == (b"FOO", b"MORE")
        assert self.client._imap.untagged_responses == {}

    def test_caching(self):
        self.client._imap.capabilities = ("FOO",)
        self.client._imap.untagged_responses = {}
        self.client._cached_capabilities = (b"FOO", b"MORE")

        assert self.client.capabilities() == (b"FOO", b"MORE")

    def test_post_auth_request(self):
        self.client._imap.capabilities = ("FOO",)
        self.client._imap.untagged_responses = {}
        self.client._imap.state = "SELECTED"
        self.client._imap.capability.return_value = ("OK", [b"FOO BAR"])

        assert self.client.capabilities() == (b"FOO", b"BAR")
        assert self.client._cached_capabilities == (b"FOO", b"BAR")

    def test_with_starttls(self):
        # Initial connection
        self.client._imap.capabilities = ("FOO",)
        self.client._imap.untagged_responses = {}
        self.client._imap.state = "NONAUTH"
        assert self.client.capabilities() == (b"FOO",)

        # Now do STARTTLS; capabilities change and should be reported.
        self.client._starttls_done = True
        self.client._imap.capability.return_value = ("OK", [b"FOO BAR"])
        assert self.client.capabilities() == (b"FOO", b"BAR")

        # Login done; capabilities change again.
        self.client._imap.state = "AUTH"
        self.client._imap.capability.return_value = ("OK", [b"FOO BAR QUX"])
        assert self.client.capabilities() == (b"FOO", b"BAR", b"QUX")

    def test_has_capability(self):
        self.client._cached_capabilities = (b"FOO", b"MORE")

        assert self.client.has_capability(b"FOO")
        assert self.client.has_capability(b"foo")
        assert not self.client.has_capability(b"BAR")

        assert self.client.has_capability("FOO")
        assert self.client.has_capability("foo")
        assert not self.client.has_capability("BAR")

    def test_decorator(self):
        class Foo(object):
            def has_capability(self, capability):
                if capability == "TRUE":
                    return True
                return False

            @require_capability("TRUE")
            def yes(self):
                return True

            @require_capability("FALSE")
            def no(self):
                return False

        foo = Foo()
        assert foo.yes()
        with pytest.raises(CapabilityError):
            foo.no()


class TestId:
    @pytest.fixture(autouse=True)
    def _setup(self, client):
        self.client = client
        self.client._cached_capabilities = [b"ID"]

    def test_id(self):
        self.client._imap._simple_command.return_value = ("OK", [b"Success"])
        self.client._imap._untagged_response.return_value = (
            b"OK",
            [b'("name" "GImap" "vendor" "Google, Inc.")'],
        )

        id_response = self.client.id_({"name": "IMAPClient"})
        self.client._imap._simple_command.assert_called_with(
            "ID", '("name" "IMAPClient")'
        )

        assert id_response == (
            (
                b"name",
                b"GImap",
                b"vendor",
                b"Google, Inc.",
            ),
        )

    def test_no_support(self):
        self.client._cached_capabilities = (b"IMAP4rev1",)
        with pytest.raises(CapabilityError):
            self.client.id_()

    def test_invalid_parameters(self):
        with pytest.raises(TypeError):
            self.client.id_("bananarama")


class TestRawCommand:
    @pytest.fixture(autouse=True)
    def _setup(self, client):
        self.client = client
        self.client._imap._get_response.return_value = None
        self.client._imap._command_complete.return_value = ("OK", ["done"])
        self.client._cached_capabilities = ()

    def check(self, command, args, expected):
        typ, data = self.client._raw_command(command, args)
        assert typ == "OK"
        assert data == ["done"]
        assert self.client._imap.sent == expected

    def test_plain(self):
        self.check(
            b"search",
            [b"ALL"],
            b"tag UID SEARCH ALL\r\n",
        )

    def test_not_uid(self):
        self.client.use_uid = False
        self.check(
            b"search",
            [b"ALL"],
            b"tag SEARCH ALL\r\n",
        )

    def test_literal_at_end(self):
        self.check(
            b"search",
            [b"TEXT", b"\xfe\xff"],
            b"tag UID SEARCH TEXT {2}\r\n" b"\xfe\xff\r\n",
        )

    def test_embedded_literal(self):
        self.check(
            b"search",
            [b"TEXT", b"\xfe\xff", b"DELETED"],
            b"tag UID SEARCH TEXT {2}\r\n" b"\xfe\xff DELETED\r\n",
        )

    def test_multiple_literals(self):
        self.check(
            b"search",
            [b"TEXT", b"\xfe\xff", b"TEXT", b"\xcc"],
            b"tag UID SEARCH TEXT {2}\r\n" b"\xfe\xff TEXT {1}\r\n" b"\xcc\r\n",
        )

    def test_literal_plus(self):
        self.client._cached_capabilities = (b"LITERAL+",)

        typ, data = self.client._raw_command(
            b"APPEND", [b"\xff", literal(b"hello")], uid=False
        )
        assert typ == "OK"
        assert data == ["done"]
        assert (
            self.client._imap.sent == b"tag APPEND {1+}\r\n"
            b"\xff  {5+}\r\n"
            b"hello\r\n"
        )

    def test_literal_plus_multiple_literals(self):
        self.client._cached_capabilities = (b"LITERAL+",)

        typ, data = self.client._raw_command(
            b"APPEND",
            [b"\xff", literal(b"hello"), b"TEXT", literal(b"test")],
            uid=False,
        )
        assert typ == "OK"
        assert data == ["done"]
        assert (
            self.client._imap.sent == b"tag APPEND {1+}\r\n"
            b"\xff  {5+}\r\n"
            b"hello"
            b" TEXT {4+}\r\n"
            b"test\r\n"
        )

    def test_complex(self):
        self.check(
            b"search",
            [b"FLAGGED", b"TEXT", b"\xfe\xff", b"TEXT", b"\xcc", b"TEXT", b"foo"],
            b"tag UID SEARCH FLAGGED TEXT {2}\r\n"
            b"\xfe\xff TEXT {1}\r\n"
            b"\xcc TEXT foo\r\n",
        )

    def test_invalid_input_type(self):
        with pytest.raises(ValueError):
            self.client._raw_command("foo", [])
        with pytest.raises(ValueError):
            self.client._raw_command("foo", ["foo"])

    def test_failed_continuation_wait(self):
        self.client._imap._get_response.return_value = b"blah"
        self.client._imap.tagged_commands["tag"] = ("NO", ["go away"])

        expected_error = r"unexpected response while waiting for continuation response: \(u?'NO', \[u?'go away'\]\)"
        with pytest.raises(IMAPClient.AbortError, match=expected_error):
            self.client._raw_command(b"FOO", [b"\xff"])


class TestExpunge:
    @pytest.fixture(autouse=True)
    def _setup_client(self, client):
        self.client = client

    def test_expunge(self):
        mockCommand = Mock(return_value=sentinel.tag)
        mockConsume = Mock(return_value=sentinel.out)
        self.client._imap._command = mockCommand
        self.client._consume_until_tagged_response = mockConsume
        result = self.client.expunge()
        mockCommand.assert_called_with("EXPUNGE")
        mockConsume.assert_called_with(sentinel.tag, "EXPUNGE")
        assert sentinel.out == result

    def test_id_expunge(self):
        self.client._imap.uid.return_value = ("OK", [None])
        assert [None] == self.client.expunge(["4", "5", "6"])


class TestShutdown:
    @pytest.fixture(autouse=True)
    def _setup_client(self, client):
        self.client = client

    def test_shutdown(self):
        self.client.shutdown()
        self.client._imap.shutdown.assert_called_once_with()


class TestContextManager:
    @pytest.fixture(autouse=True)
    def _setup_client(self, client):
        self.client = client

    def test_context_manager(self):
        with self.client as client:
            assert isinstance(client, IMAPClient)

        self.client._imap.logout.assert_called_once_with()

    @patch("imapclient.imapclient.logger")
    def test_context_manager_fail_closing(self, mock_logger):
        self.client._imap.logout.side_effect = RuntimeError("Error logout")
        self.client._imap.shutdown.side_effect = RuntimeError("Error shutdown")

        with self.client as client:
            assert isinstance(client, IMAPClient)

        self.client._imap.logout.assert_called_once_with()
        self.client._imap.shutdown.assert_called_once_with()
        mock_logger.info.assert_called_once_with(
            "Could not close the connection cleanly: %s",
            self.client._imap.shutdown.side_effect,
        )

    def test_exception_inside_context_manager(self):
        with pytest.raises(ValueError):
            with self.client as _:
                raise ValueError("Error raised inside the context manager")


class TestProtocolError:
    @pytest.fixture(autouse=True)
    def _setup_client(self, client):
        self.client = client

    def test_tagged_response_with_parse_error(self):
        client = self.client
        client._imap.tagged_commands = {sentinel.tag: None}
        client._imap._get_response = lambda: b"NOT-A-STAR 99 EXISTS"

        with pytest.raises(ProtocolError):
            client._consume_until_tagged_response(sentinel.tag, b"IDLE")


class TestSocket:
    @pytest.fixture(autouse=True)
    def _setup_client(self, client):
        self.client = client

    def test_issues_warning_for_deprecating_sock_property(self):
        mock_sock = Mock()
        self.client._imap.sock = self.client._imap.sslobj = mock_sock
        with warnings.catch_warnings(record=True) as warnings_caught:
            warnings.simplefilter("always", DeprecationWarning)
            assert self.client._sock == self.client.socket()
            assert len(warnings_caught) == 1
