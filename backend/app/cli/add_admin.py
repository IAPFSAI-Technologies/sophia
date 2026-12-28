"""Create the first administrator on a real server:  python -m app.add_admin USERNAME "Full Name" """
import getpass
import sys

from app.db.db import User, audit, session
from app.core.security import hash_password

if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit(__doc__)
    password = getpass.getpass("Password (12 characters or more): ")
    if len(password) < 12:
        raise SystemExit("The password is too short")
    with session() as s:
        s.add(User(username=sys.argv[1].lower(), name=sys.argv[2], role="administrator", wards=[], password_hash=hash_password(password)))
        audit(s, "setup", "user_added", f"user:{sys.argv[1].lower()}", role="administrator")
    print("Done. Sign in and add the other users under Settings.")
