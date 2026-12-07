# NetRescue commands. Run on the Ubuntu VM from the repo root.
# Each command line starts with ">" instead of a Tab (see .RECIPEPREFIX).
.RECIPEPREFIX = >
PYTHON = venv/bin/python
RYU    = venv/bin/ryu-manager
OFP    = --ofp-tcp-listen-port 6653 --wsapi-host 127.0.0.1 --wsapi-port 8080
APP    = controller/adaptive_controller.py

# TOPO: topology name or file for the controller and the network (see data/topologies/)
TOPO ?= isp11
# ROUTER: hopcount | ospf_static | latency_only | adaptive (the router the controller starts with;
# POST /mode changes it while running)
ROUTER ?= adaptive
export NETRESCUE_TOPO = $(TOPO)

.PHONY: help topo controller adaptive adaptive-dev monitor dashboard experiment experiment-dry results test clean

help:
> @echo "Terminal 1:  make adaptive     (controller, router ROUTER=adaptive; default isp11)"
> @echo "             make controller   (controller with the hop-count baseline)"
> @echo "             make adaptive ROUTER=ospf_static   (hopcount|ospf_static|latency_only|adaptive)"
> @echo "             make adaptive-dev (controller fed by controller/dev_feed.py, no monitor)"
> @echo "Terminal 2:  make topo         (Mininet network + CLI, needs sudo; TOPO=isp11|diamond)"
> @echo "Terminal 3:  make monitor      (metrics publisher, needs sudo)"
> @echo "             make dashboard    (Flask dashboard on port 5000)"
> @echo "Other:       make experiment | make experiment-dry | make results | make test | make clean"

topo:
> sudo -E $(PYTHON) topology/isp_topo.py

controller:
> NETRESCUE_ROUTER=hopcount $(RYU) $(OFP) $(APP)

adaptive:
> NETRESCUE_ROUTER=$(ROUTER) $(RYU) $(OFP) $(APP)

adaptive-dev:
> NETRESCUE_ROUTER=$(ROUTER) NETRESCUE_DEV_FEED=/tmp/netrescue_feed.json $(RYU) $(OFP) $(APP)

monitor:
> sudo -E $(PYTHON) -m monitoring.publisher

dashboard:
> $(PYTHON) dashboard/app.py

experiment:
> sudo -E $(PYTHON) experiments/run_experiment.py

experiment-dry:
> sudo -E $(PYTHON) experiments/run_experiment.py --preset dry

results:
> $(PYTHON) experiments/stats.py
> $(PYTHON) experiments/plots.py

test:
> $(PYTHON) -m pytest -q tests

clean:
> sudo mn -c
