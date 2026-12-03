from mcph.extensions import doctor_rule
from mcph.rules import Issue


@doctor_rule(id="acme.say_read_only", description="Every tool says whether it is read-only.")
def say_read_only(context):
    for tool in context.snapshot.tools:
        if tool.annotations.read_only_hint is None:
            yield f"{tool.name} does not say whether it is read-only"


@doctor_rule(id="acme.describe_parameters", description="Every parameter has a description.")
def describe_parameters(context):
    for tool in context.snapshot.tools:
        for name, schema in tool.input_schema.get("properties", {}).items():
            if not schema.get("description"):
                yield f"{tool.name}: parameter {name!r} has no description"


@doctor_rule(id="acme.tool_count", description="A server offers few tools, so that a client can choose.")
def tool_count(context):
    count = len(context.snapshot.tools)
    if count > 50:
        yield Issue(f"{count} tools: no client chooses well among so many", "error")
    elif count > 20:
        yield Issue(f"{count} tools: that is a lot to choose from")  # the default severity of the rule
