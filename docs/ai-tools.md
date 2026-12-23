# Plank in a programmer's AI tool

Claude Code and other AI tools ask Plank through MCP, a standard way for an AI tool to call the tools of a server. They
get only text from the CAD cache ([cad-cache-format.md](cad-cache-format.md)), never CAD files, and can change nothing.

**With redaction on** (the default, [redaction.md](redaction.md)), the tools answer about every design, but its names
and values come as placeholders such as `PLANK_N_ABCDEF2345`, and the AI's company sees only those. Plank puts the real
values back in replies that come through its gateway. An AI tool's token opens nothing else.

With redaction off, all of that text reaches the company behind the AI tool. Then an admin opens each project first,
with `ai_projects` in the server's settings (DECISIONS.md, 46). It is empty by default, and it counts for every address
an AI tool's token could use.

## Connect Claude Code
1. Sign in to Plank, open **Tokens** and make a token for **AI tool: reads, and proposes edits**. A file manager's token is refused.
2. Keep it in an environment variable, so that it never gets into a repository. In PowerShell, with your own token:

   ```powershell
   [Environment]::SetEnvironmentVariable("PLANK_TOKEN", "plank_...", "User")
   ```
3. Put this in the file `.mcp.json` in the folder of the robot program, with your server's address. It holds no secret, so
   it can be committed, and then every programmer needs only steps 1 and 2:

   ```json
   {
     "mcpServers": {
       "plank": {
         "type": "http",
         "url": "https://plank.YOUR-TAILNET.ts.net/api/mcp",
         "headers": { "Authorization": "Bearer ${PLANK_TOKEN}" }
       }
     }
   }
   ```
4. Open a new terminal, start `claude` in that folder and allow the server. `/mcp` should show `plank` as connected.
5. Ask something: "What is the gear ratio of the arm? Use Plank." The answer names a section and a version.

## Send Claude Code through Plank's gateway
With redaction on, the tools give placeholders such as `PLANK_N_ABCDEF2345`. Claude Code then also has to talk to
Anthropic through Plank, which hides the CAD's names and values in what is sent and puts them back in the replies
([redaction.md](redaction.md)). You keep your own Claude subscription: Plank passes your sign-in on and never keeps it.

1. Do steps 1 to 3 above. The same AI tool's token is used for both.
2. In PowerShell, with your server's address and your own token:

   ```powershell
   [Environment]::SetEnvironmentVariable("ANTHROPIC_BASE_URL", "https://plank.YOUR-TAILNET.ts.net/api/gateway", "User")
   [Environment]::SetEnvironmentVariable("ANTHROPIC_CUSTOM_HEADERS", "x-plank-token: plank_...", "User")
   [Environment]::SetEnvironmentVariable("CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC", "1", "User")
   ```
   The first two send Claude Code to Plank with your token. The third stops its other traffic to Anthropic, such
   as telemetry, which would not go through Plank. Do not set `ANTHROPIC_API_KEY` or `ANTHROPIC_AUTH_TOKEN`: they
   replace your subscription.
3. Open a new terminal and ask as in step 5. The answer and the code hold the real values again.

- These settings count for every Claude Code session on your computer, also outside the robot program. Plank lets
  each person have 8 requests at once and everyone together 24; more of them wait. To stop, remove the three variables.
- If redaction cannot be trusted, for example while a pushed document waits for Plank's model, Claude Code shows
  "API Error: 503 Plank: redaction is not ready, so nothing was sent" and the reason. Nothing was sent: try later.
- Claude Code does not see pictures and PDFs: Plank cannot check them, so it leaves them out and tells Claude
  (KNOWN-ISSUES.md, K59).
- Tried in print mode (`claude -p`), first with a local Plank server and on 2026-12-21 through the live server's public
  address ([redaction-results.md](redaction-results.md)).

