# Results: Plank's own agent

Every run is kept, wrong answers included. How the agent works: [agent.md](agent.md).

**Conditions of every run.** 2026-12-16. `qwen3.5-4b` (3.4 GB, Q4_K_M) in Ollama 0.40.18 on the project lead's laptop,
on its processor only: it reads about 80 to 125 tokens a second and writes about 12. Context 8,192 tokens. The runs
call the agent directly, without the server. Claude scored them with the patterns in the question files; no person
has checked them yet.

`right`: the right value, or "not in cache" where the cache has no answer. `missed`: "not in cache" where it has one.
`WRONG`: anything else.

## On the invented robot 27ABC
| Run | Questions | Right | Missed | Wrong | Middle time | Longest | Changes since the run before |
|---|---|---|---|---|---|---|---|
| tune 1 | 25 | 20 | 4 | 1 (2 with the stricter scoring of run 2) | | | First version |
| tune 2 | 25 | 21 | 3 | 1 | | | Checks of columns and counts; clearer wording of violations; stricter scoring |
| tune 3 | 25 | 23 | 2 | 0 | 12 s | 35 s | CAN ID means Port; "steering"; numbers written as words; numbers the question gives |
| **final 1** | 25 | **21** | 4 | **0** | 12 s | 32 s | None. First look at these questions |
| tune 4 | 25 | 23 | 2 | 0 | 13 s | 39 s | See below |
| tune 5 | 25 | 23 | 2 | 0 | 12 s | 19 s | See below |
| final 2 | 25 | 21 | 4 | 0 | 11 s | 21 s | Same as tune 5 |

**The wrong answers.** In run 1 the agent said that the robot had 9 motors, a number it took from a port column, and it
named an assembly with a violation as a missing file. Run 2's wrong answer was the same kind. Both led to the checks of
columns and counts. Runs 3 to 5 and both final runs gave no wrong value.

**Final 1.** All 11 questions that the cache cannot answer got "not in cache". Missed: the CAN ID of a rear drive motor,
the number of teeth of the arm's big gear, the speed of the intake's roller at 3000 rpm, and the circumference of a
drive wheel. These were not used for tuning.

**Changes between final 1 and tune 4.** Found on real caches and in a test with the real server (below): a number
inside a file name such as `27ABC-300` no longer counts as a value; the text for "not found" names the words of the
question that are nowhere in the design; a unit in a table heading, such as `Mass of one (kg)`, is put beside the
number; at most 8 facts, 4 of them from one table, so a table of 15 motors does not hide the row that counts them;
"A calculated mass is an answer too" in the rules.

**Changes between tune 4 and tune 5.** Every word of the question that matters must be in the facts the answer names;
the model also sees the question in the words of the facts; the message for a value that is not in the facts says
"Never add up".

**Final 2.** Run once after these changes. All unanswerable questions again got "not in cache". Missed: the teeth of the
arm's big gear, the roller's speed and the circumference, as in final 1, and "Did the arm's limit change in the newest
version?", which the new word check refused because of the `s` in "arm's". The CAN ID of the rear drive motor was now
right. **That one miss was then fixed** (a single letter is no word), with a unit test, so the final questions are no
longer completely unseen. The fix was not run against all questions again.

## On real CAD (example caches, read on the laptop)
The questions and answers name real parts, so they stay in `data/` and only counts are recorded here.

| Run | Robot | Questions (no answer in cache) | Right | Missed | Wrong | Middle time | Longest |
|---|---|---|---|---|---|---|---|
| FRC 1 | FRC robot | 22 (10) | 15 | 7 | 0 | 13 s | 33 s |
| FRC 2 | FRC robot | 22 (10) | 16 | 5 | **1** | 15 s | 47 s |
| **FTC 1** | FTC robot | 20 (9) | **17** | 3 | **0** | 12 s | 23 s |
| FRC 3 | FRC robot | 22 (10) | 19 | 3 | 0 | 13 s | 26 s |

