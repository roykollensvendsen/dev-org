"""The voice plug-in: look tools, steer tools behind a spoken yes, frozen.

The bridge starts this package as an MCP server over standard input and
output. :mod:`dev_org.voice.instruction` holds the frozen instruction
text and the operator's approval of the surface (VOICE-R31);
:mod:`dev_org.voice.look` owns the six look tools and their fields,
:mod:`dev_org.voice.steer` owns the three steer tools,
:mod:`dev_org.voice.codes` owns the one-time codes behind their yes,
:mod:`dev_org.voice.say` owns every word that is read aloud, and
:mod:`dev_org.voice.plugin` is the thin adapter that declares the
nine tools and hands each call to them.
"""
