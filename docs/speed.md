# How fast Plank is

## What was made faster, 2026-12-21
**Conditions.** The project lead's laptop (Windows 11, Python 3.13), not the server. Two real robots with 4 versions each,
redaction on. The code of pull request 73 and the new code were measured in turn, twice. Both gave the same results,
checked by a hash of each of the 80 measured pieces of work. Times are medians.

What a person or an AI tool waits for again and again is at least 5 times as fast. The gateway is on the line, at 4.7 to 6.3:

| Work | Before | After | Faster |
|---|---|---|---|
| Find a parameter, over HTTP, redacted | 146 to 149 ms | 3 to 4 ms | about 40x |
| Compare two versions, over HTTP, redacted | 270 ms | 4 to 7 ms | 39x or more |
| Contents of a design, over HTTP, redacted | 16 to 20 ms | 2 to 3 ms | 5x to 9x |
| Answers per second with 10 people asking at once | 5 to 7 | 214 to 220 | 30x or more |
| Portal: changes page | 120 to 199 ms | 1.4 to 3.3 ms | 60x or more |
| Portal: status of a design | 3.5 to 4 ms | about 0.1 ms | 38x or more |
| Facts for a question on the Ask page | 43 to 72 ms | 1 to 2 ms | 34x or more |
| Gateway: a whole new conversation (217 KB) | 408 to 416 ms | 65 to 85 ms | 4.9x and 6.3x |
| Gateway: its next turn | 89 to 94 ms | 15 to 19 ms | 4.7x and 6.1x |

**Not 5 times as fast:**

| Work | Before | After | Why |
|---|---|---|---|
| Working out gear ratios | 47 to 117 ms | 22 to 50 ms | Once per push, beside more than a minute of Inventor |
| Writing `CAD.md` and all its files | 38 to 72 ms | 29 to 50 ms | The same |
| Writing, checking and reading `extraction.json`, naming rules | 5 to 30 ms each | the same | The same |
| First question about a version after the server started | 0.9 to 1.1 s | 0.6 to 0.8 s | The files must be read and the secrets listed once |
| File manager: looking through 4000 files again | 97 to 143 ms | 69 to 80 ms | Windows must be asked about every file |
| File manager: first look at 4000 files | 0.7 to 0.8 s | the same | Every file is read and hashed |
| Starting a program | 0.45 to 0.8 s | the same | Loading Python and its libraries |
| All tests (`python check.py`) | 175 s | 106 s | They wait for real programs and servers |

Inventor's reading, the language model, the network and the disks were not touched and take the same time as before.

## The second pass, 2026-12-21
The aim was to make the rest at least 2 times as fast. **That worked for only some of it.** The code of pull request 77 and
the new code were measured in turn, twice on each computer, with the same two robots. All 80 pieces of work gave the
same results. Linux ran in WSL on the same laptop, so these are not the server's own times.

| Work | Linux before | Linux after | Faster on Linux | On Windows |
|---|---|---|---|---|
| Naming rules | 4.3 to 6.2 ms | 1.5 to 2.5 ms | 2.5x to 3.1x | 2.1x to 3.8x |
| List of secrets after a start | 336 to 382 ms | 180 to 184 ms | 1.8x and 2.1x | 1.2x and 1.5x |
| Working out gear ratios | 17 to 39 ms | 11 to 24 ms | 1.5x to 1.8x | 1.2x to 2.1x |
| Gateway: a whole new conversation (217 KB) | 48 to 50 ms | 30 to 33 ms | 1.5x and 1.6x | 1.6x and 1.7x |
| Gateway: its next turn | 11 ms | 7 ms | 1.5x and 1.6x | 1.6x and 1.9x |
| Writing `CAD.md` and all its files | 24 to 39 ms | 19 to 29 ms | 1.1x to 1.3x | 1.0x to 1.4x |

**Not faster, and why:**

| Work | Time | What is in the way |
|---|---|---|
| A reading with Inventor, shapes known | 33 to 37 s | About 18 s is Inventor starting, loading and weighing the robot. Remembering whole parts gave the same reading in 29 to 31 s instead of 35 s: too little for one more store that can be out of date, so it was taken out |
| Writing, checking and reading `extraction.json` | 5 to 23 ms each | Nearly all of it is in the JSON libraries, which are compiled |
| Starting a program | 0.4 to 0.8 s (Windows) | Loading Python, pydantic and httpx |
| File manager: looking through 4000 files | 0.7 s, again 0.07 s (Windows) | Reading and asking for each file |
| Pages and AI tools, after the first time | mostly under 3 ms | Done in the first pass |

How: numbers that return many times are worked out once, distances are checked before anything slower, and a pattern
first looks whether a letter can begin a number or a name at all. Old and new redaction were also compared on 48,000
random texts, with no difference.

## How the first pass did it
- **Nothing is worked out twice.** Texts, tables and comparisons of a version are kept in memory. Before a kept file is
  used, its time, size and identity on disk are checked, so a version that was read again is never answered from old text.
  Everything worked out from a text is kept under that text itself, so it cannot be out of date.
- **An index for search** (`server/context/search.py`): from each word to the rows that hold it, like the index of a book.
- **One tree of all CAD names** (`server/redaction/text.py`) instead of trying each name at every place. Letters with
  unusual capitals, such as ß and İ, still use the old way. Tests compare both ways on thousands of random texts.
- **Database connections stay open.** One that met an error is closed and never used again.

## Assumptions
- Memory is cheaper than time: the server keeps up to 40 million characters of cache text, the oldest go first, and the
  tables of up to 1000 texts. Memory use on the server was not measured.
- Only the server writes the cache folder. A file changed by hand is still noticed, unless its size and time stay the same.
- The server is a different computer with Linux. Its times were not measured.

## Measure again
```
python tests/speed/measure.py after.json --design FOLDER [FOLDER ...]
python tests/speed/measure.py --compare before.json after.json
```
A folder holds a robot's `extraction.json`. The comparison also says whether any result differs. Run nothing else meanwhile.
