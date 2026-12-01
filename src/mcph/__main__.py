"""``python -m mcph`` runs the command line.

``mcph eval`` writes this into the client configuration it gives an agent, so that the agent starts
the proxy with the same interpreter, and so the same installation, as the ``mcph`` that runs the eval.
"""

from mcph.cli import app

app()
