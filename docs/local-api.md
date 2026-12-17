# The local API

A session that runs outside the hub, such as a Claude Code window the operator
opened by hand, reads dev-org's events and its inbox, and sends a message,
through the local API instead of the hub's database password (issue #294).

The hub serves it with `dev-org api serve`. It listens on a Unix socket in the
state folder that only the operator's user can open (mode 0600), and answers
only a request carrying a valid issued session token. Any profile other than
the hub is refused. Run without an action, the command names the one it has:

```console
$ dev-org api
dev-org api: the only action is 'serve' (dev-org api serve [--socket PATH]).
```

A session-profile process then sends one JSON request per connection, with
its token, and never opens the database:

- `{"route": "events", "token": "...", "params": {"after_seq": 0}}` reads the events.
- `{"route": "inbox", "token": "...", "params": {"session_id": "..."}}` reads an inbox.
- `{"route": "send", "token": "...", "params": {...}}` sends a message.

A missing, wrong or revoked token is refused.
