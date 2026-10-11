import flask_smorest
from webargs.flaskparser import FlaskParser


class StrictParser(FlaskParser):
    """Reject unknown query parameters (webargs excludes them by default), so typos fail loudly."""

    DEFAULT_UNKNOWN_BY_LOCATION = {**FlaskParser.DEFAULT_UNKNOWN_BY_LOCATION, "query": None, "querystring": None}


def _documented_policy(endpoint, methods):
    """The strictest policy (editor, then viewer, then public) of the route's methods."""
    import auth
    policies = [auth.policy_for(endpoint, m) for m in methods]
    for wanted in ("admin", "editor", "viewer", auth.PUBLIC):
        if wanted in policies:
            return wanted
    return policies[0]


class Blueprint(flask_smorest.Blueprint):
    ARGUMENTS_PARSER = StrictParser()

    def route(self, rule, *, parameters=None, **options):
        """Also documents the operation's permission in the OpenAPI spec, from auth.policy_for:
        public operations opt out of the default security requirement; the rest document 401,
        and 403 when the minimum role is above viewer."""
        register = super().route(rule, parameters=parameters, **options)

        def decorator(func):
            if isinstance(func, type):  # MethodView: not used yet
                return register(func)
            import auth
            endpoint = f"{self.name}.{options.get('endpoint') or func.__name__}"
            policy = _documented_policy(endpoint, options.get("methods") or ["GET"])
            if policy == auth.PUBLIC:
                func = self.doc(security=[])(func)
            else:
                if policy != "viewer":
                    func = self.alt_response(
                        403, description="The signed-in user's role does not allow this")(func)
                func = self.alt_response(401, description="Not signed in")(func)
            return register(func)

        return decorator
