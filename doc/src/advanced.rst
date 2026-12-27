Advanced Usage
--------------
This document covers some more advanced features and tips for handling
specific usages.

Cleaning Up Connections
~~~~~~~~~~~~~~~~~~~~~~~

To communicate with the server, IMAPClient establishes a TCP connection. It is
important for long-lived processes to always close connections at some
point to avoid leaking memory and file descriptors. This is usually done with
the ``logout`` method::

  import imapclient

  c = imapclient.IMAPClient(host="imap.foo.org")
  c.login("bar@foo.org", "passwd")
  c.select_folder("INBOX")
  c.logout()

However if an error is raised when selecting the folder, the connection may be
left open.

IMAPClient may be used as a context manager that automatically closes
connections when they are not needed any more::

  import imapclient

  with imapclient.IMAPClient(host="imap.foo.org") as c:
      c.login("bar@foo.org", "passwd")
      c.select_folder("INBOX")

Watching a Mailbox Using IDLE
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~
The IDLE extension allows an IMAP server to notify a client when something
changes in a mailbox. It can be used as an alternative to polling to receive
new messages.

The concept is simple: the client connects to the server, selects a mailbox and
enters the IDLE mode. At this point the server sends notifications whenever
something happens in the selected mailbox until the client ends the IDLE mode
by issuing a ``DONE`` command. This is explained in :rfc:`2177`.

.. literalinclude:: ../../examples/idle_example.py

Note that IMAPClient does not handle low-level socket errors that can happen
when maintaining long-lived TCP connections. Users are advised to renew the
IDLE command every 10 minutes to avoid the connection from being abruptly
closed.

Interactive Sessions
~~~~~~~~~~~~~~~~~~~~
When developing programs using IMAPClient it is sometimes useful to have an
interactive shell connected to an IMAP server. Here is a simple script that
connects, logs in, and starts an interactive Python session with the client
available as ``c``::

    import code
    from getpass import getpass

    from imapclient import IMAPClient

    host = input("Host: ")
    username = input("Username: ")
    password = getpass("Password: ")

    with IMAPClient(host) as c:
        c.login(username, password)
        code.interact(banner='IMAPClient instance is "c"', local={"c": c})

If you prefer IPython, replace the ``code.interact(...)`` line with
``IPython.embed()``.
