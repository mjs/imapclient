# When developing programs using IMAPClient it is sometimes useful to have an
# interactive shell connected to an IMAP server.

import code
from getpass import getpass

from imapclient import IMAPClient

host = input("Host: ")
username = input("Username: ")
password = getpass("Password: ")

with IMAPClient(host) as c:
    c.login(username, password)
    code.interact(banner='IMAPClient instance is "c"', local={"c": c})
