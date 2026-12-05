# Convenience targets. Everything also works by calling the scripts directly.
.PHONY: help test up down verify status failover local experiment-live experiments-quick experiments-full report clean

help:
	@echo "make test               run the automated test suite (no Docker needed)"
	@echo "make up                 build and start the routed Docker topology"
	@echo "make verify             show routing tables, traceroute, and test HTTP through both LBs"
	@echo "make status             backend states seen by the Python LB and HAProxy"
	@echo "make failover           live failover demo (b2 killed at 10 s, restarted at 20 s)"
	@echo "make experiment-live    Python LB vs HAProxy, one 20 s run each with a b2 crash (~1 min, for the demo)"
	@echo "make experiments-quick  all 4 LB configs x 3 RTTs x 1 run  (~6 min)"
	@echo "make experiments-full   all 4 LB configs x 3 RTTs x 3 runs (~45 min)"
	@echo "make report DIR=results/<name>   rebuild tables/charts for a results folder"
	@echo "make local              fallback demo without Docker"
	@echo "make down               remove the topology"

test:
	python3 -m unittest discover -s tests -t .

up:
	./topology/up.sh

down:
	./topology/down.sh

verify:
	./topology/verify.sh

status:
	./scripts/demo.sh status

failover:
	./scripts/demo.sh failover

local:
	./scripts/run_local.sh

experiment-live:
	python3 -m experiments.run --lbs custom-rr,haproxy-rr --rtts 20 --runs 1 --duration 20 --kill-at 8 --restart-at 14 --name live-demo

experiments-quick:
	python3 -m experiments.run --preset quick

experiments-full:
	python3 -m experiments.run --preset full

report:
	python3 -m experiments.analyze $(DIR)

clean:
	find . -name __pycache__ -type d -prune -exec rm -rf {} +
