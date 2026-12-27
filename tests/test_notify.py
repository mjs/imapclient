# Copyright (c) 2025, Menno Smits
# Released subject to the New BSD License
# Please see http://en.wikipedia.org/wiki/BSD_licenses

import imaplib
from unittest.mock import Mock, sentinel

import pytest

from imapclient.exceptions import CapabilityError, IMAPClientError


@pytest.fixture
def client(client):
    client._cached_capabilities = [b"NOTIFY"]
    return client


def test_command_registered():
    assert imaplib.Commands["NOTIFY"] == ("AUTH", "SELECTED")


def test_success(client):
    client._idle_tag = sentinel.existing_idle_tag
    client._imap._command.return_value = sentinel.tag
    client._consume_until_tagged_response = Mock(return_value=sentinel.out)

    args = (
        "set (selected-delayed (MessageNew MessageExpunge FlagChange))",
        "(personal (MessageNew MessageExpunge FlagChange MailboxName SubscriptionChange))",
    )
    result = client.notify(*args)

    client._imap._command.assert_called_once_with("NOTIFY", *args)
    client._consume_until_tagged_response.assert_called_once_with(
        sentinel.tag, "NOTIFY"
    )
    assert result == sentinel.out
    assert client._idle_tag == sentinel.existing_idle_tag


def test_short_ok_response(client):
    client._imap._command.return_value = sentinel.tag
    client._imap.tagged_commands = {sentinel.tag: ("OK", [b""])}
    client._imap._get_response.return_value = b"TAG1 OK"

    result = client.notify("set none")

    assert result == (b"", [])


def test_non_ok_response(client):
    client._imap._command.return_value = sentinel.tag
    client._imap.tagged_commands = {sentinel.tag: ("NO", [b"NOTIFY failed"])}
    client._imap._get_response.return_value = b"TAG1 NO NOTIFY failed"

    with pytest.raises(IMAPClientError, match="NOTIFY failed"):
        client.notify("set none")


def test_no_notify_capability(client):
    client._cached_capabilities = [b"IDLE"]

    with pytest.raises(CapabilityError):
        client.notify("set none")
