import flask_smorest
from webargs.flaskparser import FlaskParser


class StrictParser(FlaskParser):
    """Reject unknown query parameters (webargs excludes them by default), so typos fail loudly."""

    DEFAULT_UNKNOWN_BY_LOCATION = {**FlaskParser.DEFAULT_UNKNOWN_BY_LOCATION, "query": None, "querystring": None}


class Blueprint(flask_smorest.Blueprint):
    ARGUMENTS_PARSER = StrictParser()