- FRC 1 ran with the code of final 1. Masses and the missing file were missed: the facts gave the unit only in the
  table's heading, and the model would not say a calculated mass. This led to the changes before tune 4.
- **FRC 2: one wrong answer.** Asked for the gear ratio of the swerve modules' steering, the agent gave the ratio of
  their drive motors. This led to the word check before tune 5.
- **FTC 1 is the fair result on real CAD:** its questions were written after the last change and run once. Every
  question without an answer got "not in cache". Missed: the mass of the whole robot, a count of servos (the row that
  counts them gives a brand, not "servo"), and a ratio of bevel gears (the cache says "gears at a right angle").
- FRC 3 is not a fair result: its questions had been used to tune. Missed: a part's material, a count of one kind of
  motor, and the mass of one assembly, where the model added rows up and was refused.

## The whole path: server, worker and model
A local Plank server and the real worker, with the model on the same laptop and the invented robot, through the Ask
page:

| What | Time |
|---|---|
| "Gear ratio of the arm": 6:1, first question, model loaded first | 23.9 s |
| CAN ID of the shooter: "not in cache" | 9.2 s |
| After a push: "What changed in the newest push?", right | 38.3 s |
| The arm's ratio after that push: 4.8:1 from v0002 | 14.8 s |

The worker waited about 5.6 s for the model's answer in progress before it read the pushed version. The server's log
held only times. Not tested: the live server, a PC other than the laptop, and two PCs sharing the questions.

## Inkling 2 Mini (2026-12-20)
`Inkling-2-Mini-UD-Q2_K_XL.gguf` (9.1 GB, Unsloth) on the laptop's processor only, context 8,192 tokens, 300 tokens a
reply, temperature 0. Claude scored the answers with the patterns in the question files; no person has checked them.

**In Ollama 0.40.18: every reply empty.** The model's Ollama settings stop at `<|message_model|>`, the token that begins
every answer, so each reply ended after one token, with or without the JSON form. Both the agent's questions and the
redaction document check failed; the redaction check blocked, as it must. A copy with a corrected template wrote about
70 tokens, but Ollama returned all of them as reasoning and none as the answer. Writing: 3.7 tokens a second.

**In llama.cpp b13494 (`llama-server`)**, about 11 GB in memory, through the worker's own `LlamaCppModel`:

| Run | Questions | Right | Missed | Wrong | Middle time | Longest | Conditions |
|---|---|---|---|---|---|---|---|
| tune, stopped | 23 of 25 | 19 | 4 | 0 | 56 s | 186 s | It reasons first. Cut off when the laptop was interrupted |
| **tune** | 25 | 24 | 1 | 0 | 32 s | 60 s | `model_answer_start`: no reasoning |
| **final** | 25 | 23 | 1 | **1** | 27 s | 45 s | The same. Run once, nothing tuned on it |

Three runs before these stopped after one question, "gear ratio of the arm", right each time in 96 to 112 s. Qwen's
last runs on the same questions: 23 and 21 right, 2 and 4 missed, none wrong, middle time 11 to 12 s.

**Its reasoning.** Before an answer Inkling wrote a few hundred tokens of reasoning, which used up the 300 of a reply;
the redaction check failed on that ([redaction-results.md](redaction-results.md)). `--reasoning-budget 0` made it open
its reasoning again and again. So the worker now opens the answer itself (`model_answer_start`), where the form allows
only JSON. That was also faster and missed less.

**The wrong answer.** "What problems does the CAD have?" got: "The CAD has missing-file, missing-parameter, no-material
and undescribed-part violations, and its calculated mass is unreliable because 1 of 8 placed parts have no real
material." Each part of it is in the facts, but it names none of the parts concerned, which the question requires. It
counts as wrong; Claude read it as true but vague. **Missed:** the number of motors (tune) and the teeth of the arm's
big gear (final), which Qwen missed too. Not run with Inkling: the questions about real CAD.

