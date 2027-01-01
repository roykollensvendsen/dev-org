"""Read the loop's trace file into records, and hold what one delivery's trace carries.

These readers import nothing from dev-org but the state layer, so the commands,
the wiring and the terminal view can read the trace without reaching the
follow view and everything it uses (issue #5510).
"""
