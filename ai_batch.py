"""Batch regeneration of AI summaries (#174): which reports to send, and the token and cost
estimate shown before the user confirms. The ai_summary_batch job (generation.py) sends them
through the Message Batches API."""
import ai_client
import ai_inputs
import ai_prompts
import ai_summary
import config
import db

# Standard API prices in USD per million tokens: input, output, cache read. A cache write
# costs 1.25x input. Batches are billed at half of these.
PRICES = {"claude-sonnet-5-5": (2.00, 10.00, 0.20)}
CACHE_WRITE = 1.25
BATCH_DISCOUNT = 0.5
# Output tokens per summary (thinking included) assumed for the low and high cost.
OUTPUT_TOKENS = (500, 4000)


def custom_id(report_id):
    return f"report-{report_id}"


def report_id(custom_id):
    return int(custom_id.removeprefix("report-"))


def _skip_reason(db_path, rid):
    summary = db.get_report_summary(db_path, rid)
    if summary is None:
        return "not_found", None
    if summary["status"] == "archived":
        return "archived", None
    if summary["template"] != "home":
        return "not_home", None
    if summary["current_version"] is None:
        return "no_version", None
    payload = ai_summary.current_input(db_path, rid)
    if payload["rating"]["band"] == "Not Determinable":
        return "not_determinable", None
    try:
        ai_client.check_input(payload, ai_summary.FUNCTION)
    except ai_client.AIInputError:
        return "invalid_input", None
    return None, payload


def select(db_path, report_ids=None, force=False):
    """The reports to send: ({report_id: payload}, [{report_id, reason}]). report_ids None
    means every report whose summary is stale. Without force, a report whose latest summary
    for the prompt version and model was made from its current input is skipped (current)."""
    stale_only = report_ids is None
    if stale_only:
        report_ids = db.ai_summary_report_ids(db_path)
    version = ai_prompts.latest_version(ai_summary.FUNCTION)
    selected, skipped = {}, []
    for rid in dict.fromkeys(report_ids):
        reason, payload = _skip_reason(db_path, rid)
        if reason is None and (not force or stale_only) and db.is_current(
                db_path, rid, ai_summary.FUNCTION, version, config.AI_MODEL,
                ai_inputs.input_hash(payload)):
            reason = "current"
        if reason is None:
            selected[rid] = payload
        else:
            skipped.append({"report_id": rid, "reason": reason})
    return selected, skipped


def estimate(selected, client=None):
    """Input tokens of the selected reports (token-counting endpoint) and a cost range."""
    version = ai_prompts.latest_version(ai_summary.FUNCTION)
    client = client or ai_client.make_client()

    def count(payload):
        params = ai_client.request_params(ai_summary.FUNCTION, payload, version)
        params.pop("max_tokens")
        return client.messages.count_tokens(**params).input_tokens

    totals = [count(payload) for payload in selected.values()]
    body = {"report_count": len(totals), "input_tokens": sum(totals),
            "model": config.AI_MODEL, "cost_usd": None}
    prices = PRICES.get(config.AI_MODEL)
    if totals and prices:
        # The system prompt and schema: what an empty report message adds to.
        shared = min(count({}), min(totals))
        input_price, output_price, read_price = (p * BATCH_DISCOUNT / 1e6 for p in prices)
        n, unique = len(totals), sum(totals) - shared * len(totals)
        # Low: the first report writes the shared prefix to the cache, the rest read it.
        low = (unique * input_price + shared * input_price * CACHE_WRITE
               + (n - 1) * shared * read_price + n * OUTPUT_TOKENS[0] * output_price)
        # High: no cache hits.
        high = sum(totals) * input_price + n * OUTPUT_TOKENS[1] * output_price
        body["cost_usd"] = {"low": round(low, 4), "high": round(high, 4)}
    return body