It helps to say in the program's own `CLAUDE.md`: "Every number about the robot comes from Plank. Write its place and
version in a comment beside it. The project is named ...". [examples/frc-java](../examples/frc-java/README.md) (WPILib) and
[examples/ftc-java](../examples/ftc-java/README.md) (FTC SDK, SolversLib, Pedro Pathing) are whole small robot programs that
do this.

## The tools
| Tool | Gives |
|---|---|
| `list_projects` | The projects that are open to AI tools, with the newest readable version |
| `get_cad_index` | `CAD.md`, or one of its sections |
| `get_part` | The file of one part or assembly, or the table row of a library part and where its copies are |
| `find_parameter` | Table rows from everywhere that hold all the words of a question |
| `get_violations` | Every broken naming and parameter rule |
| `diff_versions` | What changed between two versions, by default in the newest push. It names library parts that moved, such as a camera; `get_part` then says where they are |
| `list_documents` | The documents beside the CAD, such as notes and wiring lists |
| `read_document` | The text of one document, with the place of every line |
| `find_in_documents` | Lines and table rows of all documents that hold all the words of a question |
| `calculate` | Arithmetic with units |
| `propose_edit` | Proposes one new parameter value or property (docs/edits.md). The only tool that writes, and it changes no CAD: designers approve and accept |

- Every result starts with the project, version and file, and with a warning when a newer push cannot be read yet.
- "not in cache" means that Plank does not know it. Values that could not be read come with the reason.
- The tools quote the cache and work out nothing. `find_parameter` compares words, so "arm reduction" finds nothing
  where "arm ratio" does. The words inside a name count: "wheel diameter" finds `WheelDiameter` and `WHEEL_DIA`.
  It does not search parameters inside library parts.
- `calculate` refuses to mix units. Angles count: for a wheel's speed, divide by one turn, as in
  `6000 rpm / 6.75 * pi * 4 in / 1 rev`.
- A result is at most 45,000 characters and names what it leaves out.
- `propose_edit` takes placeholders like every tool. The server puts the values back before it checks the edit,
  refuses a placeholder that it never gave out, and answers without values. An admin's token may not propose,
  and no token may approve or accept. Claude Code may ask you before it calls it, as the tool is not read-only.

## Documents beside the CAD
Tried only with invented documents so far.

Put a document in the robot's folder and push it like any other file. Its text belongs to that version.

| Type | An answer cites |
|---|---|
| `.txt`, `.md` | The line |
| `.csv`, `.tsv` | The row and cell |
| `.xlsx`, `.xlsm` | The sheet, row and cell |
| `.docx` | The paragraph, or the table and row. Word does not show these numbers, so search for the text |
| `.pdf` | The page and line |

- `.xls` and `.doc` are listed, but cannot be read: save them in the newer format.
- **Everyone who can sign in, and their AI tools, can read these texts** (DECISIONS.md, 52). Keep passwords, and anything
  private, out of the folder. Old copies in `OldVersions` are left out.
- Every result says that it comes from a document and not from the CAD. `find_parameter` never shows a value from a document;
  it only says that there are documents to search.
- Not read: pictures, charts, comments, headers and footers, text boxes and tracked changes in Word, and scanned pages.
  Results name what may be missing. Columns of a table in a PDF can be mixed up.
- An Excel formula gives the result that Excel saved. Without one it is "not extracted".
- Documents in a parts library, and folders that hold only documents (K55), are not searched.
- The first question about a document takes longer, because it is read then.

## For developers
A document is an untrusted file. So `server/documents` reads each in a process of its own, with at most 20 MB of file, 200 MB
unpacked, 20 s of processor time, 1 GB of memory and 2 million characters of text. The result is kept in `documents` in the
data folder, under the hash of the file. On Windows, used only for development, a time limit is the only one on the process.

`context/tools.py` has the tools, `context/mcp.py` the protocol and the texts that AI tools read, and
`api/mcp_routes.py` the address `/api/mcp`. It speaks protocol 2025-11-25 and keeps nothing between two messages. At most
two questions are worked on at once, so that the server stays quick for pushes. The log has the name of each tool, its
time and whether it was refused, never a question or a value.
