# Copyright (c) 2026, Menno Smits
# Released subject to the New BSD License
# Please see http://en.wikipedia.org/wiki/BSD_licenses

import ssl
from unittest import mock

import imapclient
from imapclient.config import ClientConfig, create_client_from_config


def create_client(conf, login=False):
    fake_client = mock.MagicMock()
    with mock.patch.object(
        imapclient, "IMAPClient", return_value=fake_client
    ) as client_class:
        create_client_from_config(conf, login=login)
    return client_class, fake_client


def test_ssl_defaults_verify_and_check_hostname():
    client_class, _ = create_client(ClientConfig(host="imap.example.com"))
    context = client_class.call_args.kwargs["ssl_context"]
    assert context.verify_mode == ssl.CERT_REQUIRED
    assert context.check_hostname is True


def test_ssl_verify_cert_false_without_disabling_hostname_check():
    # Disabling certificate verification on its own must not raise
    # "Cannot set verify_mode to CERT_NONE when check_hostname is
    # enabled"; hostname checking cannot be done without verification.
    client_class, _ = create_client(
        ClientConfig(host="imap.example.com", ssl_verify_cert=False)
    )
    context = client_class.call_args.kwargs["ssl_context"]
    assert context.verify_mode == ssl.CERT_NONE
    assert context.check_hostname is False


def test_ssl_check_hostname_false_still_verifies():
    client_class, _ = create_client(
        ClientConfig(host="imap.example.com", ssl_check_hostname=False)
    )
    context = client_class.call_args.kwargs["ssl_context"]
    assert context.verify_mode == ssl.CERT_REQUIRED
    assert context.check_hostname is False


def test_starttls_uses_config_tls_settings():
    _, fake_client = create_client(
        ClientConfig(
            host="imap.example.com",
            ssl=False,
            starttls=True,
            ssl_verify_cert=False,
            username="user",
            password="secret",
        ),
        login=True,
    )
    context = fake_client.starttls.call_args.args[0]
    assert context.verify_mode == ssl.CERT_NONE
    assert context.check_hostname is False
