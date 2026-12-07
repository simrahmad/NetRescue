"""Link cost formula, version 2.  OWNER: Zainab Fatima

    C = alpha * L + beta * P + gamma * U

    L = latency_ms / L_ref                          (no clipping)
    P = -ln(1 - p) / -ln(1 - p_ref)                 p = loss_pct / 100, p_ref = 5 percent
    U = f(util)                                     f convex: util**2 (default) or min(u/(1-u), 10)

Why this form (full discussion: docs/report/03_routing_and_scenarios.md)
  * Every term is non-negative and the path cost is the SUM of its link costs, so
    Dijkstra is valid (it needs non-negative additive edge costs).
  * Latency adds along a path, so the latency term is exact for a path.
  * End-to-end loss is 1 - prod(1 - p_i). Taking -ln turns that product into a sum:
    -ln(1 - P_path) = sum(-ln(1 - p_i)). The loss term is therefore exactly additive and
    ordering paths by it is the same as ordering them by true end-to-end loss.
  * Utilization limits throughput through the MOST loaded link, which a plain sum does not
    capture. A convex penalty makes one nearly-full link cost far more than several
    half-empty ones, which approximates the bottleneck effect and stays additive.
  * Nothing is clipped, so 100 ms and 500 ms cost differently (v1 clipped at 200 ms).

Inputs follow docs/api_contract.md ("Link metrics"):
  latency_ms (RTT, ms), loss_pct (0..100), util (0..1), status (up/congested/down)

Rules
  * "down"      -> cost is infinity, so the link can never be selected.
  * "up" and "congested" links always have a finite cost. "congested" is NOT
                   penalised separately: its latency, loss and utilization already
                   raise the formula.
  * Missing latency (every probe lost) counts as MISSING_LATENCY_MS (a pessimistic
    but finite value). Missing loss or utilization counts as 0 (no evidence of a
    problem).
  * Loss is capped at MAX_LOSS_FRACTION so -ln(1 - p) stays finite on a link that is
    still reported "up".
"""
import math

DEFAULT_WEIGHTS = {"alpha": 0.4, "beta": 0.4, "gamma": 0.2}

# Reference values (see report). One unit of each term is the severity used in the study:
#   L = 1  <->  100 ms of link RTT          (the delay scenario adds 100 ms; a coast-to-coast
#                                            path RTT is about 60 ms)
#   P = 1  <->  5 percent loss on the link  (the loss scenario; by the Mathis TCP model 5 percent
#                                            loss cuts the throughput of a 60 ms path about 20x)
#   U = 1  <->  a link that is 100 percent utilized (for util_model "square")
# Choosing the references this way keeps the terms commensurable: no term is under- or
# over-weighted merely because of its unit. Version 1 used 10 percent loss as the unit, which
# left a 5 percent loss only barely detectable (tests/test_routing.py, sweep in docs/report).
# Both references are varied in routing/sweep.py.
DEFAULT_PARAMS = {"l_ref_ms": 100.0, "p_ref_pct": 5.0, "util_model": "square",
                  "util_cap": 10.0}

MISSING_LATENCY_MS = 1000.0     # no probe came back: assume the worst, but stay finite
MAX_LOSS_FRACTION = 0.99        # keeps -ln(1 - p) finite for "up" links with ~100% loss
UTIL_MODELS = ("square", "mm1")
DOWN_COST = float("inf")        # a "down" link must never be selected

# Kept for code written against version 1 (v2 itself no longer clips with these).
MAX_LATENCY_MS = DEFAULT_PARAMS["l_ref_ms"]
MAX_LOSS_PCT = DEFAULT_PARAMS["p_ref_pct"]


def _is_number(value):
    return (isinstance(value, (int, float)) and not isinstance(value, bool)
            and not math.isnan(value))


def _is_finite_number(value):
    return _is_number(value) and not math.isinf(value)


def normalize(value, cap):
    """Version-1 helper: scale value into 0..1 (clipped). Not used by the v2 cost."""
    if cap <= 0:
        raise ValueError("cap must be positive")
    if not _is_number(value):
        return 1.0
    return min(max(float(value) / cap, 0.0), 1.0)


def check_weights(weights):
    """Raise ValueError unless weights has non-negative, finite alpha, beta, gamma."""
    for key in ("alpha", "beta", "gamma"):
        if key not in weights:
            raise ValueError("weights is missing '%s'" % key)
        if not _is_finite_number(weights[key]) or weights[key] < 0:
            raise ValueError("weight '%s' must be a finite number >= 0" % key)


def check_params(params):
    """Raise ValueError unless params is a valid set of reference constants."""
    if params["l_ref_ms"] <= 0 or not _is_finite_number(params["l_ref_ms"]):
        raise ValueError("l_ref_ms must be positive")
    if not 0 < params["p_ref_pct"] < 100:
        raise ValueError("p_ref_pct must be between 0 and 100 (exclusive)")
    if params["util_model"] not in UTIL_MODELS:
        raise ValueError("util_model must be one of %s" % (UTIL_MODELS,))
    if params["util_cap"] <= 0:
        raise ValueError("util_cap must be positive")


