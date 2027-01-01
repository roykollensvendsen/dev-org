"""The voice plug-in: look tools, steer tools behind a spoken yes, frozen.

The bridge starts this package as an MCP server over standard input and
output. :mod:`dev_org.entries.voice.instruction` holds the frozen instruction
text and the operator's approval of the surface (VOICE-R31);
:mod:`dev_org.entries.voice.look` owns the six look tools and the news channel
that hands the bridge one item when a need begins (VOICE-R23);
:mod:`dev_org.entries.voice.steer` owns the three steer tools, whose second
step reads the records again before it acts and waits up to five
seconds to see its voice-marked event in the log (VOICE-R19),
:mod:`dev_org.entries.voice.codes` owns the one-time codes behind their yes,
:mod:`dev_org.entries.voice.news` owns the news item and its "said once" mark,
:mod:`dev_org.core.run.sessions.lead_session` owns the words lane to the lead session,
:mod:`dev_org.entries.voice.say` owns every word that is read aloud, and
:mod:`dev_org.entries.voice.plugin` is the thin adapter that declares the
nine tools and hands each call to them.
"""
