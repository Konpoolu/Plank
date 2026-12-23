# Accounts

Locks, history and approvals need to know who did something, so everyone signs in. There is no public
sign-up.

## Roles
A person can have more than one.

| Can do | Admin | Designer | Programmer |
|---|---|---|---|
| Read `CAD.md`, violations and history; ask the agent | yes | yes | yes |
| Download CAD files | yes | yes | no |
| Check out, push and restore versions | no | yes | no |
| Propose an edit ([edits.md](edits.md)) | no | yes | yes |
| Approve, accept or reject a proposed edit | no | yes | no |
| Create and disable accounts, release someone's lock, change settings | yes | no | no |
| Send an AI tool's requests to Anthropic through the redacting gateway | yes | yes | yes |

The Windows host is not a person. It has its own token, which starts with `plank_host_`, is kept in its own table and
opens only the requests in [server-host-protocol.md](server-host-protocol.md). No person's token opens those. Make one
with `python -m plank.server create-host NAME`, which shows it once, and stop it with `cancel-host NAME`.

## Signing in
- **Creating an account:** an admin makes it and gets a one-time link that expires after 24 hours. The
  person opens it and chooses a password of 10 characters or more. The first admin is created with a command
  on the server, `sudo plank-server create-admin NAME`. It also helps an admin who forgot their password.
- **Portal:** name and password, then a session cookie that expires after 12 hours. Once the server has a public address,
  this works only there, over HTTPS. The plain home address then points people to it.
- **File manager and AI tools:** a personal token, created in the portal and shown once. Each has a name,
  such as "laptop", and can be cancelled without affecting the others. An AI tool's token can only read, propose edits (decision 70) and use the
  redacting gateway ([redaction.md](redaction.md)). For the gateway it travels in the header `x-plank-token`, because
  `authorization` there holds the person's own Anthropic sign-in.
  An AI tool's token opens only the projects in the server's setting `ai_projects` ([ai-tools.md](ai-tools.md)), and the
  MCP endpoint accepts no other kind of token. No token can manage accounts or make more tokens; that needs a password.
- **Forgotten password:** an admin makes a new one-time link. No email service is needed.
- **Leaving the team:** the account is disabled, not deleted, so history keeps the name. Its sessions and
  tokens stop working at once, and an admin can release its locks. Enabling it again does not bring old tokens
  back. The last admin cannot be disabled.

## Rules for the code
- Store passwords only as `hashlib.scrypt` hashes with a random salt, and tokens only as SHA-256 hashes of
  long random values. Compare them in constant time.
- Check the role on the server for every request. Hiding a button is not enough.
- A route says what it needs with `@needs(...)`. One that says nothing is refused for everyone.
- Slow down repeated wrong passwords, counted per network address (`SlowDown` in `accounts.py`): one name waits from the
  5th try, and all names together get 20 wrong tries and then one a minute. Never block a name everywhere, because a
  stranger could then lock its owner out. A right password does not count.
- Believe `X-Forwarded-For` and `X-Forwarded-Proto` only from this computer itself, where Tailscale runs.
- Requests without a valid token get at most 100 KB and 30 seconds for what they send.
- Log sign-ins, failures, role changes and released locks. Never log passwords, tokens or links.
- Never put a token in a URL, a file in the repository or an error message. The one-time link is the only
  exception.
- From outside the home network, passwords and tokens travel only over HTTPS. Plank refuses visitors from outside until its
  public address is set (server-setup.md).

## Tests
- Every request is refused without a sign-in, and with the wrong role
- A disabled account's session and tokens stop working
- A one-time link works once, and not after it expires
- An AI tool's token cannot push, approve or accept edits, or download CAD files, or read a project that is not open to AI tools
