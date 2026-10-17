import os

import marshmallow as ma

from api.blueprint import Blueprint

blp = Blueprint("info", __name__, url_prefix="/api/v1/info", description="Deployment info")


class InfoSchema(ma.Schema):
    commit = ma.fields.String(required=True, allow_none=True,
                              metadata={"description": "Deployed commit SHA (GIT_SHA), or null when unset"})
    deployed_at = ma.fields.String(required=True, allow_none=True,
                                   metadata={"description": "Deploy time (DEPLOY_TIME), or null when unset"})


@blp.route("")
@blp.doc(operationId="getInfo")
@blp.response(200, InfoSchema)
def info():
    """The JSON form of /info."""
    return {"commit": os.environ.get("GIT_SHA") or None, "deployed_at": os.environ.get("DEPLOY_TIME") or None}
