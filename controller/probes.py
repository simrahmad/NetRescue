"""Static probe rules: pin M3's probe traffic to fixed paths.  OWNER: Simrah

The monitoring layer measures links by sending ICMP probes marked with a DSCP value. For a
probe to measure ONE path (not whatever path data happens to use) the switches on that
path must forward the marked probe to a fixed port. These rules never change while the
controller runs; they are installed at the highest priority, above the flow rules.

Contract with monitoring/ (M3), agreed in docs/api_contract.md section "Probe rules":

    # monitoring/probe_plan.py
    def probe_rules(topo):
        return [("s1", "10.0.0.11", 8, 2), ...]     # (switch, dst_ip, dscp, output_port)

Each entry may also be a dict {"switch", "dst_ip", "dscp", "port"}; a switch may be written
"s4" or 4. Until that module exists, load_probe_rules() returns an empty list and the
controller still works (probes then simply follow the normal routes).
"""
import importlib


def normalise(topo, entry):
    """One entry -> (switch name, dst_ip, dscp, port). Raises ValueError if it is invalid."""
    if isinstance(entry, dict):
        try:
            entry = (entry["switch"], entry["dst_ip"], entry["dscp"], entry["port"])
        except KeyError as exc:
            raise ValueError("probe rule %r is missing %s" % (entry, exc)) from None
    try:
        sw, ip, dscp, port = entry
    except (TypeError, ValueError):
        raise ValueError("probe rule %r must be (switch, dst_ip, dscp, port)" % (entry,)) from None
    if isinstance(sw, int):
        sw = "s%d" % sw
    if sw not in topo.switch_ids:
        raise ValueError("probe rule on unknown switch %r" % (sw,))
    topo.host_by_ip(ip)                              # raises ValueError for an unknown ip
    if not isinstance(dscp, int) or not 0 <= dscp <= 63:
        raise ValueError("probe rule dscp must be 0..63, got %r" % (dscp,))
    if not isinstance(port, int) or not 1 <= port < 2 + len(topo.neighbours(sw)):
        raise ValueError("probe rule on %s has no port %r" % (sw, port))
    return sw, ip, dscp, port


def load_probe_rules(topo, module="monitoring.probe_plan"):
    """Probe rules from monitoring.probe_plan.probe_rules(topo); [] if it does not exist.

    Raises ValueError when the module exists but returns something invalid, so a broken
    plan is noticed at start-up instead of silently producing no probes."""
    try:
        plan = importlib.import_module(module)
    except ModuleNotFoundError as exc:
        if exc.name == module or module.startswith(exc.name or "\0"):
            return []
        raise
    if not hasattr(plan, "probe_rules"):
        return []
    return [normalise(topo, e) for e in plan.probe_rules(topo)]
