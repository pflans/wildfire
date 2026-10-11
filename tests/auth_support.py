"""Helpers for tests that need a signed-in user (issue #12).

TESTING does not bypass auth, so fixtures that build clients sign in as a user instead.
Real password hashing (scrypt) is slow, so users made here share one precomputed hash.
"""
import functools

import auth
import db

PASSWORD = "correct horse battery staple"


@functools.lru_cache(maxsize=1)
def password_hash():
    return auth.hash_password(PASSWORD)


def make_user(app, username="tester", role="editor", password=None):
    """The users row for `username`, created in the app's database if it does not exist yet."""
    path = app.config["DATABASE"]
    user = db.get_user_by_username(path, username)
    if user is None:
        hashed = password_hash() if password is None else auth.hash_password(password)
        db.create_user(path, username, hashed, role)
        user = db.get_user_by_username(path, username)
    elif user["role"] != role:
        db.set_user_role(path, username, role)
        user = db.get_user_by_username(path, username)
    return user


def sign_in(client, user):
    """Give `client` a session for `user` without going through the login endpoint."""
    with client.session_transaction() as session:
        session["uid"] = user["id"]
        session["epoch"] = user["session_epoch"]
        session.permanent = True


def signed_in_client(app, role="editor", username="tester"):
    client = app.test_client()
    sign_in(client, make_user(app, username, role))
    return client
