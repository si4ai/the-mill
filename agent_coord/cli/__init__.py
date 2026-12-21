"""The mill command line, split out of agent_coord/__main__.py.

agent_coord/__main__.py stays the entry point for mill, agent-coord and
python -m agent_coord, and re-exports every name that lived there. Each
module here reads those names through the __main__ module namespace.
"""