def _params(params):
    merged = dict(DEFAULT_PARAMS)
    if params:
        unknown = set(params) - set(DEFAULT_PARAMS)
        if unknown:
            raise ValueError("unknown cost parameter(s): %s" % ", ".join(sorted(unknown)))
        merged.update(params)
    check_params(merged)
    return merged


def loss_term_raw(loss_pct):
    """-ln(1 - p) for a loss in percent (additive along a path). Missing -> 0."""
    if not _is_finite_number(loss_pct):
        return 0.0
    p = min(max(loss_pct / 100.0, 0.0), MAX_LOSS_FRACTION)
    return -math.log1p(-p)


def util_penalty(util, model="square", cap=10.0):
    """Convex utilization penalty f(U). util is clipped to 0..1; missing -> 0.

    "square": U**2, bounded by 1, comparable in size with the other terms.
    "mm1"   : U/(1-U), the M/M/1 queueing factor, capped at `cap`.
    """
    u = min(max(float(util), 0.0), 1.0) if _is_finite_number(util) else 0.0
    if model == "square":
        return u * u
    if model == "mm1":
        return cap if u >= 1.0 else min(u / (1.0 - u), cap)
    raise ValueError("util_model must be one of %s" % (UTIL_MODELS,))


def _status(link_metrics):
    return str(link_metrics.get("status", "up")).lower()


def cost_breakdown(link_metrics, weights=DEFAULT_WEIGHTS, params=None):
    """Return every term of the cost formula for one link (for logs/dashboard).

    {"link", "status", "L", "P", "U", "latency_term", "loss_term", "util_term", "cost"}
    L, P, U are the unweighted terms; cost is DOWN_COST for a down link.
    """
    check_weights(weights)
    prm = _params(params)
    status = _status(link_metrics)
    latency = link_metrics.get("latency_ms")
    if not _is_finite_number(latency):
        latency = MISSING_LATENCY_MS
    latency = max(float(latency), 0.0)

    L = latency / prm["l_ref_ms"]
    p_ref = -math.log1p(-prm["p_ref_pct"] / 100.0)
    P = loss_term_raw(link_metrics.get("loss_pct")) / p_ref
    U = util_penalty(link_metrics.get("util"), prm["util_model"], prm["util_cap"])

    terms = {
        "link": link_metrics.get("link"),
        "status": status,
        "L": L, "P": P, "U": U,
        "latency_term": weights["alpha"] * L,
        "loss_term": weights["beta"] * P,
        "util_term": weights["gamma"] * U,
    }
    if status == "down":
        terms["cost"] = DOWN_COST
    else:
        terms["cost"] = terms["latency_term"] + terms["loss_term"] + terms["util_term"]
    return terms


def link_cost(link_metrics, weights=DEFAULT_WEIGHTS, params=None):
    """Cost of one link from a link-metrics dict: DOWN_COST if status is "down",
    otherwise the finite, non-negative C = alpha*L + beta*P + gamma*U."""
    return cost_breakdown(link_metrics, weights, params)["cost"]


def all_link_costs(snapshot, weights=DEFAULT_WEIGHTS, params=None):
    """Map a metrics snapshot to {"s1-s2": cost, ...}.

    snapshot is the contract object {"timestamp": ..., "links": [...]}.
    A bare list of link-metrics dicts is accepted too.
    """
    links = snapshot.get("links", []) if isinstance(snapshot, dict) else snapshot
    costs = {}
    for link in links or []:
        link_id = link.get("link")
        if link_id:
            costs[link_id] = link_cost(link, weights, params)
    return costs


def path_summary(metrics_by_link, links):
    """End-to-end view of a path from per-link metrics (for reports and the dashboard).

    metrics_by_link: {"s1-s2": {link metrics}, ...};  links: ["s1-s2", "s2-s4"]
    Returns {"latency_ms": sum, "loss_pct": 100*(1 - prod(1 - p_i)),
             "bottleneck_util": max util, "down": True if any link is down}
    Links without metrics are skipped.
    """
    latency, survive, bottleneck, down = 0.0, 1.0, 0.0, False
    for link in links:
        m = metrics_by_link.get(link)
        if m is None:
            continue
        if _status(m) == "down":
            down = True
        lat = m.get("latency_ms")
        latency += float(lat) if _is_finite_number(lat) else MISSING_LATENCY_MS
        loss = m.get("loss_pct")
        if _is_finite_number(loss):
            survive *= 1.0 - min(max(loss / 100.0, 0.0), 1.0)
        util = m.get("util")
        if _is_finite_number(util):
            bottleneck = max(bottleneck, min(max(util, 0.0), 1.0))
    return {"latency_ms": latency, "loss_pct": 100.0 * (1.0 - survive),
            "bottleneck_util": bottleneck, "down": down}
