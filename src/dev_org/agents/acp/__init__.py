"""Driving an engine over the Agent Client Protocol (ACP).

``client`` holds the protocol client the engine calls back into, ``adapter``
the adapter that runs a delivery, and ``variants`` the OpenCode and Hermes
engines built on it. Import from those modules; this package loads nothing
itself, so importing it never pulls in the ACP library.
"""
