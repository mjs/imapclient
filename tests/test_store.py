# -*- coding: utf-8 -*-
# Copyright (c) 2016, Menno Smits
# Released subject to the New BSD License
# Please see http://en.wikipedia.org/wiki/BSD_licenses

from unittest.mock import Mock, patch, sentinel

import pytest

from imapclient.imapclient import ANSWERED, DELETED, DRAFT, FLAGGED, RECENT, SEEN


class TestFlagsConsts:
    def test_flags_are_bytes(self):
        for flag in DELETED, SEEN, ANSWERED, FLAGGED, DRAFT, RECENT:
            if not isinstance(flag, bytes):
                pytest.fail("%r flag is not bytes" % flag)


class TestFlags:
    @pytest.fixture(autouse=True)
    def _setup(self, client):
        self.client = client
        self.client._command_and_check = Mock()

    def test_get(self):
        with patch.object(
            self.client,
            "fetch",
            autospec=True,
            return_value={123: {b"FLAGS": [b"foo", b"bar"]}, 444: {b"FLAGS": [b"foo"]}},
        ):
            out = self.client.get_flags(sentinel.messages)
            self.client.fetch.assert_called_with(sentinel.messages, ["FLAGS"])
            assert out == {123: [b"foo", b"bar"], 444: [b"foo"]}

    def test_get_skips_missing_field(self):
        with patch.object(
            self.client,
            "fetch",
            autospec=True,
            return_value={123: {b"FLAGS": [b"foo"]}, 444: {b"SEQ": 3}},
        ):
            out = self.client.get_flags(sentinel.messages)
            assert out == {123: [b"foo"]}

    def test_set(self):
        self._check(self.client.set_flags, b"FLAGS")

    def test_add(self):
        self._check(self.client.add_flags, b"+FLAGS")

    def test_remove(self):
        self._check(self.client.remove_flags, b"-FLAGS")

    def _check(self, meth, expected_command):
        self._check_once(meth, expected_command)
        self._check_once(meth, expected_command, silent=True)
        self._check_once(meth, expected_command, unsolicited_noise=True)
        self._check_once(meth, expected_command, unsolicited_noise=True, silent=True)

    def _check_once(
        self, meth, expected_command, unsolicited_noise=False, silent=False
    ):
        if silent:
            expected_command += b".SILENT"

        noise = [b"46 (UID 148606 FLAGS (\\Seen))"] if unsolicited_noise else []

        cc = self.client._command_and_check
        cc.return_value = (
            [
                b"11 (FLAGS (blah foo) UID 1)",
                b"11 (UID 1 OTHER (dont))",
                b"22 (FLAGS (foo) UID 2)",
            ]
            + noise
            + [b"22 (UID 2 OTHER (care))"]
        )
        resp = meth([1, 2], "foo", silent=silent)
        cc.assert_called_once_with("store", b"1,2", expected_command, "(foo)", uid=True)
        if silent:
            assert resp is None
        else:
            assert resp == {
                1: (b"blah", b"foo"),
                2: (b"foo",),
            }

        cc.reset_mock()

    def test_keyed_by_sequence_when_not_using_uids(self):
        self.client.use_uid = False
        cc = self.client._command_and_check
        cc.return_value = [
            b"11 (FLAGS (foo) UID 1)",
            b"22 (FLAGS (bar) UID 2)",
        ]
        resp = self.client.add_flags([11, 22], "foo")
        assert resp == {11: (b"foo",), 22: (b"bar",)}

    def test_unsolicited_uid_not_merged_when_not_using_uids(self):
        # The UID of the unsolicited response matches a requested sequence
        # number, but it is for a different message.
        self.client.use_uid = False
        cc = self.client._command_and_check
        cc.return_value = [
            b"1 (FLAGS (foo))",
            b"2 (FLAGS (foo))",
            b"46 (UID 2 FLAGS (\\Seen))",
        ]
        resp = self.client.add_flags([1, 2], "foo")
        assert resp == {1: (b"foo",), 2: (b"foo",)}

    def test_sequence_set_drops_unsolicited(self):
        cc = self.client._command_and_check
        cc.return_value = [
            b"11 (FLAGS (foo) UID 1)",
            b"46 (UID 148606 FLAGS (\\Seen))",
            b"22 (FLAGS (foo) UID 2)",
        ]
        resp = self.client.add_flags("1:2", "foo")
        cc.assert_called_once_with("store", b"1:2", b"+FLAGS", "(foo)", uid=True)
        assert resp == {1: (b"foo",), 2: (b"foo",)}

    def test_generator_of_ids(self):
        cc = self.client._command_and_check
        cc.return_value = [b"11 (FLAGS (foo) UID 1)", b"22 (FLAGS (foo) UID 2)"]
        resp = self.client.add_flags((i for i in [1, 2]), "foo")
        cc.assert_called_once_with("store", b"1,2", b"+FLAGS", "(foo)", uid=True)
        assert resp == {1: (b"foo",), 2: (b"foo",)}


class TestGmailLabels:
    @pytest.fixture(autouse=True)
    def _setup(self, client):
        self.client = client
        self.client._command_and_check = Mock()

    def test_get(self):
        with patch.object(
            self.client,
            "fetch",
            autospec=True,
            return_value={
                123: {b"X-GM-LABELS": [b"foo", b"&AUE-abel"]},
                444: {b"X-GM-LABELS": [b"foo"]},
            },
        ):
            out = self.client.get_gmail_labels(sentinel.messages)
            self.client.fetch.assert_called_with(sentinel.messages, [b"X-GM-LABELS"])
            assert out == {123: ["foo", "Łabel"], 444: ["foo"]}

    def test_numeric_label(self):
        self.client._command_and_check.return_value = [
            b'11 (X-GM-LABELS (2024 "work") UID 1)'
        ]
        resp = self.client.add_gmail_labels([1], "work")
        assert resp == {1: ["2024", "work"]}

    def test_set(self):
        self._check(self.client.set_gmail_labels, b"X-GM-LABELS")

    def test_add(self):
        self._check(self.client.add_gmail_labels, b"+X-GM-LABELS")

    def test_remove(self):
        self._check(self.client.remove_gmail_labels, b"-X-GM-LABELS")

    def _check(self, meth, expected_command):
        self._check_once(meth, expected_command)
        self._check_once(meth, expected_command, silent=True)
        self._check_once(meth, expected_command, unsolicited_noise=True)
        self._check_once(meth, expected_command, unsolicited_noise=True, silent=True)

    def _check_once(
        self, meth, expected_command, unsolicited_noise=False, silent=False
    ):
        if silent:
            expected_command += b".SILENT"

        noise = [b"46 (UID 148606 FLAGS (\\Seen))"] if unsolicited_noise else []

        cc = self.client._command_and_check
        cc.return_value = (
            [
                b'11 (X-GM-LABELS (&AUE-abel "f\\"o\\"o") UID 1)',
                b'22 (X-GM-LABELS ("f\\"o\\"o") UID 2)',
                b"11 (UID 1 FLAGS (dont))",
            ]
            + noise
            + [b"22 (UID 2 FLAGS (care))"]
        )
        resp = meth([1, 2], 'f"o"o', silent=silent)
        cc.assert_called_once_with(
            "store", b"1,2", expected_command, '("f\\"o\\"o")', uid=True
        )
        if silent:
            assert resp is None
        else:
            assert resp == {
                1: ["Łabel", 'f"o"o'],
                2: [
                    'f"o"o',
                ],
            }

        cc.reset_mock()
