"""``python -m mcph.eval`` prints the JSON Schema of the run report."""

import json

from mcph.eval.json_report import report_json_schema

print(json.dumps(report_json_schema(), indent=2))
