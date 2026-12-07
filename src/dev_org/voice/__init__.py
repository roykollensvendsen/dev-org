"""The voice plug-in: six look tools that answer from dev-org's records.

The bridge starts this package as an MCP server over standard input and
output. :mod:`dev_org.voice.look` owns the six look tools and their
fields, :mod:`dev_org.voice.say` owns every word that is read aloud,
and :mod:`dev_org.voice.plugin` is the thin adapter that declares the
nine tools and hands each call to them. The three steer tools are
declared and answer ``not_built`` in this slice.
"""