**Again with the code of 2026-12-21**, on the same laptop while other tests ran on it, so the times are longer:

| Run | Questions | Right | Missed | Wrong | Middle time | Longest |
|---|---|---|---|---|---|---|
| tune | 25 | 25 | 0 | 0 | 59 s | 140 s |
| final | 25 | 21 | 2 | **2** | 57 s | 105 s |

A first run of `final` was cut off after 13 questions, when the model did not answer in time beside other tests.

- **Wrong: the circumference of a drive wheel**, twice too large. The model calculated `2 * pi * 101.600 mm` with the
  diameter. Every number was in the facts, so no check saw it. Now code refuses a diameter in a formula for a radius, and
  the other way round, when the CAD calls the value one of them. Asked again: right, 319.2 mm.
- **Wrong as before:** "What problems does the CAD have?", true but without the parts concerned.
- **Missed:** the teeth of the arm's big gear, and the speed of the intake roller.
- The circumference was fixed because of this run, so `final` is no longer a test on unseen questions for it.

**New questions about the real FRC robot (2026-12-21).** Sixteen questions that no code was made for: 11 right, 5 missed,
none wrong. What the misses showed was fixed:

- *The total mass* was found, and then thrown away, because the model added "A measured total mass is not
  given". Such a remark after a value no longer turns the answer into "not in cache".
- *Where a part is* could never be answered: the search leaves out the table `Placements`. When the question gives the
  whole name of a part, its places are now among the facts.
- *"Centre distance"* did not find `center_distance`. Centre, aluminium, colour, grey and metre are now found in both
  spellings.
- *"How long is"* now looks for a length, and a question about the teeth of a part is no longer taken for one about the
  parts list.

Asked again with five more questions: 17 of 21 passed, 4 missed. One of the 17 was wrong all the same, and only the
question's pattern let it pass: **the mass of one assembly**, added up from the few of its parts that the model saw. Code now refuses to add masses, unless the question itself names several things. Asked again, the
model tried the same sum, was refused, and gave what the CAD says: 0 kg, typed in by hand. The known questions of `tune` on 27ABC, asked again with that code: 25 of 25. Still missed: the length of a shaft, the teeth and the width of a belt, and the robot's
centre of mass.

**Words inside a name count (2026-12-21).** On the real FRC robot, 37 of 39 parameters with names such as `WheelDiameter` could not be
found in plain words, by the agent and by `find_parameter`. Now all of the design's own can. That changed the facts for
1 of the 50 questions, and its answer stayed right.

**A short word no longer finds a longer one (2026-12-20).** On the real FTC robot, which has no arm, "What is the gear ratio
of the arm" got "not in cache", but not that "arm" is nowhere in the CAD, because it matched a part with "Armor" in its name.
A word of up to three letters now needs the whole word, a plural or a number after it, or a listed abbreviation. That
changed the facts for 7 of the 50 questions, mostly by dropping matches on the "s" of "lift's" and on "use". Asked
again with Inkling, all 7 got the same result as before (6 right, the teeth missed), and the page now names "arm".

The laptop's settings in `config/host.local.yaml`:

```yaml
model: C:/Users/YOU/models/Inkling-2-Mini-UD-Q2_K_XL.gguf
model_server: llama.cpp
model_address: http://127.0.0.1:8080
model_program: C:/Users/YOU/AppData/Local/Microsoft/WinGet/Packages/ggml.llamacpp_Microsoft.Winget.Source_8wekyb3d8bbwe/llama-server.exe
model_arguments: ["--device", "none", "-ngl", "0", "--no-mmproj", "--chat-template-kwargs", '{"reasoning_effort": "none"}']
model_answer_start: "<|message_model|><|content_text|>"
model_reply_seconds: 200
```

`--device none`: the Vulkan build tried the laptop's 2 GB of graphics memory and failed to load.
