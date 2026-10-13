"""Per-request helpers shared by the API modules."""
from flask import current_app

from api.errors import abort


def request_actor():
    # Hook for #12 (auth): return the signed-in user. The API never trusts a client-sent actor.
    return None


def database():
    return current_app.config["DATABASE"]


def not_found(kind, entity_id):
    abort(404, f"{kind} {entity_id} not found.")
