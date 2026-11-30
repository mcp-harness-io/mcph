"""``python -m mcph.trace`` prints the JSON Schema of a trace event."""

import json

from mcph.trace.schema import event_json_schema

print(json.dumps(event_json_schema(), indent=2))
