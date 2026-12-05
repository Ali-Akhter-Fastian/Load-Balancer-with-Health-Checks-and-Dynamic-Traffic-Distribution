# results/

Generated output lands here and is ignored by git (see `.gitignore`):

* `results/<timestamp>/`: one folder per `python3 -m experiments.run` invocation
  (`runs/*.json`, `summary.csv`, `summary.md`, `report.html`)
* `results/pcaps/`: packet captures from `./topology/capture.sh`

To publish final results, copy the files you want (for example `summary.md`, `report.html` and
selected Wireshark screenshots) into a tracked folder such as `report/` and commit them.
